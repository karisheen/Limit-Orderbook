"""Explicit peer ownership preserves retained native history, never old peers."""

from dataclasses import replace
from decimal import Decimal as D

import pytest

from src.workstation.candles import session_candles
from src.workstation.context import ContextEngine, MAX_REFERENCE_STREAMS
from src.workstation.events import Control, Gap
from src.workstation.market_presentation import (
    AdmittedTradeHistory,
    MAX_STREAMS,
    TradeHistoryState,
)
from src.workstation.positioning import MAX_STREAMS as MAX_POSITIONING_STREAMS
from src.workstation.positioning import PositioningHistory, PositioningState
from src.workstation.precision import DERIVED_DECIMAL_POLICY
from src.workstation.quality import ClockReading
from src.workstation.wire import dumps, loads

from test_workstation_context import Feed, spec
from test_workstation_positioning import PositioningFeed, SECOND, START
from test_workstation_trade_retention import RetainedFeed, assert_accounting, trade_ids


def replace_trade_scope(feed, streams):
    feed.engine.replace_streams(streams)
    feed.history.replace_streams(streams)
    feed.streams = feed.session.streams = streams


def replace_positioning_scope(feed, streams):
    feed.engine.replace_streams(streams)
    feed.trades.replace_streams(streams)
    feed.history.replace_streams(streams)
    feed.streams = streams


def test_trade_peer_departure_and_readd_preserve_primary_era_and_cutoffs():
    feed = RetainedFeed()
    feed.deliver(feed.event("primary-gap", payload=Gap("primary_gap")))
    feed.deliver(feed.event("primary"), feed.event("peer-old", stream="1-trades"))
    feed.deliver(feed.event("peer-gap", stream="1-trades", payload=Gap("peer_gap")))
    feed.deliver(feed.event("peer-later", stream="1-trades"))
    history = feed.history
    primary = history.admitted[(2, 0)]
    origin = history.origins
    source = history.stream_sources["0-trades"]
    cutoff = history.stream_floors["0-trades"]
    now, highwater, floor = history.now_ns, history.highwater, history.floor_cursor
    streams = feed.streams

    replace_trade_scope(feed, streams[:2])
    assert tuple(history.trades) == (primary,)
    assert history.admitted[(2, 0)] is primary
    assert history.stream_sources["0-trades"] == source
    assert history.stream_floors["0-trades"] == cutoff
    assert "1-trades" not in history.stream_sources
    assert "1-trades" not in history.stream_floors
    assert history.origins is origin
    assert (history.now_ns, history.highwater, history.floor_cursor) == (
        now,
        highwater,
        floor,
    )
    assert_accounting(history)

    replace_trade_scope(feed, streams)
    assert tuple(history.trades) == (primary,)
    assert "1-trades" not in history.stream_sources
    assert "1-trades" not in history.stream_floors
    # Raw delivery history still contains the departed peer's prints.
    assert trade_ids(feed.page()) == ["primary"]
    feed.deliver(feed.event("peer-new", stream="1-trades"))
    assert [item.event.payload.trade_id for item in history.trades] == [
        "primary",
        "peer-new",
    ]
    assert history.admitted[(2, 0)] is primary
    assert_accounting(history)


@pytest.mark.parametrize("change", ["stream_id", "metadata", "adapter_config"])
def test_trade_replacement_cannot_relabel_an_old_admitted_print(change):
    feed = RetainedFeed()
    feed.deliver(feed.event("primary"), feed.event("peer-old", stream="1-trades"))
    primary = feed.history.admitted[(1, 0)]
    old = feed.streams[-1]
    if change == "stream_id":
        new = replace(old, stream_id="peer-replacement")
    elif change == "metadata":
        new = replace(old, instrument=replace(old.instrument, metadata_version="2"))
    else:
        new = replace(old, config_hash="replacement-config")
    replace_trade_scope(feed, (*feed.streams[:-1], new))
    assert tuple(feed.history.trades) == (primary,)
    assert "1-trades" not in feed.history.stream_sources
    feed.deliver(feed.event("peer-new", stream=new.stream_id))
    latest = feed.history.trades[-1]
    assert latest.event.stream_id == new.stream_id
    assert latest.event.instrument_metadata_version == new.instrument.metadata_version
    assert latest.event.payload.trade_id == "peer-new"
    assert feed.history.admitted[(1, 0)] is primary
    assert_accounting(feed.history)


