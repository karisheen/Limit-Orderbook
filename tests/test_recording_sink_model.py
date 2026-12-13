"""Bounded real-worker sink schedules, not crash/power-loss or throughput claims.

Fast: six boundaries x fault/control = 12 schedules, each followed by a fresh
successful owner. Deep repeats at three fault positions (36 schedules). Each
source transaction has two events; one entire follower remains admitted when an
early sink fault fires. Expected attempts, SQLite prefixes and reader admission
are authored below, independently of Recorder's counters.
"""

import asyncio
from dataclasses import replace
import fcntl
import os
from pathlib import Path
import sqlite3
import threading

import pytest

from src.workstation import recording
from src.workstation.events import Control
from src.workstation.recording import (
    Recorder,
    RecorderLimits,
    RecordingError,
    RecordingReader,
)
from tests.test_recording import fixture_message, fixture_stream, recorder_at


BOUND = 5
STAGES = ("dispatch", "raw", "normalized", "seal", "close", "cleanup")
POSITIONS = (1, 2, 3) if os.environ.get("PHASE3_DEEP") == "1" else (1,)


class Gate:
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()

    def hold(self):
        self.entered.set()
        assert self.release.wait(BOUND), "sink gate was not released"


class Connection:
    """Close the actual SQLite owner before injecting a cleanup error."""

    def __init__(self, connection, boundary):
        self.connection = connection
        self.boundary = boundary
        self.closed = False

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def close(self):
        self.connection.close()
        self.closed = True
        self.boundary("cleanup")


