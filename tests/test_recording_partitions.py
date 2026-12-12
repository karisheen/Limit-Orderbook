"""Real-disk, synthetic-only contracts for partitioned normalized groups."""

import asyncio
from dataclasses import replace
from pathlib import Path
import sqlite3
import threading

import pyarrow.parquet as pq
import pytest

from src.workstation import recording
from src.workstation.events import Control, synthetic_envelope
from src.workstation.recording import RecorderLimits, RecordingError, RecordingReader
from tests.test_recording import fixture_message, fixture_stream, recorder_at


def _round(recorder, streams, raw_rows, batches, *, width=1):
    pending = []
    for spec in streams:
        raw, event = fixture_message(spec, len(raw_rows) + 1)
        recorder.append_raw(raw)
        raw_rows.append(raw)
        pending.append(tuple(replace(event, event_index=i) for i in range(width)))
    # Receive order and source-transaction delivery order intentionally differ.
    for events in reversed(pending):
        recorder.append_events(events)
        batches.append(events)


def _finish(recorder, raw_rows, batches):
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    assert manifest.schema_version == 3
    assert manifest.gaps == ()
    assert manifest.raw_count == len(raw_rows)
    assert manifest.batch_count == len(batches)
    assert manifest.event_count == sum(map(len, batches))
    with RecordingReader(recorder.path) as reader:
        assert list(reader.iter_raw()) == raw_rows
        actual = list(reader.iter_batches())
        assert [batch.delivery_index for batch in actual] == list(
            range(1, len(batches) + 1)
        )
        assert [batch.events for batch in actual] == batches
        assert reader.query_history(limit=manifest.event_count) == tuple(
            event for events in batches for event in events
        )
        for delivery, events in enumerate(batches, 1):
            for event in events:
                assert (
                    reader.resolve_delivery(event.ingest_ordinal, event.event_index)
                    == delivery
                )
    return manifest


def _groups(path, manifest):
    """Check real index locations and physical atomic rows, grouped by stream."""
    groups = {}
    indexed_deliveries = []
    with sqlite3.connect(path / "index.sqlite3") as db:
        for file in manifest.files:
            if file.kind != "normalized":
                continue
            rows = db.execute(
                "SELECT stream,delivery,row_group,row_offset,event_count "
                "FROM batches WHERE path=? ORDER BY row_offset",
                (file.path,),
            ).fetchall()
            assert len(rows) == file.row_count
            assert {row[0] for row in rows} == {file.stream_id}
            assert [row[2] for row in rows] == [0] * len(rows)
            assert [row[3] for row in rows] == list(range(len(rows)))
            parquet = pq.ParquetFile(path / file.path)
            assert parquet.metadata.num_row_groups == 1
            assert parquet.metadata.num_rows == len(rows)
            assert parquet.read(
                columns=["delivery_index", "event_count"]
            ).to_pydict() == {
                "delivery_index": [row[1] for row in rows],
                "event_count": [row[4] for row in rows],
            }
            groups.setdefault(file.stream_id, []).append(len(rows))
            indexed_deliveries.extend(row[1] for row in rows)
        assert (
            db.execute("SELECT count(*) FROM raw").fetchone()[0] == manifest.raw_count
        )
        assert (
            db.execute("SELECT count(*) FROM checkpoints").fetchone()[0]
            == manifest.checkpoint_count
        )
    # No delivery is split between files, duplicated, or omitted.
    assert sorted(indexed_deliveries) == list(range(1, manifest.batch_count + 1))
    return groups