def test_trade_peer_gap_does_not_retire_primary_prints():
    feed = RetainedFeed()
    feed.deliver(feed.event("primary"), feed.event("peer", stream="1-trades"))
    primary = feed.history.admitted[(1, 0)]
    feed.deliver(feed.event("gap", stream="1-trades", payload=Gap("peer_gap")))
    assert tuple(feed.history.trades) == (primary,)
    assert "0-trades" not in feed.history.stream_floors
    assert feed.history.stream_floors["1-trades"] == (2, 0)
    assert trade_ids(feed.page()) == ["primary"]


def test_positioning_departure_readd_keeps_exact_primary_bars_and_missing_peer():
    feed = PositioningFeed()
    feed.context(0, "100", "0.001")
    feed.context(SECOND, "500", item=feed.other)
    original = feed.streams
    primary_key = original[2].stream_id
    peer_key = original[-1].stream_id
    primary_bars = feed.history.bars[primary_key]
    expected = feed.series()["series"][0]["bars"]
    now, delivery = feed.trades.now_ns, feed.history.delivery

    replace_positioning_scope(feed, original[:-1])
    assert feed.history.bars[primary_key] is primary_bars
    assert peer_key not in feed.history.bars
    assert peer_key not in feed.history.units
    assert feed.history.delivery == delivery
    assert feed.trades.now_ns == now
    assert feed.series()["series"][0]["bars"] == expected

    replace_positioning_scope(feed, original)
    peer = feed.series(selected=feed.other)["series"][0]
    assert peer["bars"] == []
    assert peer["open_interest_unit"] is None
    assert peer["coverage_start_ns"] is peer["coverage_end_ns"] is None
    feed.context(61 * SECOND, "700", item=feed.other)
    peer = feed.series(selected=feed.other)["series"][0]
    assert peer["coverage_start_ns"] == str(START + 61 * SECOND)
    assert peer["coverage_end_ns"] == str(START + 61 * SECOND)
    assert peer["bars"][0]["open_interest"]["close"] == "700"
    assert feed.history.bars[primary_key] is primary_bars
    assert feed.series()["series"][0]["bars"][0]["open_interest"]["close"] == "100"


@pytest.mark.parametrize("change", ["stream_id", "metadata"])
def test_positioning_replacement_does_not_reuse_units_or_bars(change):
    feed = PositioningFeed()
    feed.context(0, "100")
    old = feed.streams[2]
    new = (
        replace(old, stream_id="new-context")
        if change == "stream_id"
        else replace(old, instrument=replace(old.instrument, metadata_version="new"))
    )
    replace_positioning_scope(feed, (*feed.streams[:2], new, *feed.streams[3:]))
    row = feed.series()["series"][0]
    assert row["stream_id"] == new.stream_id
    assert row["bars"] == []
    assert row["open_interest_unit"] is None
    assert row["coverage_start_ns"] is None
    feed.context(SECOND, "250", item=new.instrument, unit="contracts")
    row = feed.series()["series"][0]
    assert row["open_interest_unit"] == "contracts"
    assert row["bars"][0]["open_interest"]["close"] == "250"
    assert row["coverage_start_ns"] == str(START + SECOND)


