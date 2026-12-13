"""Storage consumer contracts. All market values here are explicitly synthetic."""

import asyncio
import base64
from dataclasses import replace
from decimal import Decimal
import fcntl
import gzip
import hashlib
import json
import shutil
import sqlite3
import threading
import time

import pytest

from src.workstation import recording
from src.workstation.adapters.hyperliquid import HyperliquidAdapter
from src.workstation.events import (
    BookUpdate,
    Control,
    Gap,
    LevelChange,
    StreamId,
    SubscriptionKey,
    synthetic_envelope,
    synthetic_frame,
)
from src.workstation.instruments import synthetic_instrument
from src.workstation.recording import (
    Recorder,
    RecorderLimits,
    RecordingError,
    RecordingReader,
    StreamSpec,
    recover_recordings,
)


def fixture_stream(stream="synthetic-stream"):
    instrument = synthetic_instrument(
        venue="hyperliquid", api_family="info", native_symbol="@1"
    )
    key = SubscriptionKey.for_instrument(instrument, depth=20)
    reducer = HyperliquidAdapter().new_reducer(instrument, key)
    return StreamSpec(
        StreamId(stream), instrument, key, reducer.adapter_revision, reducer.config_hash
    )


def fixture_message(spec, ordinal=1):
    raw = synthetic_frame(
        b'{"synthetic_price":"99.00","size":"1.000"}',
        ordinal=ordinal,
        mono_ns=ordinal,
        stream_id=spec.stream_id,
    )
    event = synthetic_envelope(
        spec.instrument,
        BookUpdate(
            "snapshot",
            (
                LevelChange("bid", Decimal("99.00"), Decimal("1.000")),
                LevelChange("ask", Decimal("101.00"), Decimal("2.000")),
            ),
            20,
        ),
        key=spec.key,
        stream_id=spec.stream_id,
        ordinal=ordinal,
        source_mode="ws_snapshot",
        raw_ref=raw.ref(),
    )
    return raw, event


