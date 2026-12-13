"""Authored disk cuts through the real terminal owner, not a second replay oracle."""

import asyncio

import pytest

from src.workstation.events import Gap, SegmentId, SessionId, synthetic_envelope
from src.workstation.quality import evaluate
from tests.test_recording import fixture_stream
from tests.test_replay import CLOCK, SESSION, raw, record
from tests.test_replay_command_model import lexical, runtime_owner
from tests.test_replay_navigation import assert_clock


# D3 is a genuine missing ordinal range, not a snapshot with a quality flag.
ORDINALS = (1, 2, 6, 7, 8, 9, 10, 11)
MONOS = (9, 9, 12, 12, 20, 20, 28, 28)
QUOTES = (
    ("100.0", "3.000"),
    ("100.00", "3.0000"),
    ("100.00", "3.0000"),
    ("101.0", "2.000"),
    ("101.00", "2.0000"),
    ("102.0", "4.000"),
    ("102.00", "4.0000"),
    ("103.0", "1.000"),
)


@pytest.fixture(scope="module")
def authored(tmp_path_factory):
    spec = fixture_stream("observer-cut-book")
    inputs = []
    for cut, (ordinal, mono, quote) in enumerate(
        zip(ORDINALS, MONOS, QUOTES, strict=True), 1
    ):
        if cut == 3:
            inputs.append(
                (
                    synthetic_envelope(
                        spec.instrument,
                        Gap(
                            "synthetic_network_loss",
                            first_missing_ordinal=3,
                            last_missing_ordinal=5,
                            continuity_lost=True,
                            capture_lost=False,
                            affected_streams=(spec.stream_id,),
                        ),
                        ordinal=ordinal,
                        epoch=1,
                        connection_id="connection-1",
                        mono_ns=mono,
                        receive_wall_ns=1700000000000000000 + ordinal,
                        session_id=SessionId(SESSION),
                        stream_id=spec.stream_id,
                        key=spec.key,
                        clock_id=CLOCK,
                        segment_id=SegmentId("ws-1"),
                        source_mode="ws_snapshot",
                    ),
                )
            )
        else:
            price, quantity = quote
            inputs.append(
                raw(
                    spec,
                    ordinal,
                    {
                        "channel": "l2Book",
                        "data": {
                            "coin": spec.instrument.native_symbol,
                            "time": 1700000000000 + ordinal,
                            "levels": [
                                [{"px": "99.00", "sz": "4.000", "n": 1}],
                                [{"px": price, "sz": quantity, "n": 1}],
                            ],
                        },
                    },
                    mono=mono,
                )
            )
    return (
        record(tmp_path_factory.mktemp("observer-cuts"), (spec,), tuple(inputs)),
        spec,
    )


def expected_book(cut):
    if not cut:
        return ()
    ordinal = 2 if cut == 3 else ORDINALS[cut - 1]
    return ((ordinal, "99.00", "4.000", *QUOTES[cut - 1]),)


def check_cut(session, authored, cut, checkpoint_status=None):
    """Always reacquire owners: successful restoration may replace the group."""
    capture, spec = authored
    replay, paper, visuals, engine = (
        session.replay,
        session.paper,
        session.visuals,
        session.engine,
    )
    if checkpoint_status is not None:
        assert replay.checkpoint_status == checkpoint_status
    assert_clock(replay, capture.batches, cut)
    assert lexical(replay.books()) == expected_book(cut)
    assert engine.delivery_index == cut
    assert paper._delivery == cut
    assert lexical(tuple(paper._source_books.values())) == (
        () if cut == 3 else expected_book(cut)
    )
    assert lexical((visuals.book,) if visuals.book is not None else ()) == (
        expected_book(cut)
    )
    assert visuals.clock == replay.clock.reading
    assert tuple(visuals.discontinuities) == ((12,) if cut >= 3 else ())
    if not cut:
        assert visuals.clock is None
        return
    (book,) = replay.books()
    gap = cut == 3
    assert book.quality.integrity == ("invalid" if gap else "valid")
    assert book.quality.lifecycle == ("resynchronizing" if gap else "live")
    assert book.quality.capture_complete
    assert book.quality.continuous_since_ordinal == (None if gap else ORDINALS[cut - 1])
    assert book.quality.reason_codes == (("synthetic_network_loss",) if gap else ())
    eligibility = evaluate(book, spec.instrument, "display", replay.clock.reading)
    assert eligibility.eligible is not gap
    assert eligibility.reasons == (
        ("integrity_invalid", "lifecycle_resynchronizing") if gap else ()
    )
    assert eligibility.evaluated_at_mono_ns == MONOS[cut - 1]