def test_positioning_ignores_departed_peer_gap_and_clock():
    feed = PositioningFeed()
    feed.context(0, "100")
    feed.context(SECOND, "500", item=feed.other)
    feed.deliver(2 * SECOND, Gap("peer_gap"), item=feed.other)
    primary_key = feed.streams[2].stream_id
    bars = feed.history.bars[primary_key]
    expected = tuple(bars.values())
    original = feed.streams
    replace_positioning_scope(feed, original[:-1])
    # Deliveries already queued for a departed lease cannot change the axis or
    # invalidate the retained primary via explicit gap targets.
    feed.streams = original
    feed.deliver(
        3 * SECOND,
        Gap("departed_gap", affected_streams=(primary_key,)),
        item=feed.other,
        clock_id="departed-clock",
    )
    assert feed.history.bars[primary_key] is bars
    assert tuple(bars.values()) == expected
    assert feed.trades.now_ns == START + 2 * SECOND
    assert "source_clock_changed" not in feed.history.reasons


def test_context_readd_is_unobserved_and_retained_source_keeps_its_cutoff():
    feed = Feed()
    feed.mid()
    event = feed.context(stamp=2 * SECOND)
    original = feed.streams
    state = feed.engine._channels["context"]
    delivery = feed.engine.delivery_index
    feed.engine.replace_streams((original[0], original[2]))
    assert feed.engine._channels["context"] is state
    assert feed.engine.delivery_index == delivery
    assert feed.snapshot().watchlist == ()
    feed.engine.replace_streams(original)
    result = feed.snapshot()
    context = result.contexts[0]
    assert context.value.open_interest == D("123.45")
    assert context.asof == event.ref()
    assert context.stream_id == event.stream_id
    assert result.watchlist[0].value is None
    assert result.watchlist[0].asof is None
    assert not result.watchlist[0].eligibility.eligible
    assert feed.engine._channels["context"] is state
    future = feed.snapshot(now=ClockReading(event.clock_id, SECOND))
    assert "clock_regression" in future.contexts[0].eligibility.reasons
    stale = feed.snapshot(now=ClockReading(event.clock_id, 20 * SECOND))
    assert "stale_context_channel" in stale.contexts[0].eligibility.reasons
    feed.mid(stamp=3 * SECOND)
    assert feed.snapshot().watchlist[0].asof.receive_mono_ns == 3 * SECOND


@pytest.mark.parametrize("change", ["stream_id", "metadata", "adapter_config"])
def test_context_replacement_starts_missing_without_touching_reference(change):
    feed = Feed()
    reference = feed.mid()
    feed.context()
    old = feed.streams[-1]
    if change == "stream_id":
        new = replace(old, stream_id="replacement-context")
    elif change == "metadata":
        new = replace(old, instrument=replace(old.instrument, metadata_version="new"))
    else:
        new = replace(old, config_hash="new-config")
    reference_state = feed.engine._channels["reference"]
    feed.streams = (*feed.streams[:-1], new)
    feed.engine.replace_streams(feed.streams)
    result = feed.snapshot()
    assert result.contexts[0].value is None
    assert result.contexts[0].asof is None
    assert not result.contexts[0].eligibility.eligible
    assert result.contexts[0].stream_id == new.stream_id
    assert feed.engine._channels["reference"] is reference_state
    assert result.watchlist[0].asof == reference.ref()
    feed.context(
        price="110", stamp=2 * SECOND, open_interest=None, open_interest_unit=None
    )
    result = feed.snapshot()
    assert result.contexts[0].value.mark == D("110")
    assert result.contexts[0].value.open_interest is None
    assert (
        result.contexts[0].instrument.metadata_version
        == new.instrument.metadata_version
    )


def test_context_peer_gap_and_removal_do_not_refresh_or_reset_primary():
    feed = Feed()
    feed.mid()
    event = feed.context()
    feed.send("reference", Gap("peer_gap"), 2 * SECOND)
    result = feed.snapshot()
    assert not result.watchlist[0].eligibility.eligible
    assert result.contexts[0].eligibility.eligible
    assert result.contexts[0].asof == event.ref()
    feed.engine.replace_streams((feed.streams[0], feed.streams[2]))
    feed.send("reference", Control("heartbeat"), 3 * SECOND)
    assert feed.snapshot().contexts[0].asof == event.ref()
    assert feed.snapshot().contexts[0].eligibility.eligible


