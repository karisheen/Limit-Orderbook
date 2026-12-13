"""Synthetic normalized-only alias ledger; not legacy authorship authentication.

The fixture's projection-derived expected bytes are deliberately discarded. This
oracle uses nine authored actions, integer revisions/positions and literal depth.
Raw payloads in that fixture are synthetic scaffolding, not venue replay inputs.
"""

from dataclasses import dataclass, replace
import gzip
from hashlib import sha256
import json
import os
import random
import sqlite3

import pytest

from src.workstation import wire
from src.workstation.book import BookCheckpoint, ReducerState
from src.workstation.events import StreamId
from src.workstation.replay import ReplaySession
from src.workstation.recording import RecordingReader
from tests.test_recording_sharing import (
    _index,
    _json,
    _replace_row,
    _reseal,
    _row,
    _shared_capture,
)

TRACE = (
    ("cold", "snapshot"),
    ("hot", "snapshot"),
    ("hot", "snapshot"),
    ("hot", "snapshot"),
    ("cold", "lexical"),
    ("cold", "gap"),
    ("cold", "reset"),
    ("cold", "lexical"),
    ("hot", "snapshot"),
)
ORIGINAL = (("99.00", "1.000"), ("101.00", "2.000"))
LEXICAL = (("99.0", "1.0"), ("101.0", "2.0"))
AUX = tuple[
    int,
    int,
    str,
    tuple[tuple[str, str, int, str, bool, str], ...],
    tuple[tuple[str, str, str, str], ...],
]


@dataclass(frozen=True)
class Owned:
    position: int | None = None
    observation: int | None = None
    epoch: int = 0
    revision: int = 0
    levels: tuple = ()
    valid: bool = False


def _ledger():
    cuts: list[dict[str, Owned]] = [{}]
    for delivery, (stream, action) in enumerate(TRACE, 1):
        state = cuts[-1].copy()
        old = state.get(stream, Owned())
        if action == "reset":
            state[stream] = Owned(epoch=1)
        elif action == "gap":
            state[stream] = replace(old, position=delivery, valid=False)
        else:
            state[stream] = Owned(
                delivery,
                delivery,
                old.epoch,
                old.revision + 1,
                LEXICAL if action == "lexical" else ORIGINAL,
                True,
            )
        cuts.append(state)
    return cuts


def _depth(book):
    return tuple(
        (str(level.price), str(level.quantity)) for level in (*book.bids, *book.asks)
    )


def _book(book, expected, label):
    if not expected.levels:
        assert book is None, label + "/bookless"
        return
    assert book is not None, label + "/book"
    assert (
        _depth(book),
        book.revision,
        book.connection_epoch,
        book.asof.ingest_ordinal,
        book.asof.event_index,
        book.quality.integrity,
        book.quality.capture_complete,
    ) == (
        expected.levels,
        expected.revision,
        expected.epoch,
        expected.observation,
        0,
        "valid" if expected.valid else "invalid",
        True,
    ), label + "/depth-origin-quality"


def _state(state, expected, label):
    assert (
        state.epoch,
        state.revision,
        state.last_order,
        state.initialized,
        state.synchronized,
        None if state.last_event is None else state.last_event.ingest_ordinal,
        _depth(state),
        str(state.segment_id),
    ) == (
        expected.epoch,
        expected.revision,
        None if expected.position is None else (expected.position, 0),
        expected.valid,
        expected.valid,
        expected.position,
        expected.levels,
        "synthetic-segment",
    ), label + "/native"
    _book(state.book, expected, label)


def _owner(session, cut, cuts, label):
    assert session.cursor.delivery_index == cut, label + "/delivery"
    assert (session.cursor.ordinal, session.cursor.event_index) == (cut, 0), label
    assert set(session.projection.reducers) == set(cuts[cut]), label + "/streams"
    for stream, expected in cuts[cut].items():
        checkpoint = session.projection.reducers[stream].checkpoint()
        _state(
            wire.loads(checkpoint.reducer_state, ReducerState),
            expected,
            f"{label}/{stream}",
        )
    published = [
        expected for _, expected in sorted(cuts[cut].items()) if expected.levels
    ]
    assert len(session.books()) == len(published), label + "/published-count"
    for book, expected in zip(session.books(), published, strict=True):
        _book(book, expected, label + "/published")


