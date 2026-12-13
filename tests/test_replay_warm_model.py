"""Bounded disk-clock authority model; authored integers, no replay parity oracle.

One clock, two alternating bookless reset streams, repeated receive ordinals.
Only cache capacity and catalog mutability use private seams. No durability,
concurrency, multi-clock, reducer/alias provenance or performance claim.
"""

from itertools import product
import os
from random import Random
import sqlite3

import pytest

from src.workstation.recording import RecorderLimits, RecordingError, RecordingReader
from src.workstation.replay import ReplayFailedError
from tests.test_replay import CLOCK
from tests.test_replay_navigation import HUGE, record_controls, session_for


PROFILES: tuple[tuple[int, ...], ...] = (
    (0, 2, 2, 0, 4, 1),
    (HUGE, HUGE - 1, HUGE + 2, HUGE + 2, 0, HUGE + 1),
    (7,) * 6,
)
if os.environ.get("PHASE3_DEEP") == "1":
    rng = Random(3848)
    PROFILES += tuple(word + (2, 0) for word in product(range(3), repeat=3))
    PROFILES += tuple(tuple(rng.randrange(5) for _ in range(9)) for _ in range(8))


def equal(actual, expected, trace, field):
    assert actual == expected, f"{trace}/{field}: expected {expected!r}, got {actual!r}"


def witness_indexes(monos, cut):
    if not cut:
        return ()
    prefix = monos[:cut]
    # index(), not a maximum over decoded data: ties select earliest delivery.
    peak = prefix.index(max(prefix)) + 1
    return tuple(dict.fromkeys((1, peak, cut)))


def reading(value):
    return None if value is None else (value.clock_id, value.mono_ns, value.wall_ns)