def test_unchanged_stream_sets_preserve_checkpoint_bytes_and_restore_identity():
    trade = RetainedFeed()
    trade.deliver(trade.event("primary"), trade.event("peer", stream="1-trades"))
    positioning = PositioningFeed()
    positioning.context(0, "100.500", "0.0001")
    context = Feed()
    context.mid()
    context.context()
    for observer, streams, restored in (
        (
            trade.history,
            trade.streams,
            AdmittedTradeHistory(trade.streams, trade.engine),
        ),
        (
            positioning.history,
            positioning.streams,
            PositioningHistory(positioning.streams, positioning.trades),
        ),
        (context.engine, context.streams, ContextEngine(context.streams)),
    ):
        checkpoint = observer.checkpoint()
        observer.replace_streams(streams)
        assert observer.checkpoint() == checkpoint
        restored.restore(checkpoint)
        assert restored.checkpoint() == checkpoint


def test_invalid_scope_replacement_is_atomic_and_bounded():
    trade = RetainedFeed()
    trade.deliver(trade.event("retained"))
    context = Feed()
    context.context()
    positioning = PositioningFeed()
    positioning.context(0, "100")
    oversized_trades = tuple(
        replace(trade.streams[0], stream_id=f"book-{index}")
        for index in range(MAX_STREAMS + 1)
    )
    oversized_context = tuple(
        spec(context.perp, "reference", f"reference-{index}")
        for index in range(MAX_REFERENCE_STREAMS + 1)
    )
    oversized_positioning = tuple(
        replace(positioning.streams[2], stream_id=f"context-{index}")
        for index in range(MAX_POSITIONING_STREAMS + 1)
    )
    for observer, streams, oversized in (
        (trade.history, trade.streams, oversized_trades),
        (context.engine, context.streams, oversized_context),
        (positioning.history, positioning.streams, oversized_positioning),
    ):
        checkpoint = observer.checkpoint()
        with pytest.raises(ValueError, match="bound exceeded"):
            observer.replace_streams(oversized)
        assert observer.checkpoint() == checkpoint
        with pytest.raises(ValueError, match="duplicate"):
            observer.replace_streams((*streams, streams[0]))
        assert observer.checkpoint() == checkpoint


@pytest.mark.parametrize("same_venue", [False, True])
@pytest.mark.parametrize(
    "quote,visible", [("USD", True), ("USDT", True), ("EUR", False)]
)
def test_market_presentation_uses_exact_owned_peers_not_venue_ranking(
    same_venue, quote, visible
):
    feed = RetainedFeed()
    primary, peer = feed.products
    peer = replace(
        peer,
        venue=primary.venue if same_venue else peer.venue,
        quote=replace(peer.quote, asset_id=quote),
    )
    streams = (
        *feed.streams[:2],
        *(
            replace(stream, instrument=peer, key=replace(stream.key, venue=peer.venue))
            for stream in feed.streams[2:]
        ),
    )
    replace_trade_scope(feed, streams)
    feed.deliver(feed.event("primary"), feed.event("explicit-peer", stream="1-trades"))
    page = feed.page()
    assert trade_ids(page) == (["primary", "explicit-peer"] if visible else ["primary"])
    assert [row["instrument_id"] for row in page["trades"]] == (
        [str(primary.instrument_id), str(peer.instrument_id)]
        if visible
        else [str(primary.instrument_id)]
    )


def test_context_only_peer_never_enters_market_page_or_revives_departed_market():
    feed = RetainedFeed()
    primary, peer = feed.products
    context = replace(
        feed.streams[-1],
        stream_id="peer-context",
        key=replace(feed.streams[-1].key, channel="open_interest"),
    )
    feed.session.streams = (*feed.streams, context)
    assert [row["instrument_id"] for row in feed.page()["instruments"]] == [
        str(primary.instrument_id),
        str(peer.instrument_id),
    ]
    replace_trade_scope(feed, feed.streams[:2])
    feed.session.streams = (*feed.streams, context)
    page = feed.page()
    assert [row["instrument_id"] for row in page["instruments"]] == [
        str(primary.instrument_id)
    ]
    assert page["loss_frontiers"] == []