class RawHandle:
    def __init__(self, handle, boundary, fail):
        self.handle, self.boundary, self.fail = handle, boundary, fail

    def __getattr__(self, name):
        return getattr(self.handle, name)

    def write(self, payload):
        self.boundary("raw", raise_fault=False)
        if self.fail:
            # Real truncated compressed bytes, never an invented successful row.
            self.handle.write(payload[: len(payload) // 2])
            raise OSError("sink-model:raw")
        return self.handle.write(payload)


def _messages(count):
    spec = fixture_stream()
    result = []
    for ordinal in range(1, count + 1):
        raw, event = fixture_message(spec, ordinal)
        heartbeat = replace(
            event, event_index=1, payload=Control("heartbeat", "synthetic", "")
        )
        result.append((raw, (event, heartbeat)))
    return result


def _attempt_prefix(offered, stage, position):
    if stage in ("close", "cleanup"):
        return offered
    offset = {"dispatch": 0, "raw": 1, "normalized": 2, "seal": 2}[stage]
    return offered[: 2 * (position - 1) + offset]


def _indexed(path, count):
    with sqlite3.connect(path / "index.sqlite3") as db:
        assert db.execute(
            "SELECT ordinal FROM raw ORDER BY CAST(ordinal AS INTEGER)"
        ).fetchall() == [(str(i),) for i in range(1, count + 1)]
        assert db.execute(
            "SELECT delivery,first_event,last_event,event_count FROM batches ORDER BY delivery"
        ).fetchall() == [(i, 0, 1, 2) for i in range(1, count + 1)]


def _read_prefix(path, messages, *, incomplete=False):
    with RecordingReader(path, allow_incomplete=incomplete) as reader:
        assert reader.manifest.complete is not incomplete
        assert list(reader.iter_raw()) == [raw for raw, _ in messages]
        batches = list(reader.iter_batches())
        assert [(batch.delivery_index, batch.events) for batch in batches] == [
            (i, events) for i, (_, events) in enumerate(messages, 1)
        ]
        for i, (_, events) in enumerate(messages, 1):
            for event in events:
                assert (
                    reader.resolve_delivery(event.ingest_ordinal, event.event_index)
                    == i
                )


def _unlocked(recorder):
    assert not recorder._thread.is_alive()
    assert recorder._active.closed and recorder._publication.closed
    assert recorder._raw_handle is None
    assert recorder.health.queue_count == recorder.health.queue_bytes == 0
    with (recorder.path / ".active-v3").open("rb") as marker:
        fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(marker, fcntl.LOCK_UN)


@pytest.mark.parametrize("position", POSITIONS)
@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("fail", (False, True), ids=("control", "io-fault"))
def test_cancelled_rejoined_sink_ledger(tmp_path, monkeypatch, stage, position, fail):
    admission, boundary_gate = Gate(), Gate()
    messages = _messages(position + 1)
    offered = [
        (kind, i) for i in range(1, len(messages) + 1) for kind in ("raw", "events")
    ]
    attempted: list[tuple[str, int]] = []
    current = 0
    inside_callback = False
    connection = None
    fired = False

    def boundary(name, *, raise_fault=True):
        nonlocal fired
        if name != stage or fired:
            return
        fired = True
        boundary_gate.hold()
        if fail and raise_fault:
            raise OSError("sink-model:" + stage)

    check_disk = Recorder._check_disk
    write_raw, write_events = Recorder._write_raw, Recorder._write_events
    close_raw, open_path, rename = Recorder._close_raw, Path.open, recording.os.replace

    def dispatch(self, *, force=False):
        nonlocal connection
        worker = threading.current_thread() is getattr(self, "_thread", None)
        if worker and not inside_callback and self._inflight_count:
            if not admission.entered.is_set():
                if stage == "cleanup":
                    connection = Connection(self._connection, boundary)
                    self._connection = connection
                admission.hold()
            if len(attempted) == 2 * (position - 1):
                boundary("dispatch")
        return check_disk(self, force=force)

    def raw(self, frame):
        nonlocal current, inside_callback
        current = frame.ingest_ordinal
        attempted.append(("raw", current))
        inside_callback = True
        try:
            return write_raw(self, frame)
        finally:
            inside_callback = False

    def events(self, batch):
        nonlocal current, inside_callback
        current = batch.delivery_index
        attempted.append(("events", current))
        inside_callback = True
        try:
            if current == position:
                boundary("normalized")
            return write_events(self, batch)
        finally:
            inside_callback = False

    def raw_file(path, *args, **kwargs):
        handle = open_path(path, *args, **kwargs)
        if (
            stage == "raw"
            and current == position
            and path.name.endswith(".jsonl.gz.partial")
            and path.parent.name == "raw"
        ):
            return RawHandle(handle, boundary, fail)
        return handle

    def seal(source, destination, *args, **kwargs):
        if current == position and str(destination).endswith(".parquet"):
            boundary("seal")
        return rename(source, destination, *args, **kwargs)

    def close(self):
        if self._closing and not self._queue:
            boundary("close")
        return close_raw(self)

    with monkeypatch.context() as patch:
        patch.setattr(Recorder, "_check_disk", dispatch)
        patch.setattr(Recorder, "_write_raw", raw)
        patch.setattr(Recorder, "_write_events", events)
        patch.setattr(Recorder, "_close_raw", close)
        patch.setattr(Path, "open", raw_file)
        patch.setattr(recording.os, "replace", seal)
        recorder = recorder_at(
            tmp_path,
            limits=RecorderLimits(
                queue_count=16, raw_rotation_bytes=1, parquet_batch_count=1
            ),
        )
        try:
            recorder.append_raw(messages[0][0])
            assert admission.entered.wait(BOUND)
            assert attempted == []
            assert recorder.health.queue_count == 1
            for i, (frame, batch) in enumerate(messages):
                if i:
                    recorder.append_raw(frame)
                recorder.append_events(batch)
                assert recorder.health.queue_count == 2 * (i + 1)
                assert recorder.last_delivery_index == i + 1
            admitted_bytes = recorder.health.queue_bytes
            assert admitted_bytes > 0
            with (recorder.path / ".active-v3").open("rb") as marker:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
            admission.release.set()

            async def finish():
                started = asyncio.Event()

                async def join():
                    started.set()
                    return await recorder.finalize()

                task = asyncio.create_task(join())
                try:
                    await asyncio.wait_for(started.wait(), BOUND)
                    assert await asyncio.to_thread(boundary_gate.entered.wait, BOUND)
                    expected = _attempt_prefix(offered, stage, position)
                    assert attempted == expected
                    prefix = (
                        len(messages) if stage in ("close", "cleanup") else position - 1
                    )
                    _indexed(recorder.path, prefix)
                    # Dispatch has reserved its popped item even before its attempt.
                    outstanding = (
                        0
                        if stage in ("close", "cleanup")
                        else len(offered) - len(expected) + (stage != "dispatch")
                    )
                    assert recorder.health.queue_count == outstanding
                    assert not recorder.health.terminal_failure
                    assert not (recorder.path / "manifest.json").exists()
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task
                    assert attempted == expected
                    assert recorder._thread.is_alive()
                    with (recorder.path / ".active-v3").open("rb") as marker:
                        with pytest.raises(BlockingIOError):
                            fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    with pytest.raises(RecordingError, match="closed"):
                        recorder.append_events(messages[-1][1])
                    assert recorder.last_delivery_index == len(messages)
                    boundary_gate.release.set()
                    manifest = await asyncio.wait_for(recorder.finalize(), BOUND)
                    assert await recorder.finalize() is manifest
                    return manifest
                finally:
                    boundary_gate.release.set()
                    if not task.done():
                        task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

            manifest = asyncio.run(finish())
        finally:
            admission.release.set()
            boundary_gate.release.set()
            with recorder._condition:
                recorder._closing = True
                recorder._condition.notify_all()
            recorder._thread.join(BOUND)
    _unlocked(recorder)
    assert connection is None or connection.closed
    assert recorder.health.high_water_count == len(offered)
    assert recorder.health.high_water_bytes == admitted_bytes
    durable = (
        position - 1 if fail and stage not in ("close", "cleanup") else len(messages)
    )
    _indexed(recorder.path, durable)
    expected_attempts = _attempt_prefix(offered, stage, position) if fail else offered
    assert attempted == expected_attempts
    assert manifest.complete is not fail
    assert recorder.health.state == ("incomplete" if fail else "finalized")
    assert recorder.health.terminal_failure is fail
    reason = (
        "finalization_failed:OSError"
        if stage == "cleanup"
        else "writer_failed:OSError:sink-model:" + stage
    )
    expected_reasons = (reason,) if fail else ()
    assert manifest.incomplete_reasons == expected_reasons
    raw_count = durable + int(fail and stage in ("normalized", "seal"))
    assert (manifest.raw_count, manifest.batch_count, manifest.event_count) == (
        raw_count,
        durable,
        2 * durable,
    )
    with pytest.raises(RecordingError, match="closed"):
        recorder.append_raw(messages[-1][0])

    # Empty pretransaction failure is truthful incomplete evidence, not success.
    readable = not fail or position == 1 and stage in ("dispatch", "raw")
    if readable:
        if fail:
            with pytest.raises(RecordingError, match="incomplete"):
                RecordingReader(recorder.path)
        _read_prefix(recorder.path, messages[:durable], incomplete=fail)
        assert recording.recover_recordings(tmp_path) == ()
    else:
        for allow in (False, True):
            with pytest.raises((RecordingError, FileNotFoundError)):
                RecordingReader(recorder.path, allow_incomplete=allow)
        (quarantined,) = recording.recover_recordings(tmp_path)
        assert quarantined.is_dir() and not recorder.path.exists()
        assert recording.recover_recordings(tmp_path) == ()

    # New real owner, same managed root; recovery cannot poison subsequent capture.
    fresh = Recorder(
        tmp_path,
        session_id="fresh",
        clock_id="synthetic-clock",
        streams=(fixture_stream(),),
    )
    frame, batch = messages[0]
    frame = replace(frame, session_id="fresh")
    batch = tuple(replace(event, session_id="fresh") for event in batch)
    try:
        fresh.append_raw(frame)
        fresh.append_events(batch)
        result = asyncio.run(fresh.finalize())
        assert result.complete and not fresh.health.terminal_failure
    finally:
        with fresh._condition:
            fresh._closing = True
            fresh._condition.notify_all()
        fresh._thread.join(BOUND)
    _unlocked(fresh)
    _indexed(fresh.path, 1)
    _read_prefix(fresh.path, [(frame, batch)])
