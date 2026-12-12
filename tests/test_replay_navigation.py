"""Synthetic disk navigation: delivery identity, clock arithmetic and trust fences."""

import asyncio
from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
import json
import sqlite3

from hypothesis import given, settings, strategies as st
import pytest

from src.workstation.events import (
    Control,
    SegmentId,
    SessionId,
    Trade,
    synthetic_envelope,
)
from src.workstation.projection import RecordingProjection
from src.workstation.quality import ClockReading
from src.workstation.recording import (
    RecordedBatch,
    Recorder,
    RecorderLimits,
    RecordingError,
    RecordingReader,
)
from src.workstation.replay import (
    DeliveryDigestObserver,
    ReplayCursor,
    ReplayFailedError,
    ReplaySession,
)
from src.workstation.wire import dumps
from tests.test_recording import fixture_message, fixture_stream, recorder_at
from tests.test_recording_sharing import _reseal
from tests.test_replay import CLOCK, SESSION, book_message, fingerprint, raw, record


HUGE = 10**70
TRAJECTORIES = (
    (0, 4, 4, 0, HUGE, HUGE, 2, HUGE + 7, 0),
    (HUGE, HUGE, 0, HUGE - 1, HUGE + 7, HUGE + 7, 1, 0, HUGE + 3),
    (7, 7, 4, 0, 12, 12, 3, 12, 0),
    (0,) * 9,
)


def control(spec, ordinal, mono, wall):
    return synthetic_envelope(
        spec.instrument,
        Control("reset"),
        ordinal=ordinal,
        epoch=1,
        mono_ns=mono,
        receive_wall_ns=wall,
        session_id=SessionId(SESSION),
        stream_id=spec.stream_id,
        key=spec.key,
        clock_id=CLOCK,
        segment_id=SegmentId("ws-1"),
        source_mode="ws_snapshot",
    )


def record_controls(root, monos, *, limits=None):
    specs = (fixture_stream("navigation-a"), fixture_stream("navigation-b"))
    batches = tuple(
        RecordedBatch(
            index,
            (
                control(
                    specs[(index - 1) % 2],
                    (index + 1) // 2,
                    mono,
                    HUGE * 10 - index,
                ),
            ),
        )
        for index, mono in enumerate(monos, 1)
    )

    async def create():
        recorder = Recorder(
            root,
            session_id=SESSION,
            clock_id=CLOCK,
            streams=specs,
            provenance="synthetic navigation controls; no market history",
            limits=limits or RecorderLimits(min_free_bytes=0),
        )
        try:
            for batch in batches:
                recorder.append_events(batch.events)
        finally:
            manifest = await recorder.finalize()
        assert manifest.complete, manifest.incomplete_reasons
        return recorder.path

    return asyncio.run(create()), batches


@pytest.fixture(scope="module", params=TRAJECTORIES)
def navigation_capture(tmp_path_factory, request):
    return record_controls(tmp_path_factory.mktemp("navigation"), request.param)


@contextmanager
def session_for(reader, **options):
    session = ReplaySession(reader, checkpoint_policy="reject", **options)
    try:
        yield session
    finally:
        session.close()


def assert_clock(session, batches, cut):
    """Numeric single-clock oracle, independent of ReplayClock transitions."""
    clock = session.clock
    assert clock.discontinuities == 0
    if not cut:
        assert session.cursor == ReplayCursor()
        assert clock.virtual_mono_ns == 0
        assert clock.reading is None
        assert clock.source_reading is None
        expected_delay = 0
    else:
        prefix = [batch.events[0] for batch in batches[:cut]]
        first, last = prefix[0], prefix[-1]
        peak = max(event.receive_mono_ns for event in prefix)
        assert clock.virtual_mono_ns == peak - first.receive_mono_ns
        assert clock.reading == ClockReading(CLOCK, peak)
        assert clock.source_reading == ClockReading(
            CLOCK, last.receive_mono_ns, last.receive_wall_ns
        )
        tail = batches[cut - 1].events[-1]
        assert session.cursor == ReplayCursor(
            cut, tail.ingest_ordinal, tail.event_index
        )
        expected_delay = (
            max(0, batches[cut].events[0].receive_mono_ns - peak)
            if cut < len(batches)
            else None
        )
    assert session.next_delay_ns() == expected_delay