def test_market_page_keeps_two_explicit_same_venue_products_by_exact_id():
    feed = RetainedFeed()
    primary, peer = feed.products
    second = replace(
        peer,
        instrument_id="peer:BTCUSDT",
        native_symbol="BTCUSDT",
        quote=replace(peer.quote, asset_id="USDT", ticker="USDT"),
    )
    extra = tuple(
        replace(
            spec,
            stream_id=f"second-{spec.key.channel}",
            instrument=second,
            key=replace(spec.key, instrument_id=second.instrument_id),
        )
        for spec in feed.streams[2:]
    )
    feed.session.streams = (*feed.streams, *extra)
    page = feed.page()
    assert [row["instrument_id"] for row in page["instruments"]] == [
        str(primary.instrument_id),
        str(peer.instrument_id),
        str(second.instrument_id),
    ]
    assert [row["instrument_id"] for row in page["owned_trade_streams"]] == [
        str(primary.instrument_id),
        str(peer.instrument_id),
        str(second.instrument_id),
    ]


def test_owner_fenced_peer_loss_retains_accepted_prefix_and_primary_evidence():
    trades = RetainedFeed()
    trades.deliver(
        trades.event("primary"), trades.event("accepted-peer", stream="1-trades")
    )
    rows = tuple(trades.history.trades)
    frontier = trades.history.now_ns, trades.history.highwater
    trades.history.invalidate_streams((trades.streams[-1].key,), "analytical_overflow")
    assert tuple(trades.history.trades) == rows
    assert (trades.history.now_ns, trades.history.highwater) == frontier
    assert "analytical_overflow" not in trades.history.reasons
    assert "analytical_overflow" in trades.history.reasons_for(
        {str(trades.products[1].instrument_id)}
    )
    assert trade_ids(trades.page()) == ["primary", "accepted-peer"]
    loss = trades.page()["loss_frontiers"]
    assert loss == [
        {
            "instrument_id": str(trades.products[1].instrument_id),
            "stream_id": "1-trades",
            "reason": "analytical_overflow",
            "through": {"delivery": "1", "event": 1},
        }
    ]
    trades.deliver(trades.event("still-primary"))
    assert trades.page()["loss_frontiers"] == loss

    positioning = PositioningFeed()
    positioning.context(0, "100")
    positioning.context(SECOND, "500", item=positioning.other)
    bars = dict(positioning.history.bars)
    delivery = positioning.history.delivery
    positioning.history.invalidate_streams(
        (positioning.streams[-1].key,), "analytical_overflow"
    )
    assert positioning.history.delivery == delivery
    assert all(positioning.history.bars[key] is value for key, value in bars.items())
    assert (
        positioning.series(selected=positioning.other)["series"][0]["bars"][0][
            "open_interest"
        ]["close"]
        == "500"
    )
    assert "analytical_overflow" not in positioning.series()["reasons"]
    assert (
        "analytical_overflow"
        in positioning.series(selected=positioning.other)["reasons"]
    )

    context = Feed()
    reference = context.mid()
    accepted = context.context()
    delivery = context.engine.delivery_index
    context.engine.invalidate_streams((context.streams[-1].key,), "analytical_overflow")
    # Registration retains the explicit failed descriptor instead of silently
    # making it an unsubscribed channel; last accepted evidence is not current.
    context.engine.replace_streams(context.streams)
    snapshot = context.snapshot()
    assert context.engine.delivery_index == delivery
    assert snapshot.watchlist[0].eligibility.eligible
    assert snapshot.watchlist[0].asof == reference.ref()
    assert snapshot.contexts[0].value.open_interest == D("123.45")
    assert snapshot.contexts[0].asof == accepted.ref()
    assert not snapshot.contexts[0].eligibility.eligible
    assert "analytical_overflow" in snapshot.contexts[0].eligibility.reasons
    restored = ContextEngine(context.streams)
    restored.restore(context.engine.checkpoint())
    assert (
        restored.snapshot(
            context.perp.instrument_id, books=(), now=context.clock.reading
        )
        == snapshot
    )


