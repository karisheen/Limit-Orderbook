"""Bounded synthetic archive byte/row/LRU ledgers; no alias/reference oracle."""

import asyncio
from dataclasses import fields
import gzip
from itertools import product
import json
import os
import shutil
import sqlite3
import sys

import pytest

from src.workstation import recording, wire
from src.workstation.book import BookCheckpoint
from src.workstation.events import EventEnvelope
from src.workstation.recording import RecorderLimits, RecordingError, RecordingReader
from tests.test_recording import (
    fixture_message,
    fixture_raw_member,
    fixture_stream,
    recorder_at,
)
from tests.test_recording_sharing import _reseal


DEEP = os.environ.get("PHASE3_DEEP") == "1"
HISTORIES = tuple(
    "".join(word) for word in product("123v", repeat=3 if DEEP else 2)
) + (
    "1213v231",
    "312132v",
    "vv123v",
    "123321",
)


@pytest.fixture(scope="module")
def raw_archive(tmp_path_factory):
    root = tmp_path_factory.mktemp("resource-raw")
    triples = tuple(
        fixture_raw_member(b"x" * size, ordinal)
        for ordinal, size in enumerate((8, 96, 2048), 1)
    )
    recorder = recorder_at(root)
    for frame, _, _ in triples:
        recorder.append_raw(frame)
    assert asyncio.run(recorder.finalize()).complete
    return recorder.path, triples


@pytest.fixture(scope="module")
def grouped_archive(tmp_path_factory):
    specs = tuple(fixture_stream(f"resource-{n}") for n in range(3))
    recorder = recorder_at(tmp_path_factory.mktemp("resource-groups"), streams=specs)
    for ordinal, spec in enumerate(specs, 1):
        raw, event = fixture_message(spec, ordinal)
        recorder.append_raw(raw)
        recorder.append_events((event,))
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete
    return recorder.path, manifest


def _limits(path, **changes):
    target = path / "manifest.json"
    manifest = json.loads(target.read_bytes())
    manifest["limits"].update({key: str(value) for key, value in changes.items()})
    target.write_text(json.dumps(manifest))


def _charge(frame):
    # RawFrame has scalar fields: count each retained occurrence, not JSON,
    # compressed length, payload length alone, or distinct Python identities.
    resident = sys.getsizeof(frame) + sum(
        sys.getsizeof(getattr(frame, field.name)) for field in fields(frame)
    )
    key = (str(frame.stream_id), frame.ingest_ordinal)
    return resident + sys.getsizeof(key) + sum(map(sys.getsizeof, key)) + 256


class Ledger:
    def __init__(self, charges, capacity, budget):
        self.charges, self.capacity, self.budget = charges, capacity, budget
        self.order = []

    def access(self, ordinal):
        if ordinal in self.order:
            self.order.remove(ordinal)
        elif self.charges[ordinal] > self.budget:
            return
        else:
            while self.order and (
                len(self.order) == self.capacity
                or sum(self.charges[n] for n in self.order) + self.charges[ordinal]
                > self.budget
            ):
                self.order.pop(0)
        self.order.append(ordinal)

    def check(self, reader, prefix):
        entries = reader._raw_cache.entries
        assert [key[1] for key in entries] == self.order, (prefix, "LRU order")
        expected = [self.charges[n] for n in self.order]
        assert [entry[1] for entry in entries.values()] == expected, (prefix, "charge")
        assert reader._raw_cache.used_bytes == sum(expected), (prefix, "total charge")


def _drive(reader, frames, word, capacity, budget):
    ledger = Ledger(
        {n: _charge(frame) for n, frame in frames.items()}, capacity, budget
    )
    ledger.check(reader, "")
    for position, action in enumerate(word, 1):
        if action == "v":
            reader.verify()
            ledger.order.clear()
            for ordinal in frames:
                ledger.access(ordinal)
        else:
            ordinal = int(action)
            assert (
                reader.raw_frame(frames[ordinal].stream_id, ordinal) == frames[ordinal]
            )
            ledger.access(ordinal)
        ledger.check(reader, word[:position])