@pytest.mark.parametrize("mode", ["raw", "normalized"])
def test_exact_delivery_does_not_alias_repeated_ordinal_event(navigation_capture, mode):
    path, batches = navigation_capture
    first, second = (batch.events[0] for batch in batches[:2])
    assert (first.ingest_ordinal, first.event_index) == (
        second.ingest_ordinal,
        second.event_index,
    )
    assert first.stream_id != second.stream_id
    with RecordingReader(path) as reader, session_for(reader, mode=mode) as session:
        assert reader.resolve_delivery(1, 0) == 1
        assert session.seek_delivery(2) == ReplayCursor(2, 1, 0)
        assert_clock(session, batches, 2)
        assert session.step() == (batches[2],)
        assert session.seek(1, 0) == ReplayCursor(1, 1, 0)
        assert session.step() == (batches[1],)
        assert_clock(session, batches, 2)


@pytest.mark.parametrize("mode", ["raw", "normalized"])
def test_strict_seek_every_cut_and_continuation_match_numeric_clock(
    navigation_capture, mode
):
    path, batches = navigation_capture
    with RecordingReader(path) as reader, session_for(reader, mode=mode) as session:
        linear = [fingerprint(session)]
        for cut, batch in enumerate(batches, 1):
            assert session.step() == (batch,)
            assert_clock(session, batches, cut)
            linear.append(fingerprint(session))
        cuts = (len(batches), 0, *range(len(batches), 0, -1), *range(len(batches) + 1))
        for cut in cuts:
            session.seek_delivery(cut)
            assert session.checkpoint_status == ("restored" if cut else "not_used")
            assert_clock(session, batches, cut)
            assert fingerprint(session) == linear[cut]
            suffix = session.step(len(batches) + 1)
            assert suffix == batches[cut:]
            assert fingerprint(session) == linear[-1]
            assert session.status == "finished"


@pytest.mark.parametrize("delivery", [0, 1])
@pytest.mark.parametrize("verified", [False, True], ids=["cold", "verified"])
@pytest.mark.parametrize("policy", ["fallback", "reject"])
def test_future_stream_checkpoint_cannot_seed_an_earlier_prefix(
    tmp_path, delivery, verified, policy
):
    future, past = fixture_stream("future-a"), fixture_stream("past-b")
    specs = (future, past)
    messages = tuple(
        fixture_message(spec, ordinal)
        for spec, ordinal in ((past, 1), (past, 2), (past, 3), (future, 4))
    )
    batches = tuple(
        RecordedBatch(index, (event,)) for index, (_, event) in enumerate(messages, 1)
    )
    future_projection = RecordingProjection(specs)
    future_projection.apply_events(batches[-1].events)
    (checkpoint,) = future_projection.checkpoints()
    auxiliary = future_projection.checkpoint_state()
    # These are genuine, mutually compatible native and auxiliary bytes. Only
    # their claimed position in this recording is unsuitable for replay.
    restored = RecordingProjection(specs)
    restored.restore((checkpoint,), auxiliary)
    assert restored.checkpoint_state() == auxiliary

    recorder = recorder_at(
        tmp_path,
        streams=specs,
        limits=RecorderLimits(min_free_bytes=0, checkpoint_interval_batches=1000),
    )
    try:
        if delivery == 0:
            recorder.append_checkpoint(
                checkpoint, delivery_index=0, observer_state=auxiliary
            )
        for index, (frame, event) in enumerate(messages, 1):
            recorder.append_raw(frame)
            recorder.append_events((event,))
            if delivery == index == 1:
                recorder.append_checkpoint(
                    checkpoint, delivery_index=1, observer_state=auxiliary
                )
    finally:
        manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons

    with (
        RecordingReader(recorder.path, verify=False) as reader,
        session_for(reader, mode="normalized") as linear,
    ):
        assert linear.step() == batches[:1]
        expected_first = fingerprint(linear)
        assert set(linear.projection.reducers) == {past.stream_id}
        assert linear.step(3) == batches[1:]
        expected_final = fingerprint(linear)

    with RecordingReader(recorder.path, verify=verified) as reader:
        # Position zero remains readable; impossible positive positions remain
        # a replay compatibility decision, not a storage corruption verdict.
        (saved,) = tuple(reader.iter_checkpoints(before_delivery=delivery))
        assert saved.delivery_index == delivery
        assert saved.checkpoint == checkpoint
        assert saved.observer_state == auxiliary
        assert (reader._clock_witnesses(1) is not None) is verified
        session = ReplaySession(reader, mode="normalized", checkpoint_policy=policy)
        try:
            if delivery == 1 and policy == "reject":
                with pytest.raises(ValueError, match="incompatible:"):
                    session.seek(1)
                assert session.failed
                for operation in (
                    session.step,
                    session.books,
                    session.next_delay_ns,
                    lambda: session.state_hash,
                ):
                    with pytest.raises(ReplayFailedError):
                        operation()
                assert session.seek(0) == ReplayCursor()
                assert session.books() == ()
                assert not session.failed
                assert session.step() == batches[:1]
            else:
                assert session.seek(1) == ReplayCursor(1, 1, 0)
                if delivery == 1:
                    assert session.checkpoint_status.startswith("incompatible:")
            assert fingerprint(session) == expected_first
            assert set(session.projection.reducers) == {past.stream_id}
            assert [book.asof.ingest_ordinal for book in session.books()] == [1]
            assert session.step(3) == batches[1:]
            assert fingerprint(session) == expected_final
            assert set(session.projection.reducers) == {
                past.stream_id,
                future.stream_id,
            }
        finally:
            session.close()