def test_owner_fence_does_not_mark_unaffected_observer_channels():
    trades = RetainedFeed()
    trades.deliver(trades.event("primary"))
    before = trades.history.checkpoint()
    trades.history.invalidate_streams((trades.streams[0].key,), "book_loss")
    assert trades.history.checkpoint() == before
    positioning = PositioningFeed()
    positioning.context(0, "100")
    before = positioning.history.checkpoint()
    positioning.history.invalidate_streams((positioning.streams[0].key,), "book_loss")
    assert positioning.history.checkpoint() == before


def test_failed_peer_loss_is_scoped_to_requested_candles_and_survives_checkpoint():
    feed = RetainedFeed()
    feed.deliver(feed.event("primary"), feed.event("peer", stream="1-trades"))
    primary, peer = feed.products
    clean = session_candles(feed.history, primary, "1m", 10)
    feed.history.invalidate_streams((feed.streams[-1].key,), "analytical_overflow")
    assert session_candles(feed.history, primary, "1m", 10) == clean
    aggregate = session_candles(feed.history, primary, "1m", 10, cohort=(primary, peer))
    assert "analytical_overflow" in aggregate["reasons"]
    assert "session_discontinuities" in aggregate["reasons"]
    assert "analytical_overflow" in feed.page()["display_time_reasons"]
    assert feed.page()["loss_frontiers"] == [
        {
            "instrument_id": str(peer.instrument_id),
            "stream_id": "1-trades",
            "reason": "analytical_overflow",
            "through": {"delivery": "1", "event": 1},
        }
    ]
    view = feed.history.query_snapshot()
    assert "analytical_overflow" not in view.reasons_for({str(primary.instrument_id)})
    assert "analytical_overflow" in view.reasons_for({str(peer.instrument_id)})
    saved = feed.history.checkpoint()
    restored = AdmittedTradeHistory(feed.streams, feed.engine)
    restored.restore(saved)
    assert restored.checkpoint() == saved
    assert restored.stream_losses == feed.history.stream_losses
    assert session_candles(restored, primary, "1m", 10) == clean
    assert (
        session_candles(restored, primary, "1m", 10, cohort=(primary, peer))
        == aggregate
    )
    replace_trade_scope(feed, feed.streams[:2])
    assert "analytical_overflow" not in feed.page()["display_time_reasons"]
    assert feed.page()["loss_frontiers"] == []
    assert feed.history.query_snapshot().stream_losses == {}


def test_positioning_loss_checkpoint_keeps_only_requested_underlying_disclosure():
    feed = PositioningFeed()
    feed.context(0, "100")
    feed.context(SECOND, "500", item=feed.other)
    clean = feed.series()
    feed.history.invalidate_streams((feed.streams[-1].key,), "analytical_overflow")
    assert feed.series() == clean
    affected = feed.series(selected=feed.other)
    assert "analytical_overflow" in affected["reasons"]
    assert "context_discontinuities" in affected["reasons"]
    saved = feed.history.checkpoint()
    feed.history.reset()
    feed.history.restore(saved)
    assert feed.history.checkpoint() == saved
    assert feed.series() == clean
    assert feed.series(selected=feed.other) == affected
    replace_positioning_scope(feed, feed.streams[:-1])
    assert feed.history.stream_losses == {}