def fixture_raw_member(payload=b'{"price":"99.00","size":"1.000"}', ordinal=1):
    frame = synthetic_frame(payload, ordinal=ordinal, mono_ns=ordinal)
    row = (
        json.dumps(
            {
                "schema_version": 1,
                "value": {
                    "$type": "RawFrame",
                    "session_id": "synthetic-session",
                    "stream_id": "synthetic-stream",
                    "connection_id": "synthetic-connection",
                    "connection_epoch": "0",
                    "clock_id": "synthetic-clock",
                    "ingest_ordinal": str(ordinal),
                    "receive_wall_ns": str(ordinal),
                    "receive_mono_ns": str(ordinal),
                    "transport": "synthetic",
                    "endpoint_id": "synthetic",
                    "payload": {"$bytes": base64.b64encode(payload).decode("ascii")},
                    "payload_sha256": hashlib.sha256(payload).hexdigest(),
                },
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        + b"\n"
    )
    return frame, row, gzip.compress(row, compresslevel=3, mtime=0)


def recorder_at(root, *, streams=None, **kwargs):
    return Recorder(
        root,
        session_id="synthetic-session",
        clock_id="synthetic-clock",
        streams=(fixture_stream(),) if streams is None else streams,
        provenance="generated storage consumer fixture",
        license="CC0-1.0",
        **kwargs,
    )


def capture(root):
    recorder = recorder_at(root)
    raw, event = fixture_message(fixture_stream())
    recorder.append_raw(raw)
    recorder.append_events((event,))
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    return recorder.path, manifest, raw, event


def test_lossless_raw_parquet_checkpoint_catalog_and_duckdb(tmp_path):
    path, manifest, raw, event = capture(tmp_path)
    assert {f.kind for f in manifest.files} == {
        "raw",
        "normalized",
        "checkpoint",
        "checkpoint_aux",
        "catalog",
    }
    assert manifest.raw_count == manifest.event_count == manifest.batch_count == 1
    assert manifest.checkpoint_count == 1
    assert isinstance(manifest.to_dict()["created_wall_ns"], str)
    with RecordingReader(path) as reader:
        assert list(reader.iter_raw()) == [raw]
        assert reader.raw_frame(raw.stream_id, raw.ingest_ordinal) == raw
        assert reader.raw_frame(raw.stream_id, 999) is None
        (batch,) = reader.iter_batches()
        assert batch.delivery_index == 1
        assert batch.events == (event,)
        assert str(batch.events[0].payload.changes[0].price) == "99.00"
        assert str(batch.events[0].payload.changes[0].quantity) == "1.000"
        assert reader.query_history(limit=1) == (event,)
        assert reader.query_history(start_ordinal=2) == ()
        (checkpoint,) = reader.iter_checkpoints()
        assert checkpoint.delivery_index == 1
        assert checkpoint.observer_state
        assert b"99.00" in checkpoint.checkpoint.reducer_state
        assert reader.resolve_delivery(1) == 1
    raw_file = next(f for f in manifest.files if f.kind == "raw")
    assert gzip.decompress((path / raw_file.path).read_bytes()).endswith(b"\n")


def test_raw_rotation_uses_exact_member_boundaries_and_keeps_oversized_singleton(
    tmp_path,
):
    payloads = (
        b'{"price":"99.00","size":"1.000"}',
        b'{"price":"99.000000","size":"1.000000","note":"' + b"x" * 137 + b'"}',
        b'{"price":"100.0"}',
        b"".join(
            hashlib.sha256(str(n).encode()).hexdigest().encode() for n in range(64)
        ),
        b'{"price":"101.00","size":"2.000"}',
    )
    fixtures = [
        fixture_raw_member(payload, ordinal)
        for ordinal, payload in enumerate(payloads, 1)
    ]
    boundary = len(fixtures[0][2]) + len(fixtures[1][2])
    assert len(fixtures[3][2]) > boundary
    recorder = recorder_at(tmp_path, limits=RecorderLimits(raw_rotation_bytes=boundary))
    for frame, _, _ in fixtures:
        recorder.append_raw(frame)
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    groups = (fixtures[:2], fixtures[2:3], fixtures[3:4], fixtures[4:])
    files = sorted(
        (file for file in manifest.files if file.kind == "raw"),
        key=lambda file: file.path,
    )
    assert len(files) == len(groups)
    expected_index = []
    for file, group in zip(files, groups):
        physical = (recorder.path / file.path).read_bytes()
        assert physical == b"".join(member for _, _, member in group)
        assert gzip.decompress(physical) == b"".join(row for _, row, _ in group)
        assert file.size_bytes == len(physical)
        assert file.row_count == len(group)
        offset = 0
        for frame, row, member in group:
            assert gzip.decompress(physical[offset : offset + len(member)]) == row
            expected_index.append(
                (
                    str(frame.ingest_ordinal),
                    file.path,
                    offset,
                    len(member),
                    hashlib.sha256(frame.payload).hexdigest(),
                )
            )
            offset += len(member)
        assert offset == len(physical)
    assert files[0].size_bytes == boundary
    with sqlite3.connect(recorder.path / "index.sqlite3") as db:
        assert (
            db.execute(
                "SELECT ordinal,path,offset,length,payload_hash FROM raw "
                "ORDER BY length(ordinal),ordinal"
            ).fetchall()
            == expected_index
        )
    with RecordingReader(recorder.path) as reader:
        # Seek backwards across every rotation before iteration can warm caches.
        for frame, _, _ in reversed(fixtures):
            assert reader.raw_frame(frame.stream_id, frame.ingest_ordinal) == frame
        assert list(reader.iter_raw()) == [frame for frame, _, _ in fixtures]


@pytest.mark.parametrize("constraint", ["managed_budget", "free_floor"])
def test_disk_refresh_cannot_forget_an_admitted_buffered_raw_member(
    tmp_path, monkeypatch, constraint
):
    first, _, member = fixture_raw_member()
    second, _, _ = fixture_raw_member(ordinal=2)
    entered, release = threading.Event(), threading.Event()
    original_write = Recorder._write_raw
    original_reserve = Recorder._reserve_disk
    original_usage = recording.shutil.disk_usage
    usage = original_usage(tmp_path)
    observed = {}

    def physical_bytes():
        return sum(
            path.stat().st_size for path in tmp_path.rglob("*") if path.is_file()
        )

    def disk_usage(path):
        if constraint != "free_floor" or "baseline" not in observed:
            return original_usage(path)
        free = usage.free - (physical_bytes() - observed["baseline"])
        return type(usage)(usage.total, usage.total - free, free)

    def constrain_next_reservation(self, amount):
        if "baseline" in observed and not observed.get("limited"):
            # Calibrate against the requested reservation, not an incidental
            # metadata allowance. Only forgetting the first member leaves room.
            headroom = amount + len(member) // 2
            if constraint == "managed_budget":
                self.limits = replace(
                    self.limits,
                    managed_budget_bytes=observed["baseline"] + headroom,
                )
            else:
                self.limits = replace(self.limits, min_free_bytes=usage.free - headroom)
            observed["limited"] = True
        original_reserve(self, amount)

    def refresh_after_first_write(self, frame):
        original_write(self, frame)
        if frame.ingest_ordinal != first.ingest_ordinal:
            return
        (raw_path,) = (self.path / "raw").glob("*.partial")
        observed["before"] = raw_path.read_bytes()
        observed["baseline"] = physical_bytes()
        self._check_disk(force=True)
        observed["after"] = raw_path.read_bytes()
        entered.set()
        if not release.wait(10):
            raise RuntimeError("buffered raw refresh barrier was not released")

    monkeypatch.setattr(recording.shutil, "disk_usage", disk_usage)
    monkeypatch.setattr(Recorder, "_reserve_disk", constrain_next_reservation)
    monkeypatch.setattr(Recorder, "_write_raw", refresh_after_first_write)
    recorder = recorder_at(tmp_path)
    try:
        recorder.append_raw(first)
        assert entered.wait(2)
        recorder.append_raw(second)
    finally:
        release.set()
        manifest = asyncio.run(recorder.finalize())
    assert len(observed["before"]) < len(member)
    assert observed["after"] == member
    assert not manifest.complete
    assert manifest.raw_count == 1
    reason = (
        "managed_disk_budget_exceeded" if constraint == "managed_budget" else "low_disk"
    )
    assert any(reason in item for item in manifest.incomplete_reasons)
    assert recorder.health.terminal_failure
    with pytest.raises(RecordingError):
        recorder.append_raw(second)
    with pytest.raises((FileNotFoundError, RecordingError)):
        RecordingReader(recorder.path)


def test_short_raw_write_is_terminal_and_cannot_publish_complete_capture(
    tmp_path, monkeypatch
):
    frame, _, member = fixture_raw_member()
    original_open = type(tmp_path).open
    writes = []

    class ShortWriter:
        def __init__(self, handle):
            self.handle = handle

        def __getattr__(self, name):
            return getattr(self.handle, name)

        def write(self, data):
            written = self.handle.write(data[:-1])
            writes.append((len(data), written))
            return written

    def short_raw_open(path, mode="r", *args, **kwargs):
        handle = original_open(path, mode, *args, **kwargs)
        if (
            mode == "xb"
            and path.is_relative_to(tmp_path)
            and path.name.endswith(".jsonl.gz.partial")
        ):
            return ShortWriter(handle)
        return handle

    monkeypatch.setattr(type(tmp_path), "open", short_raw_open)
    recorder = recorder_at(tmp_path)
    recorder.append_raw(frame)
    manifest = asyncio.run(recorder.finalize())
    assert writes == [(len(member), len(member) - 1)]
    (raw_path,) = (recorder.path / "raw").iterdir()
    assert raw_path.read_bytes() == member[:-1]
    assert not manifest.complete
    assert manifest.raw_count == 0
    assert any("writer_failed:" in reason for reason in manifest.incomplete_reasons)
    assert recorder.health.terminal_failure
    with pytest.raises(RecordingError):
        recorder.append_raw(frame)
    if (recorder.path / "manifest.json").exists():
        published = json.loads((recorder.path / "manifest.json").read_bytes())
        assert published["complete"] is False
    with pytest.raises((FileNotFoundError, RecordingError)):
        RecordingReader(recorder.path)


def test_receive_order_is_not_cross_stream_delivery_order_or_capture_gap(tmp_path):
    first, second = fixture_stream(), fixture_stream("second-stream")
    recorder = recorder_at(tmp_path, streams=(first, second))
    raw1, event1 = fixture_message(first, 1)
    raw2, event2 = fixture_message(second, 9)  # Other, unrecorded owners can use 2..8.
    recorder.append_raw(raw1)
    recorder.append_raw(raw2)
    recorder.append_events((event2,))
    recorder.append_events((event1,))
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    assert manifest.gaps == ()
    with RecordingReader(recorder.path) as reader:
        assert [r.ingest_ordinal for r in reader.iter_raw()] == [1, 9]
        assert [b.events[0].ingest_ordinal for b in reader.iter_batches()] == [9, 1]
        assert reader.resolve_delivery(1) == 2
        assert [e.ingest_ordinal for e in reader.query_history()] == [9, 1]


def test_dynamic_stream_registration_is_immutable_and_precedes_data(tmp_path):
    first, second = fixture_stream(), fixture_stream("dynamic-stream")
    recorder = recorder_at(tmp_path)
    raw, event = fixture_message(second)
    with pytest.raises(RecordingError, match="registered"):
        recorder.append_raw(raw)
    recorder.register_stream(second)
    recorder.register_stream(second)
    with pytest.raises(RecordingError, match="replaced"):
        recorder.register_stream(replace(second, config_hash="changed"))
    recorder.append_raw(raw)
    recorder.append_events((event,))
    manifest = asyncio.run(recorder.finalize())
    assert manifest.streams == (first, second)
    with RecordingReader(recorder.path) as reader:
        assert next(reader.iter_batches()).events == (event,)


def test_full_source_transaction_is_preserved_and_seek_is_atomic(tmp_path):
    spec = fixture_stream()
    recorder = recorder_at(tmp_path)
    raw, event = fixture_message(spec)
    # Two immutable snapshots in one source callback remain one transaction.
    second = replace(event, event_index=1)
    recorder.append_raw(raw)
    recorder.append_events((event, second))
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    with RecordingReader(recorder.path) as reader:
        assert reader.resolve_delivery(1, 1) == reader.resolve_delivery(1, 0) == 1
        assert len(next(reader.iter_batches()).events) == 2
        with pytest.raises(RecordingError, match="transaction"):
            reader.resolve_delivery(1, 2)


def test_capture_loss_is_sticky_manifest_evidence(tmp_path):
    recorder = recorder_at(tmp_path)
    spec = fixture_stream()
    gap = synthetic_envelope(
        spec.instrument,
        Gap("synthetic_loss", 3, 7, True, True, (spec.stream_id,)),
        key=spec.key,
        ordinal=8,
        source_mode="ws_snapshot",
    )
    recorder.append_events((gap,))
    assert not recorder.health.terminal_failure
    raw, event = fixture_message(spec, 9)
    recorder.append_raw(raw)
    recorder.append_events((event,))
    manifest = asyncio.run(recorder.finalize())
    assert not manifest.complete
    assert manifest.gaps == (gap,)
    assert not recorder.health.terminal_failure
    with pytest.raises(RecordingError, match="incomplete"):
        RecordingReader(recorder.path)
    with RecordingReader(recorder.path, allow_incomplete=True) as reader:
        assert [batch.events for batch in reader.iter_batches()] == [(gap,), (event,)]


@pytest.mark.parametrize(
    "kind", ["raw", "normalized", "checkpoint", "checkpoint_aux", "catalog"]
)
@pytest.mark.parametrize("operation", ["truncate", "flip"])
def test_reader_rejects_corruption_and_truncation(tmp_path, kind, operation):
    path, manifest, _, _ = capture(tmp_path)
    file = path / next(f.path for f in manifest.files if f.kind == kind)
    data = file.read_bytes()
    file.write_bytes(
        data[:-1] if operation == "truncate" else bytes([data[0] ^ 1]) + data[1:]
    )
    with pytest.raises((RecordingError, recording.sqlite3.Error)):
        RecordingReader(path)


def test_manifest_unknown_schema_and_traversal_fail_closed(tmp_path):
    path, _, _, _ = capture(tmp_path)
    manifest_path = path / "manifest.json"
    original = json.loads(manifest_path.read_bytes())
    invalid = dict(original, schema_version="999")
    manifest_path.write_text(json.dumps(invalid))
    with pytest.raises(RecordingError, match="manifest"):
        RecordingReader(path)
    original["files"][0]["path"] = "../outside.gz"
    manifest_path.write_text(json.dumps(original))
    with pytest.raises(RecordingError):
        RecordingReader(path)


def test_reader_rejects_symlink_escape_even_when_bytes_match(tmp_path):
    root = tmp_path / "captures"
    path, manifest, _, _ = capture(root)
    file = path / next(f.path for f in manifest.files if f.kind == "raw")
    outside = tmp_path / "outside.gz"
    outside.write_bytes(file.read_bytes())
    file.unlink()
    file.symlink_to(outside)
    with pytest.raises(RecordingError, match="symlink"):
        RecordingReader(path)


def test_query_limits_and_indexed_rotation(tmp_path):
    spec = fixture_stream()
    recorder = recorder_at(
        tmp_path,
        limits=RecorderLimits(
            raw_rotation_bytes=1, parquet_batch_count=1, checkpoint_interval_batches=1
        ),
    )
    for ordinal in range(1, 5):
        raw, event = fixture_message(spec, ordinal)
        recorder.append_raw(raw)
        recorder.append_events((event,))
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    assert len([f for f in manifest.files if f.kind == "raw"]) == 4
    with RecordingReader(recorder.path) as reader:
        assert reader.raw_frame(spec.stream_id, 4).ingest_ordinal == 4
        assert [
            e.ingest_ordinal
            for e in reader.query_history(start_ordinal=2, end_ordinal=3)
        ] == [2, 3]
        assert [
            b.delivery_index
            for b in reader.iter_batches(start_delivery=2, stop_delivery=3)
        ] == [2, 3]
        for limit in (0, -1, 10001):
            with pytest.raises(ValueError):
                reader.query_history(limit=limit)


def test_queue_byte_overflow_is_visible_and_incomplete(tmp_path):
    recorder = recorder_at(tmp_path, limits=RecorderLimits(queue_bytes=32))
    with pytest.raises(RecordingError, match="capacity"):
        recorder.append_raw(fixture_message(fixture_stream())[0])
    assert recorder.health.incomplete_reasons == ("queue_overflow",)
    assert recorder.health.terminal_failure
    manifest = asyncio.run(recorder.finalize())
    assert not manifest.complete
    assert "queue_overflow" in manifest.incomplete_reasons


def test_blocked_writer_count_bound_and_finalize_deadline(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    original = Recorder._write_raw

    def blocked(self, frame):
        entered.set()
        release.wait(5)
        original(self, frame)

    monkeypatch.setattr(Recorder, "_write_raw", blocked)
    recorder = recorder_at(
        tmp_path, limits=RecorderLimits(queue_count=1, finalize_timeout=0.02)
    )
    recorder.append_raw(fixture_message(fixture_stream())[0])
    assert entered.wait(2)
    try:
        with pytest.raises(RecordingError, match="capacity"):
            recorder.append_raw(fixture_message(fixture_stream(), 2)[0])
        assert recorder.health.high_water_count == 1
        assert recorder.health.high_water_bytes > 0
        manifest = asyncio.run(recorder.finalize())
        assert not manifest.complete
        assert "finalize_timeout" in manifest.incomplete_reasons
        assert recorder.health.terminal_failure
        assert not (recorder.path / "manifest.json").exists()
        assert recover_recordings(tmp_path) == ()  # Still locked by blocked writer.
    finally:
        release.set()
        recorder._thread.join(5)
    recovered = recover_recordings(tmp_path)
    assert len(recovered) == 1
    assert recovered[0].name.startswith("quarantine-")


@pytest.mark.parametrize("overflow", [False, True])
def test_raw_normalized_burst_drains_with_inflight_admission_bound(
    tmp_path, monkeypatch, overflow
):
    entered, release = threading.Event(), threading.Event()
    original = Recorder._write_raw

    def blocked(self, frame):
        entered.set()
        if not release.wait(10):
            raise RuntimeError("finite burst writer was not released")
        original(self, frame)

    monkeypatch.setattr(Recorder, "_write_raw", blocked)
    recorder = recorder_at(tmp_path, limits=RecorderLimits(queue_count=16))
    spec = fixture_stream()
    messages = [fixture_message(spec, ordinal) for ordinal in range(1, 9)]
    try:
        recorder.append_raw(messages[0][0])
        assert entered.wait(2)
        recorder.append_events((messages[0][1],))
        for raw, event in messages[1:]:
            recorder.append_raw(raw)
            recorder.append_events((event,))
        # Includes the blocked in-flight raw plus every queued raw/batch.
        assert recorder.health.queue_count == 16
        assert recorder.health.high_water_count == 16
        assert recorder.health.queue_bytes < recorder.limits.queue_bytes
        if overflow:
            with pytest.raises(RecordingError, match="capacity"):
                recorder.append_raw(fixture_message(spec, 9)[0])
            assert recorder.health.terminal_failure
            with pytest.raises(RecordingError, match="sink failed"):
                recorder.append_events((messages[-1][1],))
    finally:
        release.set()
        manifest = asyncio.run(recorder.finalize())
    assert manifest.complete is not overflow
    assert ("queue_overflow" in manifest.incomplete_reasons) is overflow
    assert manifest.raw_count == manifest.batch_count == 8
    assert recorder.health.queue_count == recorder.health.queue_bytes == 0
    with RecordingReader(recorder.path, allow_incomplete=overflow) as reader:
        assert list(reader.iter_raw()) == [raw for raw, _ in messages]
        assert [batch.events for batch in reader.iter_batches()] == [
            (event,) for _, event in messages
        ]


def test_cancelled_finalize_can_resume_without_losing_admitted_callbacks(
    tmp_path, monkeypatch
):
    entered, release = threading.Event(), threading.Event()
    original = Recorder._write_raw

    def blocked(self, frame):
        entered.set()
        if not release.wait(10):
            raise RuntimeError("finalization writer was not released")
        original(self, frame)

    monkeypatch.setattr(Recorder, "_write_raw", blocked)
    recorder = recorder_at(tmp_path)
    raw, event = fixture_message(fixture_stream())
    recorder.append_raw(raw)
    assert entered.wait(2)
    recorder.append_events((event,))

    async def finish():
        task = asyncio.create_task(recorder.finalize())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        # Cancellation cannot reopen admission or publish a partial success.
        with pytest.raises(RecordingError, match="closed"):
            recorder.append_raw(fixture_message(fixture_stream(), 2)[0])
        assert not (recorder.path / "manifest.json").exists()
        release.set()
        manifest = await recorder.finalize()
        assert await recorder.finalize() is manifest
        return manifest

    try:
        manifest = asyncio.run(finish())
    finally:
        release.set()
        recorder._thread.join(5)
    assert manifest.complete
    assert manifest.raw_count == manifest.batch_count == 1
    with RecordingReader(recorder.path) as reader:
        assert list(reader.iter_raw()) == [raw]
        assert [batch.events for batch in reader.iter_batches()] == [(event,)]
        checkpoints = list(reader.iter_checkpoints())
        assert len(checkpoints) == 1
        assert checkpoints[0].delivery_index == 1


def test_writer_exception_propagates_to_future_offers_and_final_status(
    tmp_path, monkeypatch
):
    failed = threading.Event()

    def broken(self, frame):
        failed.set()
        raise OSError("synthetic disk fault")

    monkeypatch.setattr(Recorder, "_write_raw", broken)
    recorder = recorder_at(tmp_path)
    recorder.append_raw(fixture_message(fixture_stream())[0])
    assert failed.wait(2)
    manifest = asyncio.run(recorder.finalize())
    assert not manifest.complete
    assert any(
        "writer_failed:OSError" in reason for reason in manifest.incomplete_reasons
    )
    assert recorder.health.terminal_failure
    with pytest.raises(RecordingError):
        recorder.append_raw(fixture_message(fixture_stream(), 2)[0])


def test_parquet_preparation_failure_precedes_capture_admission(tmp_path, monkeypatch):
    def unavailable_schema():
        raise RuntimeError("synthetic Arrow preparation failure")

    monkeypatch.setattr(recording, "_parquet_schema", unavailable_schema)
    with pytest.raises(RuntimeError, match="Arrow preparation failure"):
        recorder_at(tmp_path)
    path = tmp_path / "synthetic-session"
    assert not (path / "manifest.json").exists()
    # Failed preparation releases ownership and cannot masquerade as a readable
    # capture; startup recovery preserves its files in quarantine.
    with pytest.raises(FileNotFoundError):
        RecordingReader(path)
    (recovered,) = recover_recordings(tmp_path)
    assert recovered.name.startswith("quarantine-synthetic-session-")
    assert not (recovered / "manifest.json").exists()


def test_low_disk_and_managed_budget_fail_before_capture(tmp_path, monkeypatch):
    usage = recording.shutil.disk_usage(tmp_path)
    monkeypatch.setattr(
        recording.shutil,
        "disk_usage",
        lambda path: type(usage)(usage.total, usage.used, 0),
    )
    with pytest.raises(RecordingError, match="low_disk"):
        recorder_at(tmp_path)


def test_total_budget_rejects_initialization(tmp_path):
    with pytest.raises(RecordingError, match="budget"):
        recorder_at(tmp_path, limits=RecorderLimits(managed_budget_bytes=1))


def test_fresh_writer_is_invisible_to_historical_lock_discovery(tmp_path):
    recorder = recorder_at(tmp_path)
    active = recorder.path / ".active-v3"
    try:
        assert active.is_file()
        assert not active.is_symlink()
        assert active.read_bytes() == b"P"
        identity = active.stat()
        assert list(tmp_path.glob("*/.active")) == []
        with active.open("rb") as pending:
            for mode in (fcntl.LOCK_SH, fcntl.LOCK_EX):
                with pytest.raises(BlockingIOError):
                    fcntl.flock(pending, mode | fcntl.LOCK_NB)
        for allow_incomplete in (False, True):
            with pytest.raises(RecordingError):
                RecordingReader(recorder.path, allow_incomplete=allow_incomplete)
        assert recover_recordings(tmp_path) == ()
    finally:
        manifest = asyncio.run(recorder.finalize())
    assert manifest.complete
    assert active.read_bytes() == b"C"
    committed = active.stat()
    assert (committed.st_dev, committed.st_ino) == (identity.st_dev, identity.st_ino)
    assert list(tmp_path.glob("*/.active")) == []
    with RecordingReader(recorder.path) as reader:
        assert reader.manifest == manifest


@pytest.mark.parametrize("complete", [False, True])
@pytest.mark.parametrize("lock_name", [".active-v3", ".active"])
def test_retention_preserves_active_and_open_reader_sessions(
    tmp_path, lock_name, complete
):
    first = Recorder(
        tmp_path,
        session_id="first",
        clock_id="clock",
        limits=RecorderLimits(retention_max_sessions=1),
    )
    if not complete:
        first.mark_incomplete("synthetic_capture_gap")
    assert asyncio.run(first.finalize()).complete is complete
    assert (first.path / ".active-v3").read_bytes() == b"C"
    if lock_name == ".active":
        (first.path / ".active-v3").rename(first.path / lock_name)
        (first.path / lock_name).write_bytes(b"")
    reader = RecordingReader(first.path, allow_incomplete=not complete)
    with (first.path / lock_name).open("rb") as active:
        with pytest.raises(BlockingIOError):
            fcntl.flock(active, fcntl.LOCK_EX | fcntl.LOCK_NB)
    assert recover_recordings(tmp_path) == ()
    second = Recorder(
        tmp_path,
        session_id="second",
        clock_id="clock",
        limits=RecorderLimits(retention_max_sessions=1),
    )
    assert first.path.exists()  # Open reader holds a shared retention lock.
    third = Recorder(
        tmp_path,
        session_id="third",
        clock_id="clock",
        limits=RecorderLimits(retention_max_sessions=1),
    )
    assert second.path.exists()  # An active writer cannot be evicted.
    reader.close()
    assert asyncio.run(second.finalize()).complete
    assert asyncio.run(third.finalize()).complete
    fourth = Recorder(
        tmp_path,
        session_id="fourth",
        clock_id="clock",
        limits=RecorderLimits(retention_max_sessions=1),
    )
    assert not first.path.exists()
    assert asyncio.run(fourth.finalize()).complete


def test_recovery_quarantines_partial_files_without_claiming_success(tmp_path):
    interrupted = tmp_path / "interrupted"
    interrupted.mkdir()
    (interrupted / ".active").touch()
    (interrupted / "raw.jsonl.gz.partial").write_bytes(b"not a gzip")
    (recovered,) = recover_recordings(tmp_path)
    assert recovered.name.startswith("quarantine-interrupted-")
    assert (recovered / "raw.jsonl.gz.partial").read_bytes() == b"not a gzip"
    assert not (recovered / "manifest.json").exists()


def test_concurrent_finalize_has_single_immutable_result(tmp_path):
    recorder = recorder_at(tmp_path)

    async def finish():
        results = await asyncio.gather(recorder.finalize(), recorder.finalize())
        assert results[0] is results[1]
        return results[0]

    assert asyncio.run(finish()).complete


def test_invalid_session_paths_are_rejected_without_side_effects(tmp_path):
    for session in ("../escape", "/absolute", "a/b", "."):
        with pytest.raises(ValueError):
            Recorder(tmp_path, session_id=session, clock_id="clock")
    assert list(tmp_path.iterdir()) == []


def test_serialization_runs_only_on_owned_worker(tmp_path, monkeypatch):
    spec = fixture_stream()
    raw, event = fixture_message(spec)
    recorder = recorder_at(tmp_path)
    original = recording.wire.dumps
    threads = []

    def observed(*args, **kwargs):
        threads.append(threading.current_thread().name)
        return original(*args, **kwargs)

    monkeypatch.setattr(recording.wire, "dumps", observed)
    recorder.append_raw(raw)
    recorder.append_events((event,))
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    assert threads
    assert all(name.startswith("recorder-") for name in threads)


def test_oversized_row_fails_writer_without_claiming_complete(tmp_path):
    recorder = recorder_at(tmp_path, limits=RecorderLimits(max_row_bytes=16))
    recorder.append_raw(fixture_message(fixture_stream())[0])
    manifest = asyncio.run(recorder.finalize())
    assert not manifest.complete
    assert any("oversized raw row" in reason for reason in manifest.incomplete_reasons)


def test_reader_rejects_incompatible_manifest_adapter_revision(tmp_path):
    path, _, _, _ = capture(tmp_path)
    manifest_path = path / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["streams"][0]["adapter_revision"] = "unsupported-future-revision"
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(RecordingError, match="verification"):
        RecordingReader(path)


@pytest.mark.parametrize(
    ("missing_reference", "forged_connection"),
    [(True, False), (True, True), (False, True)],
)
def test_reader_requires_source_reference_and_receive_provenance(
    tmp_path, missing_reference, forged_connection
):
    recorder = recorder_at(tmp_path)
    raw, event = fixture_message(fixture_stream())
    event = replace(
        event,
        raw_ref=None if missing_reference else raw.ref(),
        connection_id="forged" if forged_connection else event.connection_id,
    )
    recorder.append_raw(raw)
    recorder.append_events((event,))
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    reason = (
        "raw event reference" if missing_reference else "receive provenance mismatch"
    )
    with pytest.raises(RecordingError, match=reason):
        RecordingReader(recorder.path)


@pytest.mark.parametrize("kind", ["book", "ack", "heartbeat", "rejection"])
def test_missing_public_raw_never_verifies_as_complete(tmp_path, kind):
    recorder = recorder_at(tmp_path)
    _, event = fixture_message(fixture_stream())
    if kind != "book":
        event = replace(event, payload=Control(kind, "synthetic_public"))
    recorder.append_events((event,))
    manifest = asyncio.run(recorder.finalize())
    assert not manifest.complete
    assert "missing_required_raw_evidence" in manifest.incomplete_reasons
    with pytest.raises(RecordingError, match="incomplete"):
        RecordingReader(recorder.path)
    with pytest.raises(RecordingError, match="missing required raw evidence"):
        RecordingReader(recorder.path, allow_incomplete=True)


def test_local_origin_cannot_override_indexed_public_raw(tmp_path):
    spec = fixture_stream()
    recorder = recorder_at(tmp_path)
    raw, _ = fixture_message(spec)
    local = synthetic_envelope(
        spec.instrument,
        Gap("synthetic_local", None, None, True, False, (spec.stream_id,)),
        key=spec.key,
        source_mode="ws_snapshot",
    )
    recorder.append_raw(raw)
    recorder.append_events((local,))
    manifest = asyncio.run(recorder.finalize())
    assert not manifest.complete
    assert "conflicting_local_raw_origin" in manifest.incomplete_reasons
    with pytest.raises(RecordingError, match="local origin conflicts"):
        RecordingReader(recorder.path, allow_incomplete=True)


@pytest.mark.parametrize("field", ["code_revision", "provenance", "license"])
@pytest.mark.parametrize("value", [True, None, {}, b"bytes", "", "x" * 4097])
def test_invalid_capture_metadata_is_rejected_before_filesystem_writes(
    tmp_path, field, value
):
    root = tmp_path / "not-created"
    with pytest.raises(ValueError, match=field):
        Recorder(root, session_id="metadata", clock_id="clock", **{field: value})
    assert not root.exists()


def test_initial_metadata_is_bounded_before_session_creation(tmp_path, monkeypatch):
    root = tmp_path / "not-created"
    monkeypatch.setattr(recording, "_MANIFEST_LIMIT", 1024)
    with pytest.raises(ValueError, match="oversized initial session metadata"):
        Recorder(
            root,
            session_id="metadata",
            clock_id="clock",
            config=(("large", "x" * 4096),),
        )
    assert not root.exists()


def test_initial_metadata_reservation_respects_managed_budget(tmp_path):
    root = tmp_path / "captures"
    with pytest.raises(RecordingError, match="budget"):
        Recorder(
            root,
            session_id="metadata",
            clock_id="clock",
            provenance="x" * 4096,
            limits=RecorderLimits(managed_budget_bytes=128 * 1024),
        )
    assert not (root / "metadata" / "session.json").exists()
    assert sum(p.stat().st_size for p in root.rglob("*") if p.is_file()) <= 128 * 1024


@pytest.mark.parametrize("lock_name", [".active-v3", ".active"])
def test_recovery_reconciles_manifest_before_catalog_crash(tmp_path, lock_name):
    path, manifest, _, event = capture(tmp_path)
    if lock_name == ".active":
        # Pre-review schema-3 captures used the historical empty lock file.
        (path / ".active-v3").rename(path / lock_name)
        (path / lock_name).write_bytes(b"")
    lock_bytes = (path / lock_name).read_bytes()
    manifest_bytes = (path / "manifest.json").read_bytes()
    with sqlite3.connect(tmp_path / "catalog.sqlite3") as db:
        db.execute(
            "UPDATE sessions SET state='active',bytes=0 WHERE session_id=?",
            (manifest.session_id,),
        )
    with RecordingReader(path) as reader:
        assert next(reader.iter_batches()).events == (event,)
        with (path / lock_name).open("rb") as active:
            with pytest.raises(BlockingIOError):
                fcntl.flock(active, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert recover_recordings(tmp_path) == ()
        with sqlite3.connect(tmp_path / "catalog.sqlite3") as db:
            assert db.execute(
                "SELECT state FROM sessions WHERE session_id=?",
                (manifest.session_id,),
            ).fetchone() == ("active",)
    assert recover_recordings(tmp_path) == ()
    assert (path / lock_name).read_bytes() == lock_bytes
    assert (path / "manifest.json").read_bytes() == manifest_bytes
    if lock_name == ".active":
        assert not (path / ".active-v3").exists()
    else:
        assert not (path / ".active").exists()
    actual_size = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    with sqlite3.connect(tmp_path / "catalog.sqlite3") as db:
        row = db.execute(
            "SELECT path,state,bytes FROM sessions WHERE session_id=?",
            (manifest.session_id,),
        ).fetchone()
    assert row == (path.name, "complete", actual_size)
    successor = Recorder(
        tmp_path,
        session_id="successor",
        clock_id="clock",
        limits=RecorderLimits(retention_max_sessions=1),
    )
    assert not path.exists()
    assert asyncio.run(successor.finalize()).complete


def test_retention_counts_actual_files_not_catalog_estimates(tmp_path):
    path, _, _, _ = capture(tmp_path)
    # Ancillary managed bytes are intentionally absent from manifest file totals.
    (path / "operator-diagnostic.bin").write_bytes(b"x" * (1024 * 1024))
    with sqlite3.connect(tmp_path / "catalog.sqlite3") as db:
        db.execute("UPDATE sessions SET bytes=0")
    actual_root_bytes = sum(
        p.stat().st_size for p in tmp_path.rglob("*") if p.is_file()
    )
    successor = Recorder(
        tmp_path,
        session_id="successor",
        clock_id="clock",
        limits=RecorderLimits(managed_budget_bytes=actual_root_bytes - 1),
    )
    assert not path.exists()
    assert asyncio.run(successor.finalize()).complete


def test_schema_three_groups_rows_without_splitting_transactions(tmp_path, monkeypatch):
    import pyarrow.parquet as pq

    first, second = fixture_stream(), fixture_stream("second-stream")
    recorder = recorder_at(
        tmp_path,
        streams=(first, second),
        limits=RecorderLimits(parquet_batch_count=4, parquet_buffer_count=6),
    )
    expected = []
    for ordinal in range(1, 11):
        spec = first if ordinal % 2 else second
        raw, event = fixture_message(spec, ordinal)
        recorder.append_raw(raw)
        recorder.append_events((event,))
        expected.append(event)
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    assert manifest.schema_version == 3
    files = [f for f in manifest.files if f.kind == "normalized"]
    assert len(files) == 4
    assert all(1 < f.row_count <= 4 for f in files)
    reads = []
    original = pq.ParquetFile.read_row_group

    def observed(self, index, *args, **kwargs):
        reads.append(index)
        return original(self, index, *args, **kwargs)

    monkeypatch.setattr(pq.ParquetFile, "read_row_group", observed)
    with RecordingReader(recorder.path) as reader:
        assert len(reads) == len(files)
        assert [b.events[0] for b in reader.iter_batches()] == expected
        assert len(reads) == len(files)
        assert reader.query_history(limit=2) == tuple(expected[:2])
        with sqlite3.connect(recorder.path / "index.sqlite3") as db:
            assert db.execute("SELECT max(row_offset) FROM batches").fetchone()[0] > 0


@pytest.mark.parametrize("group_count", [1, 8])
def test_checkpoint_groups_share_exact_auxiliary_state(tmp_path, group_count):
    streams = fixture_stream(), fixture_stream("second-stream")
    recorder = recorder_at(
        tmp_path,
        streams=streams,
        limits=RecorderLimits(checkpoint_group_count=group_count),
    )
    for ordinal, spec in enumerate(streams, 1):
        raw, event = fixture_message(spec, ordinal)
        recorder.append_raw(raw)
        recorder.append_events((event,))
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    assert manifest.checkpoint_count == 2
    assert len([f for f in manifest.files if f.kind == "checkpoint_aux"]) == 1
    assert len([f for f in manifest.files if f.kind == "checkpoint"]) == (
        2 if group_count == 1 else 1
    )
    with RecordingReader(recorder.path) as reader:
        checkpoints = tuple(reader.iter_checkpoints())
        assert len(checkpoints) == 2
        assert checkpoints[0].observer_state is checkpoints[1].observer_state
        assert {c.checkpoint.stream_id for c in checkpoints} == {
            s.stream_id for s in streams
        }


@pytest.mark.parametrize("kind", ["raw", "normalized", "checkpoint", "checkpoint_aux"])
def test_warm_reader_cache_does_not_bypass_symlink_boundaries(tmp_path, kind):
    path, manifest, raw, _ = capture(tmp_path / "captures")
    with RecordingReader(path) as reader:
        target = path / next(f.path for f in manifest.files if f.kind == kind)
        outside = tmp_path / "outside"
        outside.write_bytes(target.read_bytes())
        target.unlink()
        target.symlink_to(outside)
        with pytest.raises(RecordingError, match="symlink"):
            if kind == "raw":
                reader.raw_frame(raw.stream_id, raw.ingest_ordinal)
            elif kind == "normalized":
                next(reader.iter_batches())
            else:
                next(reader.iter_checkpoints())


def test_reader_caches_obey_count_and_byte_limits(tmp_path):
    recorder = recorder_at(
        tmp_path,
        limits=RecorderLimits(reader_cache_count=2, reader_cache_bytes=256 * 1024),
    )
    for ordinal in range(1, 6):
        raw, event = fixture_message(fixture_stream(), ordinal)
        recorder.append_raw(raw)
        recorder.append_events((event,))
    assert asyncio.run(recorder.finalize()).complete
    with RecordingReader(recorder.path) as reader:
        assert len(tuple(reader.iter_batches())) == 5
        assert len(tuple(reader.iter_raw())) == 5
        for cache in (
            reader._raw_cache,
            reader._group_cache,
            reader._batch_cache,
            reader._checkpoint_cache,
            reader._aux_cache,
        ):
            assert len(cache.entries) <= 2
            assert cache.used_bytes <= 256 * 1024


def test_schema_one_capture_is_explicitly_rejected(tmp_path):
    path, _, _, _ = capture(tmp_path)
    manifest_path = path / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["schema_version"] = "1"
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(RecordingError, match="invalid manifest"):
        RecordingReader(path)


def test_retention_commits_deletion_before_budget_rescan(tmp_path):
    paths = []
    for session in ("first", "second"):
        recorder = Recorder(tmp_path, session_id=session, clock_id="clock")
        assert asyncio.run(recorder.finalize()).complete
        (recorder.path / "diagnostic.bin").write_bytes(b"x" * (256 * 1024))
        paths.append(recorder.path)
    total = sum(p.stat().st_size for p in tmp_path.rglob("*") if p.is_file())
    oldest = sum(p.stat().st_size for p in paths[0].rglob("*") if p.is_file())
    initial_payload = recording._json(
        {
            "schema_version": str(recording.STORAGE_SCHEMA_VERSION),
            "session_id": "third",
            "clock_id": "clock",
            "streams": [],
            "config": [],
            "code_revision": "unknown",
            "provenance": "public market data",
            "license": "unspecified",
            "created_wall_ns": str(time.time_ns()),
        }
    )
    reservation = len(initial_payload) + 128 * 1024
    third = Recorder(
        tmp_path,
        session_id="third",
        clock_id="clock",
        limits=RecorderLimits(managed_budget_bytes=total - oldest + reservation + 1024),
    )
    assert not paths[0].exists()
    assert paths[1].exists(), (
        "transient rollback journal must not evict a second session"
    )
    manifest = asyncio.run(third.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    with RecordingReader(third.path) as reader:
        assert reader.manifest == manifest


def test_multiple_large_atomic_rows_share_a_readable_parquet_group(tmp_path):
    import pyarrow.parquet as pq

    limits = RecorderLimits(max_row_bytes=8 * 1024 * 1024)
    recorder = recorder_at(tmp_path, limits=limits)
    expected = []
    for ordinal in (1, 2):
        raw, event = fixture_message(fixture_stream(), ordinal)
        event = replace(event, payload=Control("ack", detail="x" * 4096))
        sample_bytes = len(recording.wire.dumps((event,), canonical=False))
        count = 6 * 1024 * 1024 // sample_bytes
        events = tuple(replace(event, event_index=index) for index in range(count))
        row_bytes = len(recording.wire.dumps(events, canonical=False))
        assert 5 * 1024 * 1024 < row_bytes < limits.max_row_bytes
        expected.append(events)
        recorder.append_raw(raw)
        recorder.append_events(events)
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    (normalized,) = (file for file in manifest.files if file.kind == "normalized")
    metadata = pq.ParquetFile(recorder.path / normalized.path).metadata
    assert metadata.num_row_groups == 1
    group = metadata.row_group(0)
    assert group.num_rows == 2
    assert group.total_byte_size > limits.max_row_bytes + 1024 * 1024
    with RecordingReader(recorder.path) as reader:
        assert [batch.events for batch in reader.iter_batches()] == expected


@pytest.mark.parametrize("interruption_stage", ["before", "partial", "after"])
def test_retention_recovers_durable_deletion_without_evicting_newer_session(
    tmp_path, monkeypatch, interruption_stage
):
    paths = []
    for session in ("older", "newer"):
        recorder = Recorder(tmp_path, session_id=session, clock_id="clock")
        assert asyncio.run(recorder.finalize()).complete
        paths.append(recorder.path)
    original_rmtree = recording.shutil.rmtree

    def interrupted_removal(path):
        if interruption_stage == "partial":
            (path / ".active-v3").unlink()
            (path / "manifest.json").unlink()
        elif interruption_stage == "after":
            original_rmtree(path)
        raise OSError("synthetic interruption at retention filesystem boundary")

    limits = RecorderLimits(retention_max_sessions=2)
    with monkeypatch.context() as patch:
        patch.setattr(recording.shutil, "rmtree", interrupted_removal)
        with pytest.raises(OSError, match="synthetic interruption"):
            Recorder(
                tmp_path, session_id="interrupted", clock_id="clock", limits=limits
            )
    with sqlite3.connect(tmp_path / "catalog.sqlite3") as db:
        assert db.execute(
            "SELECT state FROM sessions WHERE session_id='older'"
        ).fetchone() == ("deleting",)
    assert paths[0].exists() == (interruption_stage != "after")
    assert paths[1].exists()
    if interruption_stage == "before":
        with RecordingReader(paths[0]):
            assert recover_recordings(tmp_path) == ()
            assert paths[0].exists()
            with sqlite3.connect(tmp_path / "catalog.sqlite3") as db:
                assert db.execute(
                    "SELECT state FROM sessions WHERE session_id='older'"
                ).fetchone() == ("deleting",)
    assert recover_recordings(tmp_path) == ()
    assert not paths[0].exists()
    with sqlite3.connect(tmp_path / "catalog.sqlite3") as db:
        assert db.execute("SELECT session_id,state FROM sessions").fetchall() == [
            ("newer", "complete")
        ]
    successor = Recorder(
        tmp_path, session_id="successor", clock_id="clock", limits=limits
    )
    manifest = asyncio.run(successor.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    with RecordingReader(paths[1]) as reader:
        assert reader.manifest.session_id == "newer"


def test_recovery_discards_missing_finalized_catalog_rows(tmp_path):
    paths = []
    for session in ("missing", "retained"):
        recorder = Recorder(tmp_path, session_id=session, clock_id="clock")
        assert asyncio.run(recorder.finalize()).complete
        paths.append(recorder.path)
    # Simulate a missing directory with a still-finalized catalog row, not a
    # successful current-protocol deletion. It must not consume retention count.
    recording.shutil.rmtree(paths[0])
    assert recover_recordings(tmp_path) == ()
    with sqlite3.connect(tmp_path / "catalog.sqlite3") as db:
        assert db.execute("SELECT session_id FROM sessions").fetchall() == [
            ("retained",)
        ]
    successor = Recorder(
        tmp_path,
        session_id="successor",
        clock_id="clock",
        limits=RecorderLimits(retention_max_sessions=2),
    )
    assert asyncio.run(successor.finalize()).complete
    with RecordingReader(paths[1]) as reader:
        assert reader.manifest.complete


def test_full_depth_periodic_checkpoints_preserve_lexical_levels_and_restore(tmp_path):
    from src.workstation.adapters.binance import BinanceGlobalAdapter
    from src.workstation.projection import RecordingProjection

    instrument = synthetic_instrument(
        venue="binance-global", api_family="spot-v3", native_symbol="BTCUSDT"
    )
    key = SubscriptionKey.for_instrument(instrument, depth=5000)
    reducer = BinanceGlobalAdapter().new_reducer(instrument, key)
    spec = StreamSpec(
        StreamId("full-depth"),
        instrument,
        key,
        reducer.adapter_revision,
        reducer.config_hash,
    )
    recorder = recorder_at(
        tmp_path,
        streams=(spec,),
        limits=RecorderLimits(checkpoint_interval_batches=2),
    )
    changes = tuple(
        LevelChange(
            side,
            Decimal(f"{price}.00"),
            Decimal("1.000" if price % 2 == 0 else "1.00"),
        )
        for side, prices in (
            ("bid", range(10_000, 5_000, -1)),
            ("ask", range(10_001, 15_001)),
        )
        for price in prices
    )
    expected_raw, expected_events = [], []
    for ordinal in range(1, 4):
        raw = synthetic_frame(
            f"synthetic full-depth source {ordinal}".encode(),
            stream_id=spec.stream_id,
            ordinal=ordinal,
            mono_ns=ordinal,
        )
        event = synthetic_envelope(
            instrument,
            BookUpdate("snapshot", changes, 5000) if ordinal == 1 else Control("ack"),
            key=key,
            stream_id=spec.stream_id,
            ordinal=ordinal,
            source_mode="rest_snapshot",
            raw_ref=raw.ref(),
        )
        expected_raw.append(raw)
        expected_events.append((event,))
        recorder.append_raw(raw)
        recorder.append_events((event,))
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    assert manifest.checkpoint_count == 2
    with RecordingReader(recorder.path) as reader:
        assert list(reader.iter_raw()) == expected_raw
        assert [batch.events for batch in reader.iter_batches()] == expected_events
        checkpoints = list(reader.iter_checkpoints())
        assert [item.delivery_index for item in checkpoints] == [3, 2]
        for item in checkpoints:
            book = item.checkpoint.book
            assert book is not None
            assert len(book.bids) == len(book.asks) == 5000
            assert str(book.bids[-1].price) == "5001.00"
            assert str(book.asks[-1].price) == "15000.00"
            assert str(book.bids[0].quantity) == "1.000"
            assert str(book.bids[1].quantity) == "1.00"
            projection = RecordingProjection((spec,))
            projection.restore((item.checkpoint,), item.observer_state)
            assert projection.books() == (book,)
            assert projection.checkpoints() == (item.checkpoint,)
            assert projection.checkpoint_state() == item.observer_state


@pytest.mark.parametrize(
    "reason", ["queue_overflow", "writer_failed:OSError:disk", "finalize_timeout"]
)
def test_terminal_failure_survives_full_incomplete_reason_capacity(tmp_path, reason):
    recorder = recorder_at(tmp_path)
    for index in range(64):
        recorder.mark_incomplete(f"source_capture_lost:synthetic_{index}")
    assert not recorder.health.terminal_failure
    recorder.mark_incomplete(reason)
    assert recorder.health.terminal_failure
    assert len(recorder.health.incomplete_reasons) == 64
    with pytest.raises(RecordingError, match="required recorder sink failed"):
        recorder.append_raw(fixture_message(fixture_stream())[0])
    manifest = asyncio.run(recorder.finalize())
    assert reason in manifest.incomplete_reasons
    assert not manifest.complete


def test_failed_manifest_seal_is_terminal_even_at_reason_capacity(
    tmp_path, monkeypatch
):
    atomic = recording._atomic

    def fail_manifest(path, payload):
        if path.name == "manifest.json":
            raise OSError("injected manifest sealing failure")
        return atomic(path, payload)

    monkeypatch.setattr(recording, "_atomic", fail_manifest)
    recorder = recorder_at(tmp_path)
    raw, event = fixture_message(fixture_stream())
    recorder.append_raw(raw)
    recorder.append_events((event,))
    for index in range(64):
        recorder.mark_incomplete(f"source_gap:{index}")
    manifest = asyncio.run(recorder.finalize())
    assert not (recorder.path / "manifest.json").exists()
    assert not manifest.complete
    assert recorder.health.terminal_failure
    assert "finalization_failed:OSError" in manifest.incomplete_reasons


def test_post_manifest_rename_finalize_timeout_crash_copy_is_not_promoted(
    tmp_path, monkeypatch
):
    entered, release = threading.Event(), threading.Event()
    recorder = recorder_at(tmp_path / "live", limits=RecorderLimits(finalize_timeout=2))
    raw, event = fixture_message(fixture_stream())
    recorder.append_raw(raw)
    recorder.append_events((event,))
    sync_dir = recording._sync_dir

    def blocked_manifest_sync(path):
        if path == recorder.path and (path / "manifest.json").exists():
            entered.set()
            if not release.wait(10):
                raise OSError("synthetic manifest sync barrier expired")
        sync_dir(path)

    monkeypatch.setattr(recording, "_sync_dir", blocked_manifest_sync)
    snapshot_root = tmp_path / "crash"
    snapshot_root.mkdir()
    abandoned = snapshot_root / recorder.path.name

    async def bounded_finalize():
        return await asyncio.wait_for(recorder.finalize(), timeout=5)

    try:
        manifest = asyncio.run(bounded_finalize())
        assert entered.is_set(), "writer must reach the post-manifest-rename boundary"
        assert not manifest.complete
        assert "finalize_timeout" in manifest.incomplete_reasons
        assert recorder.health.terminal_failure
        assert recorder._thread.is_alive()
        assert (recorder.path / ".active-v3").read_bytes() == b"P"
        assert list((tmp_path / "live").glob("*/.active")) == []
        with (recorder.path / ".active-v3").open("rb") as pending:
            for mode in (fcntl.LOCK_SH, fcntl.LOCK_EX):
                with pytest.raises(BlockingIOError):
                    fcntl.flock(pending, mode | fcntl.LOCK_NB)
        for allow_incomplete in (False, True):
            with pytest.raises(RecordingError):
                RecordingReader(recorder.path, allow_incomplete=allow_incomplete)
        published = (recorder.path / "manifest.json").read_bytes()
        assert json.loads(published)["complete"] is True
        # Copy only this fresh synthetic session, never the live root catalog.
        # The copy represents a crash before the blocked writer can clean up.
        shutil.copytree(recorder.path, abandoned)
        assert recover_recordings(tmp_path / "live") == ()
    finally:
        release.set()
        recorder._thread.join(5)
    assert not recorder._thread.is_alive()
    assert (recorder.path / ".active-v3").read_bytes() == b"P"
    assert (abandoned / ".active-v3").read_bytes() == b"P"
    assert list((tmp_path / "live").glob("*/.active")) == []
    assert list(snapshot_root.glob("*/.active")) == []
    assert (abandoned / "manifest.json").read_bytes() == published
    for allow_incomplete in (False, True):
        with pytest.raises(RecordingError):
            RecordingReader(abandoned, allow_incomplete=allow_incomplete)
    (quarantined,) = recover_recordings(snapshot_root)
    assert quarantined.name.startswith(f"quarantine-{recorder.path.name}-")
    assert not abandoned.exists()
    assert (quarantined / ".active-v3").read_bytes() == b"P"
    assert (quarantined / "manifest.json").read_bytes() == published
    with sqlite3.connect(snapshot_root / "catalog.sqlite3") as db:
        assert (
            db.execute(
                "SELECT session_id FROM sessions WHERE state IN ('complete','incomplete')"
            ).fetchall()
            == []
        )


@pytest.mark.parametrize("status", [b"", b"P", b"X", b"CC", b"C\n"])
def test_uncommitted_or_malformed_status_after_owner_loss_is_quarantined(
    tmp_path, status
):
    path, _, _, _ = capture(tmp_path)
    active = path / ".active-v3"
    active.write_bytes(status)
    published = (path / "manifest.json").read_bytes()
    assert json.loads(published)["complete"] is True
    with active.open("rb") as unowned:
        fcntl.flock(unowned, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(unowned, fcntl.LOCK_UN)
    for allow_incomplete in (False, True):
        with pytest.raises(RecordingError):
            RecordingReader(path, allow_incomplete=allow_incomplete)
    (quarantined,) = recover_recordings(tmp_path)
    assert not path.exists()
    assert quarantined.name.startswith(f"quarantine-{path.name}-")
    assert (quarantined / ".active-v3").read_bytes() == status
    assert (quarantined / "manifest.json").read_bytes() == published
    for allow_incomplete in (False, True):
        with pytest.raises(RecordingError):
            RecordingReader(quarantined, allow_incomplete=allow_incomplete)
    with sqlite3.connect(tmp_path / "catalog.sqlite3") as db:
        assert (
            db.execute(
                "SELECT session_id FROM sessions WHERE state IN ('complete','incomplete')"
            ).fetchall()
            == []
        )


@pytest.mark.parametrize(
    "invalid_lock", ["new_symlink", "historical_symlink", "ambiguous"]
)
def test_reader_rejects_symlink_and_ambiguous_ownership_locks(tmp_path, invalid_lock):
    path, _, _, _ = capture(tmp_path / "captures")
    active = path / ".active-v3"
    if invalid_lock == "ambiguous":
        (path / ".active").touch()
    else:
        if invalid_lock == "historical_symlink":
            active.rename(path / ".active")
            active = path / ".active"
            active.write_bytes(b"")
        external = tmp_path / "external-lock"
        active.rename(external)
        active.symlink_to(external)
    with pytest.raises(RecordingError):
        RecordingReader(path)


def test_queue_byte_boundary_counts_shared_immutable_fields_per_occurrence(
    tmp_path, monkeypatch
):
    from dataclasses import fields, is_dataclass
    import sys

    def resident_size(value):
        size = sys.getsizeof(value)
        if is_dataclass(value):
            return size + sum(
                resident_size(getattr(value, field.name)) for field in fields(value)
            )
        if isinstance(value, (tuple, frozenset)):
            return size + sum(resident_size(item) for item in value)
        return size

    raw, event = fixture_message(fixture_stream())
    events = (event, replace(event, event_index=1, payload=Control("ack")))
    byte_limit = resident_size(raw) + resident_size(events)
    entered, release = threading.Event(), threading.Event()
    original = Recorder._write_raw

    def blocked(self, frame):
        entered.set()
        release.wait(5)
        original(self, frame)

    monkeypatch.setattr(Recorder, "_write_raw", blocked)
    recorder = recorder_at(tmp_path, limits=RecorderLimits(queue_bytes=byte_limit))
    try:
        recorder.append_raw(raw)
        assert entered.wait(2)
        recorder.append_events(events)
        assert recorder.health.queue_bytes == byte_limit
        assert recorder.health.queue_count == 2
        with pytest.raises(RecordingError, match="capacity"):
            recorder.append_raw(fixture_message(fixture_stream(), 2)[0])
        assert recorder.health.terminal_failure
    finally:
        release.set()
        manifest = asyncio.run(recorder.finalize())
    assert manifest.raw_count == 1
    assert manifest.event_count == 2
    with RecordingReader(recorder.path, allow_incomplete=True) as reader:
        assert next(reader.iter_batches()).events == events


@pytest.mark.parametrize("interval", [100, 1000])
@pytest.mark.parametrize("boundary", ["gap", "source_change", "reset", "disconnect"])
def test_sparse_periodic_checkpoints_still_retain_every_recovery_boundary(
    tmp_path, boundary, interval
):
    spec = fixture_stream()
    recorder = recorder_at(
        tmp_path, limits=RecorderLimits(checkpoint_interval_batches=interval)
    )
    raw, event = fixture_message(spec)
    recorder.append_raw(raw)
    recorder.append_events((event,))
    payload = (
        Gap("synthetic_boundary", 2, 2, True, True, (spec.stream_id,))
        if boundary == "gap"
        else Control(boundary)
    )
    control = synthetic_envelope(
        spec.instrument,
        payload,
        key=spec.key,
        ordinal=2,
        source_mode="ws_snapshot",
    )
    if boundary == "source_change":
        control = replace(
            control,
            connection_epoch=1,
            connection_id="next-connection",
            segment_id="next-source-segment",
        )
    recorder.append_events((control,))
    raw, event = fixture_message(spec, 3)
    if boundary == "source_change":
        raw = replace(
            raw,
            connection_epoch=control.connection_epoch,
            connection_id=control.connection_id,
        )
        event = replace(
            event,
            connection_epoch=control.connection_epoch,
            connection_id=control.connection_id,
            segment_id=control.segment_id,
            raw_ref=raw.ref(),
        )
    recorder.append_raw(raw)
    recorder.append_events((event,))
    manifest = asyncio.run(recorder.finalize())
    assert manifest.batch_count == 3
    assert manifest.checkpoint_count == 2
    with RecordingReader(recorder.path, allow_incomplete=True) as reader:
        boundary_delivery = 1 if boundary == "source_change" else 2
        assert [item.delivery_index for item in reader.iter_checkpoints()] == [
            3,
            boundary_delivery,
        ]
        assert [batch.events[0].ingest_ordinal for batch in reader.iter_batches()] == [
            1,
            2,
            3,
        ]
        if boundary == "source_change":
            from src.workstation.replay import ReplaySession

            session = ReplaySession(reader)
            try:
                session.seek_delivery(3)
                final_hash = session.state_hash
                assert session.books()[0].connection_epoch == 1
                session.seek_delivery(2)
                assert session.books() == ()
                session.step()
                assert session.state_hash == final_hash
            finally:
                session.close()


@pytest.mark.parametrize("interval", [100, 1000])
def test_explicit_periodic_cadence_bounds_checkpoint_seek_work(tmp_path, interval):
    from src.workstation.replay import ReplaySession

    spec = fixture_stream()
    recorder = recorder_at(
        tmp_path,
        # Admit this finite test burst independently of worker scheduling.
        limits=RecorderLimits(
            queue_count=2 * interval + 1, checkpoint_interval_batches=interval
        ),
    )
    raw, event = fixture_message(spec)
    recorder.append_raw(raw)
    recorder.append_events((event,))
    for ordinal in range(2, 2 * interval + 1):
        recorder.append_events(
            (
                synthetic_envelope(
                    spec.instrument,
                    Control("clock_tick"),
                    key=spec.key,
                    ordinal=ordinal,
                    source_mode="ws_snapshot",
                ),
            )
        )
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    assert manifest.batch_count == 2 * interval
    assert manifest.checkpoint_count == 2
    with RecordingReader(recorder.path) as reader:
        assert [item.delivery_index for item in reader.iter_checkpoints()] == [
            2 * interval,
            interval,
        ]
        target = 2 * interval - 1
        nearest = next(reader.iter_checkpoints(before_delivery=target))
        assert nearest.delivery_index == interval
        suffix = tuple(
            reader.iter_batches(
                start_delivery=nearest.delivery_index + 1, stop_delivery=target
            )
        )
        assert len(suffix) == interval - 1
        assert tuple(reader.iter_checkpoints(before_delivery=interval - 1)) == ()
        resumed = ReplaySession(reader, checkpoint_policy="reject")
        linear = ReplaySession(reader)
        try:
            resumed.seek(target)
            linear.step(target)
            assert resumed.checkpoint_status == "restored"
            assert resumed.cursor == linear.cursor
            assert resumed.book_hash == linear.book_hash
            assert resumed.state_hash == linear.state_hash
        finally:
            resumed.close()
            linear.close()