@pytest.mark.parametrize(
    "checkpoint_kind",
    ["older", "future_pristine", "future_dedup", "oversized_event_index", "valid"],
)
@pytest.mark.parametrize("verified", [False, True], ids=["cold", "verified"])
@pytest.mark.parametrize("policy", ["fallback", "reject"])
def test_explicit_checkpoint_requires_exact_delivery_projection(
    tmp_path, checkpoint_kind, verified, policy
):
    first, future = fixture_stream("explicit-a"), fixture_stream("explicit-b")
    specs = (first, future)
    messages = [fixture_message(first, ordinal) for ordinal in (1, 2, 3)]
    projection = RecordingProjection(specs)
    prefixes = []
    for _, event in messages:
        projection.apply_events((event,))
        prefixes.append((projection.checkpoints()[0], projection.checkpoint_state()))
    checkpoint, auxiliary = prefixes[0 if checkpoint_kind == "older" else 1]
    extra = ()
    if checkpoint_kind == "future_pristine":
        event = synthetic_envelope(
            future.instrument,
            Control("source_change"),
            ordinal=1,
            mono_ns=4,
            stream_id=future.stream_id,
            key=future.key,
            source_mode="ws_snapshot",
        )
        extra = projection.apply_events((event,))
        # A's native checkpoint is genuinely D2, but B's pristine row belongs
        # only to D4 and has no checkpoint cursor for membership to inspect.
        document = json.loads(auxiliary)
        future_document = json.loads(projection.checkpoint_state())
        document["value"][3].extend(
            row for row in future_document["value"][3] if row[0] == future.stream_id
        )
        auxiliary = json.dumps(document, separators=(",", ":")).encode()
    elif checkpoint_kind == "future_dedup":
        frame, event = fixture_message(first, 4)
        event = replace(
            event,
            payload=Trade("future-trade", "future-trade", Decimal("99"), Decimal("1")),
        )
        extra = projection.apply_events((event,))
        messages.append((frame, extra[0]))
        extra = ()
        document = json.loads(auxiliary)
        document["value"][4] = json.loads(projection.checkpoint_state())["value"][4]
        assert document["value"][4]
        auxiliary = json.dumps(document, separators=(",", ":")).encode()
    elif checkpoint_kind == "oversized_event_index":
        checkpoint = replace(checkpoint, event_index=10**27)

    if checkpoint_kind != "oversized_event_index":
        # Native restoration alone accepts these internally consistent groups.
        restored = RecordingProjection(specs)
        restored.restore((checkpoint,), auxiliary)
        assert restored.checkpoint_state() == auxiliary
        assert any(
            (event.ingest_ordinal, event.event_index)
            == (checkpoint.ordinal, checkpoint.event_index)
            for _, event in messages[:2]
        )

    recorder = recorder_at(
        tmp_path,
        streams=specs,
        limits=RecorderLimits(min_free_bytes=0, checkpoint_interval_batches=1000),
    )
    try:
        for delivery, (frame, event) in enumerate(messages, 1):
            recorder.append_raw(frame)
            recorder.append_events((event,))
            if delivery == 2:
                recorder.append_checkpoint(
                    checkpoint, delivery_index=2, observer_state=auxiliary
                )
        if extra:
            recorder.append_events(extra)
    finally:
        manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons

    with (
        RecordingReader(recorder.path) as reader,
        session_for(reader, mode="normalized") as linear,
    ):
        linear.step(2)
        expected_prefix = fingerprint(linear), linear.projection.checkpoint_state()
        linear.step(10)
        expected_final = fingerprint(linear), linear.projection.checkpoint_state()

    with RecordingReader(recorder.path, verify=verified) as reader:
        saved = [
            row
            for row in reader.iter_checkpoints(before_delivery=2)
            if row.delivery_index == 2
        ]
        assert len(saved) == 1
        assert saved[0].checkpoint == checkpoint
        session = ReplaySession(reader, mode="normalized", checkpoint_policy=policy)
        try:
            if checkpoint_kind != "valid" and policy == "reject":
                # In particular, an oversized SQLite parameter is a policy
                # rejection, never an uncaught OverflowError.
                with pytest.raises(ValueError, match="incompatible:"):
                    session.seek_delivery(2)
                assert session.failed
                for operation in (
                    session.step,
                    session.books,
                    session.next_delay_ns,
                    lambda: session.state_hash,
                ):
                    with pytest.raises(ReplayFailedError):
                        operation()
                assert session.seek_delivery(0) == ReplayCursor()
                assert not session.failed
                assert session.books() == ()
                session.step(2)
            else:
                assert session.seek_delivery(2) == ReplayCursor(2, 2, 0)
                if checkpoint_kind == "valid":
                    assert session.checkpoint_status == "restored"
                else:
                    assert session.checkpoint_status.startswith("incompatible:")
            assert (
                fingerprint(session),
                session.projection.checkpoint_state(),
            ) == expected_prefix
            session.step(10)
            assert (
                fingerprint(session),
                session.projection.checkpoint_state(),
            ) == expected_final
        finally:
            session.close()