async def inspect_cut(session, authored, cut, checkpoint_status=None):
    async with session.lock:
        await session.work(check_cut, session, authored, cut, checkpoint_status)
    assert session.health() == {
        "ready": cut not in (0, 3),
        "reasons": (
            ["no_validated_book"]
            if not cut
            else ["integrity_invalid", "lifecycle_resynchronizing"]
            if cut == 3
            else []
        ),
    }


async def seek(session, authored, cut, status):
    await session.control(str(session.generation), "seek", delivery_index=str(cut))
    await inspect_cut(session, authored, cut, status)


async def step(session, authored, cut):
    await session.control(str(session.generation), "step")
    await inspect_cut(session, authored, cut)


def test_positive_cuts_suffix_gap_recovery_and_zero(authored, tmp_path):
    async def scenario():
        async with runtime_owner(authored, tmp_path) as (_, session):
            await inspect_cut(session, authored, 0, "not_used")
            await seek(session, authored, 2, "observer_history_recomputed")
            await step(session, authored, 3)
            await seek(session, authored, 2, "observer_cut_restored")
            # The retained D2 cut must replay the actual loss, not restore depth
            # while forgetting the gap's eligibility and Paper invalidation.
            await seek(session, authored, 3, "observer_cut_restored")
            await step(session, authored, 4)
            await seek(session, authored, 3, "observer_cut_restored")
            await seek(session, authored, 6, "observer_cut_restored")
            await step(session, authored, 7)
            await seek(session, authored, 4, "observer_cut_restored")
            await step(session, authored, 5)
            await session.control(str(session.generation), "reset")
            await inspect_cut(session, authored, 0, "not_used")
            await seek(session, authored, 0, "not_used")
            await seek(session, authored, 1, "observer_history_recomputed")
            await step(session, authored, 2)

    asyncio.run(scenario())


def test_distinct_positive_cuts_evict_the_unavailable_earliest_cut(authored, tmp_path):
    async def scenario():
        async with runtime_owner(authored, tmp_path) as (_, session):
            for cut in range(1, 5):
                status = (
                    "observer_history_recomputed"
                    if cut == 1
                    else "observer_cut_restored"
                )
                await seek(session, authored, cut, status)
            # Four distinct cuts exceed the three-entry bound; no earlier cut
            # can supply D1, so an authoritative reconstruction is required.
            await seek(session, authored, 1, "observer_history_recomputed")
            await step(session, authored, 2)
            await step(session, authored, 3)
            await step(session, authored, 4)

    asyncio.run(scenario())


def test_cached_owners_are_isolated_and_rejected_versions_rebuild(authored, tmp_path):
    def discard_active_history(session):
        session.visuals.reset()
        session.paper._source_books.clear()

    def set_version(session, version):
        if version is None:
            del session.visuals.version
        else:
            session.visuals.version = version

    async def scenario():
        async with runtime_owner(authored, tmp_path) as (_, session):
            await seek(session, authored, 3, "observer_history_recomputed")
            await seek(session, authored, 4, "observer_cut_restored")
            # Mutate both the originally cached owner and a restored owner. A
            # shallow store OR shallow restore loses history on an equal-cut hit.
            for _ in range(2):
                async with session.lock:
                    await session.work(discard_active_history, session)
                await seek(session, authored, 4, "observer_cut_restored")
            await step(session, authored, 5)
            await seek(session, authored, 4, "observer_cut_restored")
            async with session.lock:
                await session.work(set_version, session, "unsupported-cut-version")
            await seek(session, authored, 4, "observer_history_recomputed")
            await step(session, authored, 5)
            await seek(session, authored, 6, "observer_history_recomputed")
            async with session.lock:
                await session.work(set_version, session, None)
            # A rejected candidate must not poison later compatible captures.
            await session.control(str(session.generation), "seek", delivery_index="6")
            await inspect_cut(session, authored, 6)
            await seek(session, authored, 6, "observer_cut_restored")
            await step(session, authored, 7)

    asyncio.run(scenario())