def _physical(path, cuts):
    descriptors = _index(path)
    expected_keys = {
        (d, stream)
        for d in range(1, 10)
        for stream, state in cuts[d].items()
        if state.position is not None
    }
    assert set(descriptors) == expected_keys
    assert len({row[:2] for row in descriptors.values()}) == 16
    origins = {}
    for (delivery, stream), descriptor in sorted(descriptors.items()):
        payload = _row(path, descriptor)
        value = wire.loads(payload, tuple[int, BookCheckpoint] | tuple[int, int, bytes])
        expected = cuts[delivery][stream]
        label = f"D{delivery}/{stream}"
        if expected.position == delivery:
            assert len(value) == 2 and value[0] == delivery, label + "/full"
            origins[stream] = (delivery, sha256(payload).digest())
        else:
            assert value == (delivery, *origins[stream]), label + "/last-origin"
    return descriptors


def _logical(reader, path, descriptors, cuts):
    items = {
        (item.delivery_index, str(item.checkpoint.stream_id)): item
        for item in reader.iter_checkpoints()
    }
    assert set(items) == set(descriptors)
    for (delivery, stream), item in items.items():
        expected = cuts[delivery][stream]
        label = f"D{delivery}/{stream}"
        cp = item.checkpoint
        assert (cp.ordinal, cp.event_index) == (expected.position, 0), label
        _book(cp.book, expected, label + "/outer")
        _state(wire.loads(cp.reducer_state, ReducerState), expected, label)
        # Physical hashing/decoding is evidence, not the expected state oracle.
        aux_path = descriptors[delivery, stream][2]
        own_aux = wire.loads(gzip.decompress((path / aux_path).read_bytes()), bytes)
        assert item.observer_state == own_aux, label + "/own-aux"
        assert aux_path.endswith(f"aux-{sha256(own_aux).hexdigest()}.json.gz")
        version, _, _, entries, dedup = wire.loads(own_aux, AUX)
        assert version == 2 and dedup == (), label + "/aux-header"
        expected_entries = tuple(
            (
                name,
                "ws_snapshot",
                state.epoch,
                "synthetic-segment",
                True,
                items[delivery, name].checkpoint.state_hash
                if state.position is not None
                else "",
            )
            for name, state in sorted(cuts[delivery].items())
        )
        assert entries == expected_entries, label + "/aux-ownership"
    assert items[4, "cold"].observer_state != items[1, "cold"].observer_state


def _caches(reader):
    return tuple(
        getattr(reader, f"_{name}_cache")
        for name in ("raw", "group", "batch", "checkpoint", "aux")
    )


@pytest.mark.parametrize(
    "count,byte_limit", [(64, 32 * 1024 * 1024), (2, 32 * 1024 * 1024), (2, 1)]
)
def test_alias_ledger_cold_warm_evicted_cuts_and_fresh_suffix(
    tmp_path, count, byte_limit
):
    path, _, _ = _shared_capture(
        tmp_path, extended=True, cache_count=count, cache_bytes=byte_limit
    )
    cuts = _ledger()
    descriptors = _physical(path, cuts)
    order = [4, 9, 6, 0, 7, 2, 8, 1, 5, 3]
    if os.environ.get("PHASE3_DEEP") == "1":
        rng = random.Random(42)
        for _ in range(4):
            order.extend(rng.sample(range(10), 10))
    with RecordingReader(path) as reader:
        # Preserve successful verification, deliberately empty all evidence LRUs.
        for cache in _caches(reader):
            cache.clear()
        _logical(reader, path, descriptors, cuts)
        first = next(reader.iter_batches(stop_delivery=1))
        first_keys = set(reader._batch_cache.entries)
        assert first.delivery_index == 1
        list(reader.iter_batches())
        if byte_limit == 1:
            assert not reader._batch_cache.entries  # Byte pressure refuses admission.
        else:
            assert len(first_keys) == 1
            assert bool(first_keys & reader._batch_cache.entries.keys()) == (
                count == 64
            )
        # Full history is warm only in the roomy profile; count=2 evicted D1.
        _logical(reader, path, descriptors, cuts)
        for cache in _caches(reader):
            assert len(cache.entries) <= count and cache.used_bytes <= byte_limit
        retained = ReplaySession(reader, checkpoint_policy="reject")
        try:
            retained.seek_delivery(9)
            for cut in order:
                session = ReplaySession(reader, checkpoint_policy="reject")
                try:
                    session.seek_delivery(cut)
                    _owner(session, cut, cuts, f"seek/{cut}")
                    _owner(retained, 9, cuts, f"isolation/{cut}")
                    assert session.checkpoint_status == (
                        "restored" if cut else "not_used"
                    )
                    # Every cut has a fresh mutable owner; each remaining delivery
                    # is checked against the ledger, not another replay's digest.
                    for delivery in range(cut + 1, 10):
                        assert len(session.step()) == 1
                        _owner(session, delivery, cuts, f"suffix/{cut}->{delivery}")
                    _owner(retained, 9, cuts, f"isolation-after/{cut}")
                finally:
                    session.close()
                for cache in _caches(reader):
                    assert (
                        len(cache.entries) <= count and cache.used_bytes <= byte_limit
                    )
        finally:
            retained.close()