@pytest.mark.parametrize("dynamic", [False, True])
def test_dense_first_groups_spread_without_splitting_source_transactions(
    tmp_path, dynamic
):
    cap = 32
    streams = tuple(fixture_stream(f"dense-{i}") for i in range(8))
    interval = len(streams) * cap - 1
    recorder = recorder_at(
        tmp_path,
        streams=() if dynamic else streams,
        limits=RecorderLimits(
            parquet_batch_count=cap, checkpoint_interval_batches=interval
        ),
    )
    if dynamic:
        for spec in streams:
            recorder.register_stream(spec)
    raw_rows, batches = [], []
    for _ in range(2 * cap + 1):
        _round(recorder, streams, raw_rows, batches, width=2)
    manifest = _finish(recorder, raw_rows, batches)
    assert manifest.streams == streams
    groups = _groups(recorder.path, manifest)
    first = [groups[spec.stream_id][0] for spec in streams]
    # Two near-full waves, with at most four first groups at either target.
    assert sorted(first) == [29, 29, 29, 30, 31, 31, 31, 32]
    assert all(len(groups[spec.stream_id]) == 3 for spec in streams)
    assert all(cap - 1 <= groups[spec.stream_id][1] <= cap for spec in streams)
    assert batches[0][0].ingest_ordinal > batches[1][0].ingest_ordinal
    # Cadence checkpoints straddle the first and subsequent partition seals.
    positions = {interval, 2 * interval, len(batches)}
    assert manifest.checkpoint_count == len(positions) * len(streams)
    with RecordingReader(recorder.path) as reopened:
        checkpoints = list(reopened.iter_checkpoints())
        assert {(cp.delivery_index, cp.checkpoint.stream_id) for cp in checkpoints} == {
            (delivery, spec.stream_id) for delivery in positions for spec in streams
        }
        for cp in checkpoints:
            latest = next(
                events[-1]
                for events in reversed(batches[: cp.delivery_index])
                if events[0].stream_id == cp.checkpoint.stream_id
            )
            assert cp.checkpoint.ordinal == latest.ingest_ordinal
            assert cp.checkpoint.event_index == latest.event_index
            assert cp.observer_state


def test_near_full_companions_do_not_shorten_cold_or_isolated_partitions(tmp_path):
    cold, lead, peer, lagging, isolated = (
        fixture_stream(name) for name in ("cold", "lead", "peer", "lagging", "isolated")
    )
    recorder = recorder_at(
        tmp_path,
        streams=(cold, lead, peer, lagging, isolated),
        limits=RecorderLimits(parquet_batch_count=32),
    )
    raw_rows, batches = [], []
    _round(recorder, (cold,), raw_rows, batches)
    for _ in range(30):
        _round(recorder, (lagging, peer, lead), raw_rows, batches)
    _round(recorder, (peer, lead), raw_rows, batches)
    _round(recorder, (lead,), raw_rows, batches)
    # Only peer is one row short when lead seals; lagging must stay intact.
    _round(recorder, (lagging,), raw_rows, batches)
    for _ in range(32):
        _round(recorder, (isolated,), raw_rows, batches)
    manifest = _finish(recorder, raw_rows, batches)
    assert _groups(recorder.path, manifest) == {
        lead.stream_id: [32],
        peer.stream_id: [31],
        lagging.stream_id: [31],
        isolated.stream_id: [32],
        cold.stream_id: [1],
    }


def test_global_pressure_consumes_first_targets_before_dense_arrivals(tmp_path):
    cold = tuple(fixture_stream(f"cold-{i}") for i in range(8))
    hot = tuple(fixture_stream(f"hot-{i}") for i in range(8))
    recorder = recorder_at(
        tmp_path,
        streams=cold + hot,
        limits=RecorderLimits(parquet_batch_count=32, parquet_buffer_count=256),
    )
    raw_rows, batches = [], []
    for _ in range(20):
        _round(recorder, cold, raw_rows, batches)
    for _ in range(12):
        _round(recorder, hot, raw_rows, batches)
    # Exactly 256 pending rows force every partition out before its first target.
    for _ in range(33):
        _round(recorder, hot, raw_rows, batches)
    manifest = _finish(recorder, raw_rows, batches)
    groups = _groups(recorder.path, manifest)
    assert all(groups[spec.stream_id] == [20] for spec in cold)
    for spec in hot:
        initial, full, tail = groups[spec.stream_id]
        assert initial == 12
        assert 31 <= full <= 32
        assert full + tail == 33


