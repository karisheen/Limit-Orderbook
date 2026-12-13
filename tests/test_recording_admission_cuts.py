"""Caller-visible admission cuts using generated, non-market evidence."""

import asyncio
import sqlite3
import threading

import pytest

from src.workstation.events import EventEnvelope, Gap, RawFrame, synthetic_envelope
from src.workstation.recording import (
    RecorderLimits,
    RecordingError,
    RecordingReader,
    recover_recordings,
)
from tests.test_recording import fixture_message, fixture_stream, recorder_at


def _verify_publication(recorder, manifest, *, raw, batches):
    published = (recorder.path / "manifest.json").read_bytes()
    for recovery_pass in range(3):
        if recovery_pass:
            assert recover_recordings(recorder.root) == ()
        assert (recorder.path / "manifest.json").read_bytes() == published
        if not manifest.complete:
            with pytest.raises(RecordingError, match="incomplete"):
                RecordingReader(recorder.path)
        with RecordingReader(
            recorder.path, allow_incomplete=not manifest.complete
        ) as reader:
            assert reader.manifest == manifest
            assert tuple(reader.iter_raw()) == raw
            deliveries = tuple(reader.iter_batches())
            assert tuple(batch.events for batch in deliveries) == batches
            assert tuple(batch.delivery_index for batch in deliveries) == tuple(
                range(1, len(batches) + 1)
            )
        with sqlite3.connect(recorder.root / "catalog.sqlite3") as db:
            assert db.execute(
                "SELECT path,state FROM sessions WHERE session_id=?",
                (manifest.session_id,),
            ).fetchone() == (
                recorder.path.name,
                "complete" if manifest.complete else "incomplete",
            )


@pytest.mark.parametrize("reject", [False, True])
def test_stream_descriptor_is_published_only_after_admission(tmp_path, reject):
    first, second = fixture_stream(), fixture_stream("new-stream")
    recorder = recorder_at(
        tmp_path, limits=RecorderLimits(queue_bytes=1) if reject else RecorderLimits()
    )
    raw, event = fixture_message(second)
    try:
        if reject:
            with pytest.raises(RecordingError, match="capacity"):
                recorder.register_stream(second)
            with pytest.raises(RecordingError):
                recorder.register_stream(second)
            with pytest.raises(RecordingError):
                recorder.append_raw(raw)
            with pytest.raises(RecordingError):
                recorder.append_events((event,))
            existing_raw, existing_event = fixture_message(first)
            with pytest.raises(RecordingError, match="failed"):
                recorder.append_raw(existing_raw)
            with pytest.raises(RecordingError, match="failed"):
                recorder.append_events((existing_event,))
        else:
            recorder.register_stream(second)
            recorder.register_stream(second)
            recorder.append_raw(raw)
            recorder.append_events((event,))
    finally:
        manifest = asyncio.run(recorder.finalize())

    assert manifest.complete == (not reject)
    assert manifest.streams == ((first,) if reject else (first, second))
    assert manifest.incomplete_reasons == (("queue_overflow",) if reject else ())
    assert recorder.health.terminal_failure is reject
    assert recorder.last_delivery_index == (0 if reject else 1)
    if reject:
        with pytest.raises(RecordingError):
            recorder.register_stream(second)
    _verify_publication(
        recorder,
        manifest,
        raw=() if reject else (raw,),
        batches=() if reject else ((event,),),
    )


def _finalize_at_gap_cut(recorder, gap, raw, event, monkeypatch):
    writer_entered, writer_release = threading.Event(), threading.Event()
    gap_entered, gap_release = threading.Event(), threading.Event()
    failures, results = [], []
    write_raw, mark_incomplete = recorder._write_raw, recorder.mark_incomplete

    def held_write(frame):
        # Keep the real writer outside the condition during the one-shot probe;
        # otherwise its transient ownership could mask the historical race.
        writer_entered.set()
        assert writer_release.wait(10), "raw writer was not released"
        write_raw(frame)

    def held_mark(reason):
        if reason == "source_capture_lost:loss":
            gap_entered.set()
            assert gap_release.wait(10), "gap admission was not released"
        mark_incomplete(reason)

    def append_gap():
        try:
            recorder.append_events((gap,))
        except BaseException as exc:
            failures.append(exc)

    def probe_and_finalize():
        try:
            # Never wait on a condition possibly held by the paused admission.
            if not recorder._condition.acquire(blocking=False):
                return
            recorder._condition.release()
            writer_release.set()
            results.append(asyncio.run(recorder.finalize()))
        except BaseException as exc:
            failures.append(exc)

    monkeypatch.setattr(recorder, "_write_raw", held_write)
    monkeypatch.setattr(recorder, "mark_incomplete", held_mark)
    producer = threading.Thread(target=append_gap, daemon=True)
    finalizer = threading.Thread(target=probe_and_finalize, daemon=True)
    try:
        recorder.append_raw(raw)
        assert writer_entered.wait(10), "raw writer did not reach the rendezvous"
        recorder.append_events((event,))
        producer.start()
        assert gap_entered.wait(10), "admitted gap did not reach its status update"
        finalizer.start()
        finalizer.join(10)
        assert not finalizer.is_alive(), "finalize did not finish in the open cut"
    finally:
        # In the fixed path the producer owns the condition. Release it before
        # any joining, health inspection, or public finalization can take it.
        gap_release.set()
        writer_release.set()
        if producer.ident is not None:
            producer.join(10)
        if finalizer.ident is not None:
            finalizer.join(10)
    assert not producer.is_alive()
    assert not finalizer.is_alive()
    assert not failures, failures
    return results


@pytest.mark.parametrize("concurrent_finalize", [False, True])
def test_admitted_capture_loss_cannot_publish_complete(
    tmp_path, monkeypatch, concurrent_finalize
):
    spec = fixture_stream()
    recorder = recorder_at(tmp_path)
    raw, event = fixture_message(spec)
    gap = synthetic_envelope(
        spec.instrument,
        Gap("loss", 2, 2, True, True, (spec.stream_id,)),
        key=spec.key,
        stream_id=spec.stream_id,
        ordinal=2,
        source_mode="ws_snapshot",
    )
    expected_raw: tuple[RawFrame, ...] = (raw,)
    expected_batches: tuple[tuple[EventEnvelope, ...], ...] = ((event,), (gap,))
    raced_results = []
    try:
        if concurrent_finalize:
            raced_results = _finalize_at_gap_cut(recorder, gap, raw, event, monkeypatch)
        else:
            recorder.append_raw(raw)
            recorder.append_events((event,))
            recorder.append_events((gap,))
            # Truthful loss evidence is not terminal: later deliveries survive.
            assert not recorder.health.terminal_failure
            later_raw, later_event = fixture_message(spec, 3)
            recorder.append_raw(later_raw)
            recorder.append_events((later_event,))
            expected_raw += (later_raw,)
            expected_batches += ((later_event,),)
    finally:
        manifest = asyncio.run(recorder.finalize())

    assert all(result == manifest for result in raced_results)
    assert not manifest.complete
    assert manifest.incomplete_reasons == ("source_capture_lost:loss",)
    assert manifest.gaps == (gap,)
    assert not recorder.health.terminal_failure
    assert recorder.last_delivery_index == len(expected_batches)
    with pytest.raises(RecordingError, match="closed"):
        recorder.append_events((gap,))
    _verify_publication(recorder, manifest, raw=expected_raw, batches=expected_batches)