@pytest.mark.parametrize("profile", ["count", "bytes", "exact", "refuse"])
def test_generated_raw_cache_prefixes(raw_archive, tmp_path, profile):
    source, triples = raw_archive
    path = shutil.copytree(source, tmp_path / "archive")
    frames = {n: triple[0] for n, triple in enumerate(triples, 1)}
    charges = [_charge(frame) for frame in frames.values()]
    capacity, budget = {
        "count": (2, sum(charges)),
        "bytes": (3, charges[0] + charges[1]),
        "exact": (3, charges[0]),
        "refuse": (3, charges[0] - 1),
    }[profile]
    _limits(path, reader_cache_count=capacity, reader_cache_bytes=budget)
    for word in HISTORIES:
        reader = RecordingReader(path, verify=False)
        try:
            _drive(reader, frames, word, capacity, budget)
        finally:
            reader.close()
        assert not reader._raw_cache.entries
        assert reader._raw_cache.used_bytes == 0


@pytest.mark.parametrize(
    "fault,word", [("undercharge", "1"), ("fifo", "121"), ("leak", "1v")]
)
def test_cache_ledger_rejects_mutants(raw_archive, tmp_path, monkeypatch, fault, word):
    source, triples = raw_archive
    path = shutil.copytree(source, tmp_path / "archive")
    frames = {n: triple[0] for n, triple in enumerate(triples, 1)}
    budget = sum(_charge(frame) for frame in frames.values())
    _limits(path, reader_cache_count=2, reader_cache_bytes=budget)
    with RecordingReader(path, verify=False) as reader:
        cache = reader._raw_cache
        with monkeypatch.context() as patch:
            if fault == "undercharge":
                original = cache.put
                patch.setattr(
                    cache,
                    "put",
                    lambda key, value, size: original(
                        key, value, size - sys.getsizeof(value.payload)
                    ),
                )
            elif fault == "fifo":
                patch.setattr(
                    cache,
                    "get",
                    lambda key: cache.entries[key][0] if key in cache.entries else None,
                )
            else:
                patch.setattr(cache, "clear", cache.entries.clear)
            with pytest.raises(
                AssertionError, match="LRU order" if fault == "fifo" else "charge"
            ):
                _drive(reader, frames, word, 2, budget)
    # A fresh real owner must pass the identical witness without the fault.
    with RecordingReader(path, verify=False) as reader:
        _drive(reader, frames, word, 2, budget)


@pytest.mark.parametrize("layout", range(12 if DEEP else 4))
@pytest.mark.parametrize("tail", ["exact", "over", "crc", "truncated", "garbage"])
def test_multimember_raw_budget_and_later_tails(raw_archive, tmp_path, layout, tail):
    source, triples = raw_archive
    path = shutil.copytree(source, tmp_path / "archive")
    frame, row, original = triples[-1]
    with sqlite3.connect(path / "index.sqlite3") as db:
        relative, offset = db.execute(
            "SELECT path,offset FROM raw WHERE ordinal='3'"
        ).fetchone()
    target = path / relative
    earlier = target.read_bytes()[:offset]
    cut = 1 + layout * 137
    parts = (row[:cut], b"", row[cut:-1], row[-1:], b"")
    blob = b"".join(gzip.compress(part, mtime=0) for part in parts)
    if tail == "crc":
        blob = blob[:-8] + bytes([blob[-8] ^ 1]) + blob[-7:]
    elif tail == "truncated":
        blob = blob[:-1]
    elif tail == "garbage":
        blob += b"not-a-gzip-member"
    bound = len(row) - (tail == "over")
    assert len(frame.payload) < bound and len(blob) < bound
    assert _charge(frame) > len(frame.payload)

    def install(compressed, limit):
        target.write_bytes(earlier + compressed)
        with sqlite3.connect(path / "index.sqlite3") as db:
            db.execute("UPDATE raw SET length=? WHERE ordinal='3'", (len(compressed),))
        _reseal(path, max_row_bytes=limit)

    install(blob, bound)
    with RecordingReader(path, verify=False) as reader:
        assert reader.raw_frame(triples[0][0].stream_id, 1) == triples[0][0]
        if tail == "exact":
            assert reader.raw_frame(frame.stream_id, 3) == frame
            reader.verify()
        else:
            message = "oversized decompressed row" if tail == "over" else "gzip"
            with pytest.raises(RecordingError, match=message):
                reader.raw_frame(frame.stream_id, 3)
            assert (str(frame.stream_id), 3) not in reader._raw_cache.entries
            with pytest.raises(RecordingError, match=message):
                reader.verify()
            assert not reader._verified
    # Repair while no immutable SQLite owner is open, then verify all evidence.
    install(original, len(row))
    with RecordingReader(path) as reader:
        assert list(reader.iter_raw()) == [triple[0] for triple in triples]