def assert_prefix(session, monos, cut, trace):
    """Closed integer expressions over authored times and fixture coordinates."""
    peak = max(monos[:cut]) if cut else None
    expected = {
        "cursor": (cut, (cut + 1) // 2, 0),
        "elapsed": peak - monos[0] if cut else 0,
        "eligibility": (CLOCK, peak, None) if cut else None,
        "source": (CLOCK, monos[cut - 1], HUGE * 10 - cut) if cut else None,
        "switches": 0,
        "delay": (
            None if cut == len(monos) else max(0, monos[cut] - peak) if cut else 0
        ),
        "books": (),
        "failed": False,
    }
    cursor, clock = session.cursor, session.clock
    actual = {
        "cursor": (cursor.delivery_index, cursor.ordinal, cursor.event_index),
        "elapsed": clock.virtual_mono_ns,
        "eligibility": reading(clock.reading),
        "source": reading(clock.source_reading),
        "switches": clock.discontinuities,
        "delay": session.next_delay_ns(),
        "books": session.books(),
        "failed": session.failed,
    }
    for field, value in expected.items():
        equal(actual[field], value, trace, field)


def assert_witnesses(reader, monos, batches, cut, eligible, trace):
    actual = reader._clock_witnesses(cut)
    if not eligible or not cut:
        equal(actual, None, trace, "witness-eligibility")
        return
    indexes = witness_indexes(monos, cut)
    equal(
        None if actual is None else tuple(row.delivery_index for row in actual),
        indexes,
        trace,
        "first-earliest-maximum-last",
    )
    equal(
        actual,
        tuple(batches[index - 1] for index in indexes),
        trace,
        "witness-evidence",
    )


def check_cuts(reader, monos, batches, *, trusted, cache, phase):
    """Re-establish residency before each seek; then check every suffix prefix."""
    capacity = reader._batch_cache.capacity
    try:
        for mode in ("raw", "normalized"):
            with session_for(reader, mode=mode) as session:
                assert session.observers == ()
                for cut in range(len(monos) + 1):
                    session.seek_delivery(0)  # Release any pending disk iterator.
                    reader._batch_cache.clear()
                    reader._batch_cache.capacity = 2 if cache == "evicted" else capacity
                    if cache != "cold":
                        equal(
                            tuple(reader.iter_batches()),
                            batches,
                            phase,
                            "authored-deliveries",
                        )
                    trace = f"{monos!r}/{phase}/{mode}/D{cut}"
                    # Eviction retains only the last two; no positive prefix is whole.
                    eligible = trusted and cache == "warm"
                    assert_witnesses(reader, monos, batches, cut, eligible, trace)
                    # seek_delivery first decodes its target. Even a cold or
                    # evicted D1 becomes a whole verified prefix at that point.
                    selected = []
                    original = reader._clock_witnesses

                    def observe(stop_delivery):
                        result = original(stop_delivery)
                        selected.append(
                            None
                            if result is None
                            else tuple(row.delivery_index for row in result)
                        )
                        return result

                    reader._clock_witnesses = observe
                    try:
                        session.seek_delivery(cut)
                    finally:
                        del reader._clock_witnesses
                    if cut:
                        expected = (
                            witness_indexes(monos, cut)
                            if trusted and (cache == "warm" or cut == 1)
                            else None
                        )
                        assert selected, f"{trace}/no checkpoint clock selection"
                        equal(selected[-1], expected, trace, "selected-clock-history")
                    equal(
                        session.checkpoint_status,
                        "restored" if cut else "not_used",
                        trace,
                        "checkpoint",
                    )
                    assert_prefix(session, monos, cut, trace)
                    for delivery in range(cut + 1, len(monos) + 1):
                        equal(
                            session.step(),
                            (batches[delivery - 1],),
                            trace,
                            f"suffix-D{delivery}",
                        )
                        assert_prefix(session, monos, delivery, f"{trace}->D{delivery}")
                    equal(session.step(), (), trace, "end")
    finally:
        reader._batch_cache.capacity = capacity


@pytest.mark.parametrize("monos", PROFILES)
def test_disk_warm_authority_lifecycle_at_every_cut(tmp_path, monos):
    path, batches = record_controls(tmp_path, monos)
    with RecordingReader(path, verify=False) as reader:
        for cache in ("cold", "warm"):
            check_cuts(
                reader,
                monos,
                batches,
                trusted=False,
                cache=cache,
                phase=f"unverified-{cache}",
            )
        reader.verify()
        for cache in ("cold", "warm", "evicted"):
            check_cuts(
                reader,
                monos,
                batches,
                trusted=True,
                cache=cache,
                phase=f"verified-{cache}",
            )

        # Reverification must revoke authority before checking bytes, even if
        # repaired bytes subsequently repopulate every decoded cache entry.
        item = next(item for item in reader.manifest.files if item.kind == "normalized")
        target = path / item.path
        original = target.read_bytes()
        try:
            target.write_bytes(original[:-1])
            with pytest.raises(RecordingError, match="hash/size mismatch"):
                reader.verify()
        finally:
            target.write_bytes(original)
        check_cuts(
            reader,
            monos,
            batches,
            trusted=False,
            cache="warm",
            phase="revoked-rewarmed",
        )
        reader.verify()
        for cache in ("cold", "warm"):
            check_cuts(
                reader,
                monos,
                batches,
                trusted=True,
                cache=cache,
                phase=f"reverified-{cache}",
            )


def test_nonwitness_catalog_path_substitution_falls_back_and_fences(tmp_path):
    monos = (0, 1, 9, 9, 2, 0)
    path, batches = record_controls(
        tmp_path,
        monos,
        limits=RecorderLimits(min_free_bytes=0, parquet_buffer_count=1),
    )
    index = path / "index.sqlite3"
    original = index.read_bytes()
    with RecordingReader(path) as reader, session_for(reader) as session:
        assert_witnesses(reader, monos, batches, 6, True, "before-substitution")
        session.seek_delivery(6)
        assert_prefix(session, monos, 6, "before-substitution")
        session.seek_delivery(0)
        # A regular SQLite connection intentionally replaces immutable=1 so
        # post-verification disk index edits are visible, not SQLite-cache luck.
        reader._connection.close()
        reader._connection = sqlite3.connect(index)
        first_path = reader._db.execute(
            "SELECT path FROM batches WHERE delivery=1"
        ).fetchone()[0]
        second_path = reader._db.execute(
            "SELECT path FROM batches WHERE delivery=2"
        ).fetchone()[0]
        assert first_path != second_path
        assert 2 not in witness_indexes(monos, 6)
        try:
            reader._db.execute(
                "UPDATE batches SET path=? WHERE delivery=2", (first_path,)
            )
            reader._db.commit()
            # Endpoints and earliest peak remain cached and correct, but D2's
            # changed dependency forbids the compressed history certificate.
            assert_witnesses(reader, monos, batches, 6, False, "substituted-D2")
            with pytest.raises(RecordingError, match="batch index mismatch"):
                session.seek_delivery(6)
            assert session.failed
            for operation in (session.step, session.books, session.next_delay_ns):
                with pytest.raises(ReplayFailedError):
                    operation()
        finally:
            reader._connection.close()
            index.write_bytes(original)
            reader._connection = sqlite3.connect(index)
        reader.verify()
        check_cuts(
            reader, monos, batches, trusted=True, cache="warm", phase="index-reverified"
        )
        session.seek_delivery(2)
        assert_prefix(session, monos, 2, "failed-owner-rebuilt")
        for delivery in range(3, 7):
            equal(
                session.step(), (batches[delivery - 1],), "failed-owner", f"D{delivery}"
            )
            assert_prefix(session, monos, delivery, "failed-owner-suffix")


def test_endpoint_only_witness_mutant_has_passing_control_and_minimal_failure(
    tmp_path, monkeypatch
):
    # D1,D2 passes without an interior peak. D1,D2,D3 is the shortest prefix
    # exposing the omitted peak: expected elapsed/eligibility 9, not 1.
    monos = (0, 9, 1, 9, 12, 0)
    path, batches = record_controls(tmp_path, monos)
    with RecordingReader(path) as reader, session_for(reader) as session:
        check_cuts(reader, monos, batches, trusted=True, cache="warm", phase="positive")
        original = RecordingReader._clock_witnesses

        def endpoints(owner, stop_delivery):
            witnesses = original(owner, stop_delivery)
            return witnesses if witnesses is None else (witnesses[0], witnesses[-1])

        with monkeypatch.context() as mutation:
            mutation.setattr(RecordingReader, "_clock_witnesses", endpoints)
            session.seek_delivery(2)
            assert_prefix(session, monos, 2, "mutant-control-D2")
            session.seek_delivery(3)
            with pytest.raises(
                AssertionError, match="minimal-D3/elapsed: expected 9, got 1"
            ):
                assert_prefix(session, monos, 3, "minimal-D3")
        session.seek_delivery(3)
        assert_prefix(session, monos, 3, "repaired-D3")
        for delivery in range(4, 7):
            equal(session.step(), (batches[delivery - 1],), "repaired", f"D{delivery}")
            assert_prefix(session, monos, delivery, "repaired-suffix")