def test_resealed_swapped_batch_columns_cannot_supply_clock_witnesses(tmp_path):
    spec = fixture_stream("swapped-columns")
    batches = tuple(
        RecordedBatch(
            ordinal,
            tuple(
                replace(
                    control(spec, ordinal, mono, 100 + ordinal),
                    event_index=event_index,
                )
                for event_index in range(count)
            ),
        )
        for ordinal, (count, mono) in enumerate(((1, 0), (1, 9), (3, 2)), 1)
    )
    recorder = Recorder(
        tmp_path,
        session_id=SESSION,
        clock_id=CLOCK,
        streams=(spec,),
        provenance="synthetic local controls for catalog clock validation",
        limits=RecorderLimits(min_free_bytes=0),
    )
    try:
        for batch in batches:
            recorder.append_events(batch.events)
    finally:
        manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    with sqlite3.connect(recorder.path / "index.sqlite3") as db:
        db.executescript("""
            ALTER TABLE batches RENAME COLUMN delivery TO temporary_delivery;
            ALTER TABLE batches RENAME COLUMN event_count TO delivery;
            ALTER TABLE batches RENAME COLUMN temporary_delivery TO event_count;
        """)
    _reseal(recorder.path)
    with pytest.raises(RecordingError):
        with RecordingReader(recorder.path):
            pass


def test_clock_witnesses_preserve_first_peak_last_with_ties(navigation_capture):
    path, batches = navigation_capture
    with RecordingReader(path) as reader:
        for cut in range(1, len(batches) + 1):
            witnesses = reader._clock_witnesses(cut)
            assert witnesses is not None
            indexes = [batch.delivery_index for batch in witnesses]
            assert indexes == sorted(set(indexes))
            assert indexes[0] == 1
            assert indexes[-1] == cut
            peak = max(batch.events[0].receive_mono_ns for batch in batches[:cut])
            assert max(batch.events[0].receive_mono_ns for batch in witnesses) == peak
            assert len(witnesses) <= 3
            if len(witnesses) == 3:
                assert witnesses[1].events[0].receive_mono_ns == peak
            assert all(
                batch == batches[batch.delivery_index - 1] for batch in witnesses
            )