@pytest.mark.parametrize(
    "extra,message", [(0, "truncated compressed row"), (1, "oversized compressed row")]
)
def test_compressed_index_length_is_not_payload_charge(
    raw_archive, tmp_path, extra, message
):
    source, triples = raw_archive
    path = shutil.copytree(source, tmp_path / "archive")
    bound = len(triples[-1][1])
    _limits(path, max_row_bytes=bound)
    # Only the indexed declaration grows; never allocate a megabyte of padding.
    with sqlite3.connect(path / "index.sqlite3") as db:
        db.execute(
            "UPDATE raw SET length=? WHERE ordinal='3'", (bound + 1024 * 1024 + extra,)
        )
    _reseal(path)
    with RecordingReader(path, verify=False) as reader:
        with pytest.raises(RecordingError, match=message):
            reader.raw_frame(triples[-1][0].stream_id, 3)
        assert not reader._raw_cache.entries and reader._raw_cache.used_bytes == 0


@pytest.mark.parametrize("delta", [0, -1])
def test_raw_writer_lf_bound(tmp_path, delta):
    frame, row, compressed = fixture_raw_member(b"a" * 128)
    assert len(frame.payload) < len(compressed) < len(row)
    recorder = recorder_at(
        tmp_path, limits=RecorderLimits(max_row_bytes=len(row) + delta)
    )
    recorder.append_raw(frame)
    manifest = asyncio.run(recorder.finalize())
    if delta == 0:
        assert manifest.complete
        with RecordingReader(recorder.path) as reader:
            assert list(reader.iter_raw()) == [frame]
    else:
        assert not manifest.complete
        assert any(
            "oversized raw row" in reason for reason in manifest.incomplete_reasons
        )
        assert manifest.raw_count == 0
        with pytest.raises(RecordingError, match="incomplete"):
            RecordingReader(recorder.path)


@pytest.mark.parametrize("dimension", ["row", "group", "count"])
@pytest.mark.parametrize("delta", [0, -1])
def test_full_checkpoint_group_boundaries(grouped_archive, tmp_path, dimension, delta):
    source, manifest = grouped_archive
    path = shutil.copytree(source, tmp_path / "archive")
    (descriptor,) = (item for item in manifest.files if item.kind == "checkpoint")
    payload = gzip.decompress((path / descriptor.path).read_bytes())
    rows = payload.splitlines(keepends=True)
    assert len(rows) == descriptor.row_count == 3
    assert all(row.endswith(b"\n") for row in rows)
    assert all(len(wire.loads(row, tuple[int, BookCheckpoint])) == 2 for row in rows)
    changes = {
        "max_row_bytes": len(payload),
        "checkpoint_group_bytes": len(payload),
        "checkpoint_group_count": len(rows),
    }
    key = {
        "row": "max_row_bytes",
        "group": "checkpoint_group_bytes",
        "count": "checkpoint_group_count",
    }[dimension]
    changes[key] += delta
    _limits(path, **changes)
    if delta == 0:
        with RecordingReader(path) as reader:
            assert {
                record.checkpoint.stream_id for record in reader.iter_checkpoints()
            } == {spec.stream_id for spec in manifest.streams}
    else:
        message = {
            "row": "oversized decompressed row",
            "group": "oversized checkpoint row group",
            "count": "checkpoint row group count outside bounds",
        }[dimension]
        with pytest.raises(RecordingError, match=message):
            RecordingReader(path)