@pytest.mark.parametrize("cursor", [None, (1, 1)])
def test_trade_loss_checkpoint_accepts_legacy_pairs_and_cursor_triples(cursor):
    feed = RetainedFeed()
    feed.deliver(feed.event("primary"), feed.event("peer", stream="1-trades"))
    primary, peer = feed.products
    clean = session_candles(feed.history, primary, "1m", 10)
    state = loads(
        feed.history.checkpoint(),
        TradeHistoryState,
        decimal_policy=DERIVED_DECIMAL_POLICY,
    )
    loss = (str(peer.instrument_id), "analytical_overflow")
    if cursor is not None:
        loss = (*loss, cursor)
    saved = dumps(
        (state, (("1-trades", loss),)),
        canonical=False,
        decimal_policy=DERIVED_DECIMAL_POLICY,
    )
    feed.history.restore(saved)
    assert session_candles(feed.history, primary, "1m", 10) == clean
    assert trade_ids(feed.page()) == ["primary", "peer"]
    assert feed.page()["loss_frontiers"] == [
        {
            "instrument_id": str(peer.instrument_id),
            "stream_id": "1-trades",
            "reason": "analytical_overflow",
            "through": {
                "delivery": "0" if cursor is None else "1",
                "event": -1 if cursor is None else 1,
            },
        }
    ]
    assert (
        "analytical_overflow"
        in session_candles(feed.history, primary, "1m", 10, cohort=(primary, peer))[
            "reasons"
        ]
    )
    restored = AdmittedTradeHistory(feed.streams, feed.engine)
    restored.restore(feed.history.checkpoint())
    assert restored.stream_losses == feed.history.stream_losses
    assert tuple(restored.trades) == tuple(feed.history.trades)


@pytest.mark.parametrize("observer", ["trade", "positioning"])
@pytest.mark.parametrize(
    "invalid", ["duplicate", "unknown", "identity", "channel", "shape"]
)
def test_loss_checkpoint_rejects_invalid_scope_atomically(observer, invalid):
    if observer == "trade":
        feed = RetainedFeed()
        feed.deliver(feed.event("primary"), feed.event("peer", stream="1-trades"))
        state_type = TradeHistoryState
    else:
        feed = PositioningFeed()
        feed.context(0, "100")
        feed.context(SECOND, "500", item=feed.other)
        state_type = PositioningState
    history = feed.history
    before = history.checkpoint()
    state = loads(before, state_type, decimal_policy=DERIVED_DECIMAL_POLICY)
    stream = str(feed.streams[-1].stream_id)
    identity = str(feed.streams[-1].key.instrument_id)
    loss = (identity, "analytical_overflow")
    if invalid == "unknown":
        stream = "not-owned"
    elif invalid == "identity":
        loss = ("wrong-instrument", loss[1])
    elif invalid == "channel":
        stream = str(feed.streams[0].stream_id)
        loss = (str(feed.streams[0].key.instrument_id), loss[1])
    elif invalid == "shape":
        loss = (*loss, (1,))
    losses = ((stream, loss),) * (2 if invalid == "duplicate" else 1)
    with pytest.raises(ValueError):
        history.restore(
            dumps(
                (state, losses), canonical=False, decimal_policy=DERIVED_DECIMAL_POLICY
            )
        )
    assert history.checkpoint() == before


@pytest.mark.parametrize("cursor", [(-1, 0), (1, -2), (2, 0), ("invalid", 0), (1,)])
def test_trade_loss_checkpoint_rejects_invalid_cursor_atomically(cursor):
    feed = RetainedFeed()
    feed.deliver(feed.event("primary"), feed.event("peer", stream="1-trades"))
    before = feed.history.checkpoint()
    state = loads(before, TradeHistoryState, decimal_policy=DERIVED_DECIMAL_POLICY)
    loss = (str(feed.products[1].instrument_id), "analytical_overflow", cursor)
    with pytest.raises(ValueError):
        feed.history.restore(
            dumps(
                (state, (("1-trades", loss),)),
                canonical=False,
                decimal_policy=DERIVED_DECIMAL_POLICY,
            )
        )
    assert feed.history.checkpoint() == before