def test_deterministic_seek_step_trajectories_share_one_disk_capture(
    navigation_capture,
):
    path, batches = navigation_capture
    # Hypothesis varies navigation, not filesystem construction. Every example
    # owns fresh sessions over the same immutable real verified recording.
    with RecordingReader(path) as reader:

        @settings(max_examples=20, deadline=None, derandomize=True, database=None)
        @given(
            operations=st.lists(
                st.tuples(st.integers(0, len(batches)), st.integers(1, 4)),
                min_size=1,
                max_size=8,
            )
        )
        def trajectory(operations):
            with (
                session_for(reader, mode="raw") as raw_session,
                session_for(reader, mode="normalized") as normalized_session,
            ):
                for cut, count in operations:
                    for session in (raw_session, normalized_session):
                        session.seek_delivery(cut)
                        assert_clock(session, batches, cut)
                        assert session.step(count) == batches[cut : cut + count]
                        assert_clock(session, batches, min(cut + count, len(batches)))
                    assert fingerprint(raw_session) == fingerprint(normalized_session)

        trajectory()


@pytest.mark.parametrize("cache", ["unverified", "tiny"])
@pytest.mark.parametrize("mode", ["raw", "normalized"])
def test_unverified_or_evicted_clock_prefix_uses_equivalent_fallback(
    tmp_path, cache, mode
):
    limits = RecorderLimits(min_free_bytes=0)
    if cache == "tiny":
        limits = replace(limits, reader_cache_count=1, reader_cache_bytes=1)
    path, batches = record_controls(tmp_path, TRAJECTORIES[1], limits=limits)
    with RecordingReader(path, verify=cache != "unverified") as reader:
        # A manually warmed but unverified prefix is still ineligible.
        assert tuple(reader.iter_batches()) == batches
        assert reader._clock_witnesses(len(batches)) is None
        with session_for(reader, mode=mode) as session:
            linear = [fingerprint(session)]
            for batch in batches:
                assert session.step() == (batch,)
                linear.append(fingerprint(session))
            assert reader._clock_witnesses(len(batches)) is None
            for cut in (len(batches), 0, 4, 2, len(batches)):
                session.seek_delivery(cut)
                assert_clock(session, batches, cut)
                assert fingerprint(session) == linear[cut]
                assert session.step(len(batches) + 1) == batches[cut:]
                assert_clock(session, batches, len(batches))
                assert fingerprint(session) == linear[-1]


def test_failed_reverify_revokes_even_a_subsequently_rewarmed_prefix(tmp_path):
    path, batches = record_controls(tmp_path, TRAJECTORIES[2])
    with RecordingReader(path) as reader:
        assert reader._clock_witnesses(len(batches)) is not None
        item = next(item for item in reader.manifest.files if item.kind == "normalized")
        target = path / item.path
        original = target.read_bytes()
        try:
            target.write_bytes(original[:-1])
            with pytest.raises(RecordingError):
                reader.verify()
        finally:
            target.write_bytes(original)
        assert tuple(reader.iter_batches()) == batches
        assert reader._clock_witnesses(len(batches)) is None
        for mode in ("raw", "normalized"):
            with session_for(reader, mode=mode) as session:
                session.seek_delivery(len(batches))
                assert_clock(session, batches, len(batches))
                session.seek_delivery(2)
                assert session.step(len(batches)) == batches[2:]
                assert_clock(session, batches, len(batches))
        reader.verify()
        assert reader._clock_witnesses(len(batches)) is not None