@pytest.mark.parametrize("kind", ["normalized", "checkpoint_aux"])
@pytest.mark.parametrize("delta", [0, -1])
def test_non_jsonl_payload_bound_has_no_extra_lf(
    grouped_archive, tmp_path, kind, delta
):
    source, manifest = grouped_archive
    path = shutil.copytree(source, tmp_path / "archive")
    descriptor = next(item for item in manifest.files if item.kind == kind)
    if kind == "normalized":
        import pyarrow.parquet as pq

        table = pq.ParquetFile(path / descriptor.path).read_row_group(0)
        payload = table.column("payload")[0].as_py()
        delivery = table.column("delivery_index")[0].as_py()
        expected = wire.loads(payload, tuple[EventEnvelope, ...])
    else:
        payload = gzip.decompress((path / descriptor.path).read_bytes())
        expected = wire.loads(payload, bytes)
    _limits(path, max_row_bytes=len(payload) + delta)
    # Other files can be larger: these are selected-read limits, not a claim
    # that the lowered bound admits the entire three-stream archive.
    with RecordingReader(path, verify=False) as reader:

        def read_selected():
            if kind == "normalized":
                (batch,) = reader.iter_batches(
                    start_delivery=delivery, stop_delivery=delivery
                )
                assert batch.delivery_index == delivery
                return batch.events
            return reader._checkpoint_aux(descriptor.path)

        if delta == 0:
            assert read_selected() == expected
        else:
            message = (
                "oversized normalized payload"
                if kind == "normalized"
                else "oversized decompressed row"
            )
            with pytest.raises(RecordingError, match=message):
                read_selected()
            cache = reader._batch_cache if kind == "normalized" else reader._aux_cache
            assert not cache.entries and cache.used_bytes == 0


@pytest.mark.parametrize("fail", [False, True])
def test_verify_and_close_reclaim_every_cache(grouped_archive, monkeypatch, fail):
    source, _ = grouped_archive
    reader = RecordingReader(source)
    caches = (
        reader._raw_cache,
        reader._group_cache,
        reader._batch_cache,
        reader._checkpoint_cache,
        reader._aux_cache,
        reader._file_paths,
    )
    try:
        assert all(cache.entries and cache.used_bytes > 0 for cache in caches)
        original = recording._hash
        cuts: list[str] = []

        def observe(path):
            if not cuts:
                assert all(
                    not cache.entries and cache.used_bytes == 0 for cache in caches
                )
                cuts.append("cleared-before-validation")
                if fail:
                    raise OSError("synthetic verification read failure")
            return original(path)

        with monkeypatch.context() as patch:
            patch.setattr(recording, "_hash", observe)
            if fail:
                with pytest.raises(RecordingError, match="capture verification failed"):
                    reader.verify()
                assert not reader._verified
                assert all(
                    not cache.entries and cache.used_bytes == 0 for cache in caches
                )
            else:
                reader.verify()
        assert cuts == ["cleared-before-validation"]
        reader.verify()
        assert reader._verified
        assert all(cache.entries and cache.used_bytes > 0 for cache in caches)
    finally:
        reader.close()
    assert all(not cache.entries and cache.used_bytes == 0 for cache in caches)
    assert reader._connection is None and reader._active.closed