def _substitute_full(path, *, future):
    descriptors = _index(path)
    _, body = wire.loads(
        _row(path, descriptors[5 if future else 1, "cold"]), tuple[int, BookCheckpoint]
    )
    _replace_row(path, descriptors[4, "cold"], wire.dumps((4, body), canonical=False))
    if future:
        # Use the genuine D5 group auxiliary too: the forged D4 group is fully
        # restorable and all physical references remain valid. Only causality
        # excludes it. Remove the now-unreferenced D4 auxiliary descriptor.
        old_aux, new_aux = descriptors[4, "cold"][2], descriptors[5, "cold"][2]
        manifest = json.loads((path / "manifest.json").read_bytes())
        manifest["files"] = [
            item for item in manifest["files"] if item["path"] != old_aux
        ]
        for item in manifest["files"]:
            if item["path"] == descriptors[4, "cold"][0]:
                item["first_ordinal"] = item["last_ordinal"] = "5"
        with sqlite3.connect(path / "index.sqlite3") as db:
            db.execute("UPDATE checkpoints SET aux_path=? WHERE delivery=4", (new_aux,))
            db.execute("DELETE FROM files WHERE path=?", (old_aux,))
        (path / old_aux).unlink()
        (path / "manifest.json").write_bytes(_json(manifest))
    _reseal(path)


@pytest.mark.parametrize("future", [False, True], ids=["valid-full", "future-full"])
def test_resealed_future_full_body_is_reader_valid_but_seek_invalid(tmp_path, future):
    path, _, _ = _shared_capture(tmp_path, extended=True, cache_count=64)
    _substitute_full(path, future=future)
    cuts = _ledger()
    # Reader checks storage integrity, not prefix membership or authorship. New
    # explicit provenance is unnecessary here: membership also covers unmarked
    # archives. Relabelled in-prefix legacy state remains outside this claim.
    with RecordingReader(path) as reader:
        group = [
            item
            for item in reader.iter_checkpoints(before_delivery=4)
            if item.delivery_index == 4
        ]
        assert len(group) == 2
        candidate = ReplaySession(reader, checkpoint_policy="reject")
        try:
            candidate.projection.restore(
                (item.checkpoint for item in group), group[0].observer_state
            )
            checkpoint = candidate.projection.reducers[StreamId("cold")].checkpoint()
            _book(checkpoint.book, cuts[5 if future else 4]["cold"], "candidate")
            candidate.seek_delivery(3)  # Earlier valid cut is not over-rejected.
            _owner(candidate, 3, cuts, "earlier")
            if future:
                with pytest.raises(
                    ValueError,
                    match="checkpoint position is not in its delivery prefix",
                ):
                    candidate.seek_delivery(4)
                assert candidate.failed
                candidate.seek_delivery(3)
            else:
                candidate.seek_delivery(4)
                _owner(candidate, 4, cuts, "valid-full")
            # Lexical D5, invalid D6, bookless D7 and recovered D8 distinguish
            # the suffix; no acceptance can pass by always returning no books.
            for delivery in range(candidate.cursor.delivery_index + 1, 10):
                candidate.step()
                _owner(candidate, delivery, cuts, f"control-suffix/{delivery}")
        finally:
            candidate.close()
        fallback = ReplaySession(reader)
        try:
            fallback.seek_delivery(4)
            _owner(fallback, 4, cuts, "fallback")
            assert fallback.checkpoint_status == (
                "incompatible:checkpoint position is not in its delivery prefix"
                if future
                else "restored"
            )
        finally:
            fallback.close()