@pytest.mark.parametrize("dependency", [1, 2, 3])
@pytest.mark.parametrize("mode", ["raw", "normalized"])
def test_cached_clock_prefix_checks_earlier_symlink_dependencies(
    tmp_path, dependency, mode
):
    # Delivery 2 is neither first, maximum nor last. Its file must still be safe.
    path, batches = record_controls(
        tmp_path / "captures",
        (0, 1, 9, 9, 2, 0),
        limits=RecorderLimits(min_free_bytes=0, parquet_buffer_count=1),
    )
    with RecordingReader(path) as reader, session_for(reader, mode=mode) as session:
        session.seek_delivery(len(batches))
        assert_clock(session, batches, len(batches))
        item = next(
            item
            for item in reader.manifest.files
            if item.kind == "normalized"
            and item.first_delivery <= dependency <= item.last_delivery
        )
        assert item.last_delivery < len(batches)
        target = path / item.path
        original = target.read_bytes()
        outside = tmp_path / "same-bytes-outside"
        outside.write_bytes(original)
        target.unlink()
        target.symlink_to(outside)
        try:
            with pytest.raises(RecordingError, match="symlink"):
                session.seek_delivery(len(batches))
            assert session.failed
            with pytest.raises(ReplayFailedError):
                session.step()
            with pytest.raises(ReplayFailedError):
                session.books()
        finally:
            target.unlink()
            target.write_bytes(original)
        reader.verify()
        session.seek_delivery(2)
        assert not session.failed
        assert_clock(session, batches, 2)
        assert session.step(len(batches)) == batches[2:]
        assert_clock(session, batches, len(batches))


class BookHistory(DeliveryDigestObserver):
    def __init__(self, observer_id):
        self.observer_id = observer_id
        super().__init__()

    def reset(self):
        super().reset()
        self.history = []

    def on_batch(self, batch, books, clock):
        super().on_batch(batch, books, clock)
        self.history.append((batch, books, clock.reading, clock.source_reading))


def test_observer_seek_recomputes_ordered_immutable_books_in_both_modes(tmp_path):
    book, peer = fixture_stream("book"), fixture_stream("peer")

    def frame(ordinal, size, mono):
        message = book_message(size)
        message["data"]["coin"] = book.instrument.native_symbol
        return raw(book, ordinal, message, mono=mono)

    capture = record(
        tmp_path,
        (book, peer),
        (
            frame(1, "1.00000", 9),
            (control(peer, 1, 0, HUGE),),
            frame(2, "3.00000", 11),
            frame(3, "4.00000", 11),
        ),
    )
    expected_sizes = ("1.00000", "1.00000", "3.00000", "4.00000")
    results = []
    for mode in ("raw", "normalized"):
        observers = (BookHistory("first"), BookHistory("second"))
        trajectory = []
        with (
            RecordingReader(capture.path) as reader,
            session_for(reader, mode=mode, observers=observers) as session,
        ):
            for cut in (4, 2, 3, 0, 1, 4):
                session.seek_delivery(cut)
                assert session.checkpoint_status == (
                    "observer_history_recomputed" if cut else "not_used"
                )
                assert_clock(session, capture.batches, cut)
                digest = "0" * 64
                for batch in capture.batches[:cut]:
                    digest = sha256(
                        bytes.fromhex(digest)
                        + dumps((batch.delivery_index, batch.events), canonical=False)
                    ).hexdigest()
                for observer in observers:
                    assert observer.batch_count == cut
                    assert observer.event_count == cut
                    assert observer.digest == digest
                    assert (
                        tuple(row[0] for row in observer.history)
                        == capture.batches[:cut]
                    )
                    assert (
                        tuple(
                            str(row[1][0].bids[0].quantity) for row in observer.history
                        )
                        == expected_sizes[:cut]
                    )
                    for index, (_, _, reading, source) in enumerate(observer.history):
                        event = capture.batches[index].events[0]
                        peak = max(
                            batch.events[0].receive_mono_ns
                            for batch in capture.batches[: index + 1]
                        )
                        assert reading == ClockReading(CLOCK, peak)
                        assert source == ClockReading(
                            CLOCK, event.receive_mono_ns, event.receive_wall_ns
                        )
                for left, right in zip(
                    observers[0].history, observers[1].history, strict=True
                ):
                    assert isinstance(left[1], tuple)
                    assert left[1] is right[1]
                trajectory.append((fingerprint(session), tuple(observers[0].history)))
                if cut < len(capture.batches):
                    assert session.step() == (capture.batches[cut],)
                    assert_clock(session, capture.batches, cut + 1)
                    for observer in observers:
                        assert (
                            tuple(
                                str(row[1][0].bids[0].quantity)
                                for row in observer.history
                            )
                            == expected_sizes[: cut + 1]
                        )
        results.append(trajectory)
    assert results[0] == results[1]