def test_forced_and_cadence_checkpoints_cross_companion_partition_seals(tmp_path):
    first, second = fixture_stream("first"), fixture_stream("second")
    recorder = recorder_at(
        tmp_path,
        streams=(first, second),
        limits=RecorderLimits(parquet_batch_count=16, checkpoint_interval_batches=29),
    )
    raw_rows, batches = [], []
    for _ in range(15):
        _round(recorder, (second, first), raw_rows, batches)
    boundary = synthetic_envelope(
        first.instrument,
        Control("disconnect"),
        key=first.key,
        stream_id=first.stream_id,
        ordinal=31,
        source_mode="ws_snapshot",
    )
    recorder.append_events((boundary,))
    batches.append((boundary,))
    raw, event = fixture_message(second, 32)
    recorder.append_raw(raw)
    recorder.append_events((event,))
    raw_rows.append(raw)
    batches.append((event,))
    manifest = _finish(recorder, raw_rows, batches)
    assert _groups(recorder.path, manifest) == {
        first.stream_id: [16],
        second.stream_id: [15, 1],
    }
    assert manifest.checkpoint_count == 6
    with RecordingReader(recorder.path) as reader:
        assert {
            (cp.delivery_index, cp.checkpoint.stream_id)
            for cp in reader.iter_checkpoints()
        } == {
            (delivery, spec.stream_id)
            for delivery in (29, 31, 32)
            for spec in (first, second)
        }
        assert [
            batch.events
            for batch in reader.iter_batches(start_delivery=29, stop_delivery=32)
        ] == batches[28:32]


@pytest.mark.parametrize("cap", [1, 8])
def test_small_group_caps_keep_independent_partition_boundaries(tmp_path, cap):
    streams = tuple(fixture_stream(f"small-{i}") for i in range(4))
    recorder = recorder_at(
        tmp_path, streams=streams, limits=RecorderLimits(parquet_batch_count=cap)
    )
    raw_rows, batches = [], []
    for _ in range(2 * cap + 1):
        _round(recorder, streams, raw_rows, batches)
    manifest = _finish(recorder, raw_rows, batches)
    assert _groups(recorder.path, manifest) == {
        spec.stream_id: [cap, cap, 1] for spec in streams
    }


def test_companion_partition_persistence_failure_is_terminal_before_finalize(
    tmp_path, monkeypatch
):
    streams = tuple(fixture_stream(f"fault-{i}") for i in range(4))
    failed = threading.Event()
    persisted = []
    replace_file = recording.os.replace

    def fail_companion(source, destination):
        destination = Path(destination)
        if destination.suffix == ".parquet":
            persisted.append((Path(source), destination))
            if len(persisted) == 2:
                failed.set()
                raise OSError("synthetic companion partition persistence fault")
        return replace_file(source, destination)

    monkeypatch.setattr(recording.os, "replace", fail_companion)
    recorder = recorder_at(
        tmp_path, streams=streams, limits=RecorderLimits(parquet_batch_count=32)
    )
    raw_rows, batches = [], []
    try:
        for _ in range(31):
            _round(recorder, streams, raw_rows, batches)
        # Only this stream reaches its count limit. The next file is a companion,
        # not a second count-trigger or the final flush-all.
        _round(recorder, (streams[-1],), raw_rows, batches)
        assert failed.wait(5), "companion was not persisted before finalize"
    finally:
        manifest = asyncio.run(recorder.finalize())
    assert not manifest.complete
    assert any(
        "writer_failed:OSError:synthetic companion partition" in reason
        for reason in manifest.incomplete_reasons
    )
    assert recorder.health.terminal_failure
    assert recorder.health.state == "incomplete"
    assert len(persisted) == 2
    assert pq.ParquetFile(persisted[0][1]).metadata.num_rows == 32
    assert pq.ParquetFile(persisted[1][0]).metadata.num_rows == 31
    assert not persisted[1][1].exists()
    with sqlite3.connect(recorder.path / "index.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM batches").fetchone()[0] == 0
    with pytest.raises(RecordingError):
        recorder.append_raw(fixture_message(streams[0], len(raw_rows) + 1)[0])
    for allow_incomplete in (False, True):
        with pytest.raises(RecordingError):
            RecordingReader(recorder.path, allow_incomplete=allow_incomplete)
