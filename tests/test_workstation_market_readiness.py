"""Offline channel qualification: native books and actual accepted public prints."""

from dataclasses import replace
from decimal import Decimal

import pytest

from src.workstation.analytics import AnalyticsEngine
from src.workstation.book import Book, Level
from src.workstation.events import (
    BookUpdate,
    Control,
    Gap,
    LevelChange,
    SubscriptionKey,
    Trade,
    synthetic_envelope,
)
from src.workstation.instruments import OrderConstraints, synthetic_instrument
from src.workstation.market_readiness import market_readiness
from src.workstation.quality import Capabilities, ClockReading, Quality
from src.workstation.recording import RecordedBatch, StreamSpec
from src.workstation.replay import ReplayClock
from src.workstation.subscriptions import SubscriptionStatus

SECOND = 1_000_000_000
PRIMARY = "kraken:spot-v2:spot:BTC/USD"


class Desk:
    def __init__(self):
        self.instrument = synthetic_instrument(
            venue="kraken",
            api_family="spot-v2",
            instrument_id=PRIMARY,
            native_symbol="BTC/USD",
        )
        self.streams = tuple(
            StreamSpec(
                channel,
                self.instrument,
                SubscriptionKey.for_instrument(
                    self.instrument,
                    channel=channel,
                    depth=25 if channel == "book" else None,
                ),
                "authored-v1",
                "authored-config",
            )
            for channel in ("book", "trades")
        )
        self.engine = AnalyticsEngine(self.streams)
        self.clock = ReplayClock()
        self.book = None
        self.ordinal = 0

    def event(self, payload, time, *, channel="trades", **overrides):
        self.ordinal += 1
        spec = self.streams[0 if channel == "book" else 1]
        return synthetic_envelope(
            self.instrument,
            payload,
            ordinal=self.ordinal,
            mono_ns=time,
            stream_id=spec.stream_id,
            key=spec.key,
            **{"source_mode": "ws_delta", **overrides},
        )

    def deliver(self, event):
        self.clock.advance(event)
        batch = RecordedBatch(self.ordinal, (event,))
        self.engine.on_batch(
            batch,
            (self.book,) if self.book is not None else (),
            self.clock,
        )
        return batch

    def trade(self, time, identity="print", **overrides):
        self.deliver(
            self.event(
                Trade(identity, identity, Decimal("100"), Decimal("1"), **overrides),
                time,
            )
        )

    def quote(self, time=SECOND):
        event = self.event(
            BookUpdate(
                "snapshot",
                (
                    LevelChange("bid", Decimal("99"), Decimal("1")),
                    LevelChange("ask", Decimal("101"), Decimal("2")),
                ),
            ),
            time,
            channel="book",
        )
        self.book = Book(
            self.instrument.instrument_id,
            self.instrument.metadata_version,
            self.streams[0].key,
            event.segment_id,
            event.connection_epoch,
            self.ordinal,
            event.ref(),
            (Level(Decimal("99"), Decimal("1")),),
            (Level(Decimal("101"), Decimal("2")),),
            Quality(
                lifecycle="live",
                integrity="valid",
                transport_alive=True,
                source_mode="ws_delta",
                clock_id=event.clock_id,
                last_book_observation_mono_ns=time,
                last_healthy_observation_mono_ns=time,
                capabilities=Capabilities(deltas=True, checksum_scope="top10"),
            ),
        )
        self.deliver(event)

    def row(self, time=SECOND, **kwargs):
        return market_readiness(
            PRIMARY,
            self.streams,
            (self.book,) if self.book is not None else (),
            self.engine,
            ClockReading("synthetic-clock", time),
            **kwargs,
        )[0]

    def statuses(self, **overrides):
        return {
            spec.key: SubscriptionStatus(
                spec.key,
                spec.stream_id,
                1,
                overrides.get("lifecycle", "live"),
                overrides.get("epoch", 0),
                0,
                0,
                overrides.get("reason", "none"),
                True,
            )
            for spec in self.streams
        }


@pytest.mark.parametrize("quiet_channel", ["heartbeats", "market_trades"])
def test_coinbase_wire_pair_requires_independent_native_book_and_actual_print(
    monkeypatch, quiet_channel
):
    import asyncio
    import json
    from types import SimpleNamespace

    import src.workstation.ingestion as ingestion
    from src.workstation.adapters.coinbase import CoinbaseAdapter

    now = [SECOND]
    monkeypatch.setattr(
        ingestion,
        "time",
        SimpleNamespace(
            monotonic=lambda: now[0] / SECOND,
            monotonic_ns=lambda: now[0],
            time_ns=lambda: now[0],
        ),
    )

    async def scenario():
        instrument = synthetic_instrument(
            venue="coinbase",
            api_family="advanced-trade",
            instrument_id="coinbase:advanced-trade:spot:BTC-USD",
            native_symbol="BTC-USD",
            status="active",
        )
        streams = tuple(
            StreamSpec(
                channel,
                instrument,
                SubscriptionKey.for_instrument(instrument, channel=channel),
                "coinbase-v1",
                "authored-coinbase-wire",
            )
            for channel in ("book", "trades")
        )
        engine = AnalyticsEngine(streams)
        clock = ReplayClock()
        boundary = ingestion.ReceiveBoundary()
        books, delivered = {}, []

        def processed(events, book):
            delivered.extend(events)
            if book is not None:
                books[book.key] = book
            clock.advance(events[-1])
            engine.on_batch(
                RecordedBatch(engine.delivery_index + 1, events),
                tuple(books.values()),
                clock,
            )

        feeds = {
            spec.key.channel: ingestion.FeedSupervisor(
                CoinbaseAdapter(),
                instrument,
                spec.key,
                stream_id=spec.stream_id,
                boundary=boundary,
                callbacks=ingestion.FeedCallbacks(processed=processed),
            )
            for spec in streams
        }
        for feed in feeds.values():
            feed._start_epoch(False)

        async def receive(owner, channel, sequence, events, at):
            now[0] = at
            feed = feeds[owner]
            payload = json.dumps(
                {
                    "channel": channel,
                    "timestamp": "2025-01-01T00:00:00Z",
                    "sequence_num": sequence,
                    "events": events,
                }
            ).encode()
            await feed._process(
                boundary.frame(
                    feed.stream_id,
                    feed.connection_id,
                    feed.epoch,
                    "ws",
                    feed.adapter.websocket_url,
                    payload,
                )
            )

        def trade(identity, kind="update"):
            return [
                {
                    "type": kind,
                    "trades": [
                        {
                            "product_id": "BTC-USD",
                            "trade_id": identity,
                            "time": "2025-01-01T00:00:00Z",
                            "price": "100",
                            "size": "1",
                            "side": "SELL",
                        }
                    ],
                }
            ]

        def row(at, extra=()):
            return market_readiness(
                instrument.instrument_id,
                streams,
                (*books.values(), *extra),
                engine,
                ClockReading(boundary.clock_id, at),
            )[0]

        for owner, native in (("book", "level2"), ("trades", "market_trades")):
            await receive(
                owner,
                "subscriptions",
                0,
                [
                    {
                        "subscriptions": {
                            native: ["BTC-USD"],
                            "heartbeats": ["heartbeats"],
                        }
                    }
                ],
                SECOND,
            )
        await receive(
            "trades", "market_trades", 1, trade("history", "snapshot"), SECOND
        )
        await receive(
            "trades", "market_trades", 2, [{"type": "update", "trades": []}], SECOND
        )
        await receive("trades", "heartbeats", 3, [{}], SECOND)
        assert not feeds["trades"]._valid
        before_print = row(SECOND)["trades"]
        assert not before_print["eligible"]
        assert before_print["state"] != "current"
        assert "waiting_for_first_trade" in before_print["reasons"]
        assert before_print["last_observed_mono_ns"] is None
        assert before_print["age_ns"] is None

        snapshot = [
            {
                "type": "snapshot",
                "product_id": "BTC-USD",
                "updates": [
                    {"side": "bid", "price_level": "99", "new_quantity": "1"},
                    {"side": "offer", "price_level": "101", "new_quantity": "2"},
                ],
            }
        ]
        await receive("book", "l2_data", 1, snapshot, 2 * SECOND)
        assert row(2 * SECOND)["book"]["eligible"]
        assert not row(2 * SECOND)["trades"]["eligible"]
        await receive("trades", "market_trades", 4, trade("first"), 2 * SECOND)
        for channel in ("book", "trades"):
            assert row(7 * SECOND)[channel]["eligible"]
        quiet = (
            [{"current_time": "2025-01-01T00:00:00Z", "heartbeat_counter": "1"}]
            if quiet_channel == "heartbeats"
            else [{"type": "update", "trades": []}]
        )
        await receive("trades", quiet_channel, 5, quiet, 7 * SECOND + 1)
        stale = row(7 * SECOND + 1)
        for channel in ("book", "trades"):
            assert stale[channel]["state"] == "stale"
            assert not stale[channel]["eligible"]
            assert stale[channel]["last_observed_mono_ns"] == str(2 * SECOND)
            assert stale[channel]["age_ns"] == str(5 * SECOND + 1)
        assert "waiting_for_first_trade" not in stale["trades"]["reasons"]

        # A fresh display quote under a different key cannot replace either owner.
        native = feeds["book"].book
        quote = replace(
            native,
            key=replace(native.key, channel="ticker"),
            quality=replace(
                native.quality,
                last_book_observation_mono_ns=7 * SECOND + 1,
                last_healthy_observation_mono_ns=7 * SECOND + 1,
            ),
        )
        assert row(7 * SECOND + 1, (quote,)) == stale

        await receive("book", "heartbeats", 2, [{}], 8 * SECOND)
        await receive("trades", "market_trades", 6, trade("first"), 8 * SECOND)
        after_heartbeat = row(8 * SECOND)
        assert after_heartbeat["book"]["state"] == "stale"
        assert not after_heartbeat["book"]["eligible"]
        assert after_heartbeat["book"]["last_observed_mono_ns"] == str(2 * SECOND)
        assert not after_heartbeat["trades"]["eligible"]
        assert after_heartbeat["trades"]["last_observed_mono_ns"] == str(2 * SECOND)
        await receive("trades", "market_trades", 7, trade("later"), 14 * SECOND)
        # An ignored book heartbeat cannot borrow the fresh print's evidence.
        await receive("book", "heartbeats", 2, [{}], 14 * SECOND)
        later = row(14 * SECOND)
        assert later["trades"]["eligible"]
        assert later["trades"]["last_observed_mono_ns"] == str(14 * SECOND)
        assert later["book"]["state"] == "stale"
        assert not later["book"]["eligible"]
        assert later["book"]["last_observed_mono_ns"] == str(2 * SECOND)

        await receive(
            "book",
            "l2_data",
            3,
            [
                {
                    "type": "update",
                    "product_id": "BTC-USD",
                    "updates": [
                        {"side": "bid", "price_level": "99", "new_quantity": "3"}
                    ],
                }
            ],
            14 * SECOND,
        )
        recovered = row(14 * SECOND)
        assert recovered["book"]["eligible"]
        assert recovered["book"]["last_observed_mono_ns"] == str(14 * SECOND)
        assert recovered["trades"]["eligible"]
        assert [
            event.payload.trade_id
            for event in delivered
            if isinstance(event.payload, Trade)
            and not event.payload.is_subscription_history
        ] == ["first", "later"]

    asyncio.run(scenario())


def test_empty_warm_and_exact_five_second_deadline():
    desk = Desk()
    empty = desk.row()
    assert empty["book"]["state"] == "waiting"
    assert empty["trades"]["state"] == "waiting"
    assert empty["trades"]["last_observed_mono_ns"] is None
    desk.quote()
    assert desk.row()["book"]["eligible"]
    assert not desk.row()["trades"]["eligible"]
    desk.trade(SECOND)
    for channel in ("book", "trades"):
        warm = desk.row()[channel]
        assert warm["state"] == "current"
        assert warm["age_ns"] == "0"
        assert desk.row(6 * SECOND)[channel]["eligible"]
        expired = desk.row(6 * SECOND + 1)[channel]
        assert expired["state"] == "stale"
        assert not expired["eligible"]
        assert expired["age_ns"] == str(5 * SECOND + 1)
        assert expired["last_observed_mono_ns"] == str(SECOND)


def test_heartbeats_history_ack_and_rest_never_establish_first_print():
    desk = Desk()
    for payload in (
        Control("ack"),
        Control("heartbeat", "trade_channel_healthy"),
        Trade(
            "history", "history", Decimal(100), Decimal(1), is_subscription_history=True
        ),
    ):
        desk.deliver(desk.event(payload, SECOND))
        assert desk.row()["trades"]["state"] == "waiting"
        assert desk.row()["trades"]["last_observed_mono_ns"] is None
    desk.deliver(
        desk.event(
            Trade("rest", "rest", Decimal(100), Decimal(1)),
            SECOND,
            source_mode="rest_snapshot",
        )
    )
    assert desk.row()["trades"]["state"] == "waiting"
    assert desk.row()["trades"]["last_observed_mono_ns"] is None


def test_unknown_side_is_real_print_but_duplicates_and_health_are_not_prints():
    desk = Desk()
    desk.trade(SECOND, taker_side="unknown")
    assert desk.row()["trades"]["eligible"]
    desk.trade(2 * SECOND, taker_side="unknown")
    assert desk.row(2 * SECOND)["trades"]["last_observed_mono_ns"] == str(SECOND)
    for time in (4 * SECOND, 7 * SECOND):
        desk.deliver(desk.event(Control("heartbeat", "trade_channel_healthy"), time))
    evidence, operational = desk.engine.trade_evidence(
        PRIMARY,
        ClockReading("synthetic-clock", 7 * SECOND),
    )
    assert operational.eligible
    assert evidence.last_validated_mono_ns == 7 * SECOND
    assert evidence.last_print_mono_ns == SECOND
    quiet = desk.row(7 * SECOND)["trades"]
    assert quiet["state"] == "stale"
    assert quiet["age_ns"] == str(6 * SECOND)
    assert "waiting_for_first_trade" not in quiet["reasons"]
    assert "stale_trade_print" in quiet["reasons"]
    restored = AnalyticsEngine(desk.streams)
    restored.restore(desk.engine.checkpoint())
    assert (
        market_readiness(
            PRIMARY,
            desk.streams,
            (),
            restored,
            ClockReading("synthetic-clock", 7 * SECOND),
        )[0]["trades"]
        == quiet
    )


def test_duplicate_after_health_deadline_cannot_reestablish_channel():
    desk = Desk()
    desk.trade(SECOND)
    desk.trade(7 * SECOND)
    evidence, operational = desk.engine.trade_evidence(
        PRIMARY,
        ClockReading("synthetic-clock", 7 * SECOND),
    )
    assert not operational.eligible
    assert evidence.last_validated_mono_ns == SECOND
    assert desk.row(7 * SECOND)["trades"]["state"] == "stale"
    # Expiry clears the bounded rolling tape, not the last actual print identity.
    desk.deliver(desk.event(Control("heartbeat", "trade_channel_healthy"), 8 * SECOND))
    desk.trade(9 * SECOND)
    assert desk.row(9 * SECOND)["trades"]["last_observed_mono_ns"] == str(SECOND)
    assert not desk.row(9 * SECOND)["trades"]["eligible"]


def test_non_last_retransmission_after_timeout_is_not_a_new_print_or_history():
    desk = Desk()
    desk.trade(SECOND, "A", taker_side="buy")
    desk.trade(2 * SECOND, "B", taker_side="buy")
    desk.deliver(desk.event(Control("heartbeat", "trade_channel_healthy"), 8 * SECOND))
    assert desk.engine.snapshot(PRIMARY, desk.clock.reading).tape == ()
    checkpoint = desk.engine.checkpoint()

    for engine in (desk.engine, AnalyticsEngine(desk.streams)):
        if engine is not desk.engine:
            engine.restore(checkpoint)
            desk.engine = engine
        before = desk.engine.snapshot(
            PRIMARY,
            ClockReading("synthetic-clock", 9 * SECOND),
        )
        batch = desk.deliver(
            desk.event(
                Trade("A", "A", Decimal("100"), Decimal("1"), taker_side="buy"),
                9 * SECOND,
            )
        )
        after = desk.engine.snapshot(
            PRIMARY,
            ClockReading("synthetic-clock", 9 * SECOND),
        )
        assert after == before
        assert desk.engine.admitted_tape(batch) == ()
        evidence, _ = desk.engine.trade_evidence(
            PRIMARY,
            ClockReading("synthetic-clock", 9 * SECOND),
        )
        assert evidence.last_print_mono_ns == 2 * SECOND
        assert evidence.last_validated_mono_ns == 2 * SECOND
        assert not desk.row(9 * SECOND)["trades"]["eligible"]

    desk.trade(10 * SECOND, "C", taker_side="buy")
    assert desk.row(10 * SECOND)["trades"]["eligible"]
    assert [
        item.trade.trade_id
        for item in desk.engine.snapshot(
            PRIMARY,
            desk.clock.reading,
        ).tape
    ] == ["C"]
    # A genuinely new native epoch may reuse a venue's print identifiers.
    desk.deliver(
        desk.event(
            Trade("A", "A", Decimal("100"), Decimal("1"), taker_side="buy"),
            11 * SECOND,
            epoch=1,
        )
    )
    assert [
        item.trade.trade_id
        for item in desk.engine.snapshot(
            PRIMARY,
            desk.clock.reading,
        ).tape
    ] == ["A"]


@pytest.mark.parametrize("kind", ("reset", "source_change"))
def test_explicit_native_scope_reset_reuses_print_ids_without_reusing_health(kind):
    desk = Desk()
    desk.trade(SECOND, "A", taker_side="buy")
    desk.trade(2 * SECOND, "B", taker_side="buy")
    desk.deliver(desk.event(Control("heartbeat", "trade_channel_healthy"), 8 * SECOND))
    desk.deliver(desk.event(Control(kind), 9 * SECOND))
    assert not desk.row(9 * SECOND)["trades"]["eligible"]
    checkpoint = desk.engine.checkpoint()

    batch = desk.deliver(
        desk.event(
            Trade("A", "A", Decimal("100"), Decimal("1"), taker_side="buy"),
            10 * SECOND,
        )
    )
    assert [item.trade.trade_id for item in desk.engine.admitted_tape(batch)] == ["A"]
    assert desk.row(10 * SECOND)["trades"]["eligible"]
    assert [
        item.trade.trade_id
        for item in desk.engine.snapshot(PRIMARY, desk.clock.reading).tape
    ] == ["A"]

    restored = AnalyticsEngine(desk.streams)
    restored.restore(checkpoint)
    replay_batch = RecordedBatch(batch.delivery_index, batch.events)
    restored.on_batch(replay_batch, (), desk.clock)
    assert restored.snapshot(PRIMARY, desk.clock.reading) == desk.engine.snapshot(
        PRIMARY, desk.clock.reading
    )
    assert [item.trade.trade_id for item in restored.admitted_tape(replay_batch)] == [
        "A"
    ]
    duplicate = desk.deliver(
        desk.event(
            Trade("A", "A", Decimal("100"), Decimal("1"), taker_side="buy"),
            11 * SECOND,
        )
    )
    assert desk.engine.admitted_tape(duplicate) == ()
    assert desk.row(11 * SECOND)["trades"]["last_observed_mono_ns"] == str(10 * SECOND)


def test_gap_withholds_until_a_new_genuine_print_and_native_book_rebuild():
    desk = Desk()
    desk.quote()
    desk.trade(SECOND)
    desk.deliver(desk.event(Gap("required_frame_lost", capture_lost=True), 2 * SECOND))
    broken = desk.row(2 * SECOND)["trades"]
    assert broken["state"] == "incomplete"
    assert not broken["eligible"]
    assert broken["last_observed_mono_ns"] == str(SECOND)
    desk.deliver(desk.event(Control("heartbeat", "trade_channel_healthy"), 3 * SECOND))
    assert desk.row(3 * SECOND)["trades"]["state"] == "incomplete"
    desk.trade(4 * SECOND, "post-gap")
    assert desk.row(4 * SECOND)["trades"]["eligible"]
    desk.book = replace(
        desk.book,
        quality=replace(
            desk.book.quality,
            integrity="invalid",
            lifecycle="resynchronizing",
            capture_complete=False,
            reason_codes=("required_frame_lost",),
        ),
    )
    assert desk.row(4 * SECOND)["book"]["state"] == "rebuilding"
    desk.quote(4 * SECOND)
    desk.book = replace(
        desk.book, quality=replace(desk.book.quality, capture_complete=False)
    )
    rebuilt = desk.row(4 * SECOND)["book"]
    assert rebuilt["state"] == "current"
    assert rebuilt["eligible"]
    assert "capture_incomplete" in rebuilt["reasons"]


def test_epoch_change_does_not_reuse_old_book_or_old_print():
    desk = Desk()
    desk.quote()
    desk.trade(SECOND)
    row = desk.row(2 * SECOND, status_by_key=desk.statuses(epoch=1))
    for channel in ("book", "trades"):
        assert row[channel]["state"] == "rebuilding"
        assert "connection_epoch_mismatch" in row[channel]["reasons"]
    desk.deliver(desk.event(Control("ack"), 2 * SECOND, epoch=1))
    reset = desk.row(2 * SECOND)["trades"]
    assert reset["state"] == "waiting"
    assert reset["last_observed_mono_ns"] is None


@pytest.mark.parametrize(
    "now,reason",
    (
        (None, "clock_unavailable"),
        (ClockReading("different-era", SECOND), "clock_mismatch"),
        (ClockReading("synthetic-clock", SECOND - 1), "clock_regression"),
    ),
)
def test_unknown_wrong_era_and_regressed_clocks_fail_closed(now, reason):
    desk = Desk()
    desk.quote()
    desk.trade(SECOND)
    row = market_readiness(PRIMARY, desk.streams, (desk.book,), desk.engine, now)[0]
    for channel in ("book", "trades"):
        assert row[channel]["state"] == "unavailable"
        assert not row[channel]["eligible"]
        assert row[channel]["age_ns"] is None
        assert reason in row[channel]["reasons"]


def test_replay_held_clock_is_used_instead_of_machine_wall_time():
    desk = Desk()
    desk.quote()
    desk.trade(SECOND)
    book = replace(
        desk.book,
        quality=replace(
            desk.book.quality,
            source_mode="replay",
            recorded_source_mode="ws_delta",
        ),
    )
    row = market_readiness(
        PRIMARY, desk.streams, (book,), desk.engine, desk.clock.reading
    )[0]
    assert row["book"]["state"] == "current"
    assert row["trades"]["state"] == "current"
    assert row["book"]["age_ns"] == "0"


def test_wrong_key_unverified_metadata_and_missing_native_crc_cannot_qualify():
    desk = Desk()
    desk.quote()
    wrong = replace(desk.book, key=replace(desk.book.key, depth=10))
    row = market_readiness(
        PRIMARY, desk.streams, (wrong,), desk.engine, desk.clock.reading
    )[0]
    assert not row["book"]["eligible"]
    assert "no_book_observation" in row["book"]["reasons"]
    wrong = replace(desk.book, metadata_version="another-version")
    row = market_readiness(
        PRIMARY, desk.streams, (wrong,), desk.engine, desk.clock.reading
    )[0]
    assert "instrument_mismatch" in row["book"]["reasons"]
    desk.book = replace(
        desk.book,
        quality=replace(
            desk.book.quality,
            capabilities=Capabilities(deltas=True),
        ),
    )
    assert "native_checksum_required" in desk.row()["book"]["reasons"]
    assert not desk.row()["book"]["eligible"]


def test_rest_fallback_is_degraded_not_current_and_blocking_is_channel_scoped():
    desk = Desk()
    desk.quote()
    desk.trade(SECOND)
    desk.book = replace(
        desk.book,
        quality=replace(
            desk.book.quality,
            source_mode="rest_snapshot",
            lifecycle="degraded",
        ),
    )
    row = desk.row()
    assert row["book"]["state"] == "degraded"
    assert not row["book"]["eligible"]
    assert row["trades"]["eligible"]
    statuses = desk.statuses()
    statuses[desk.streams[1].key] = replace(
        statuses[desk.streams[1].key],
        lifecycle="blocked",
        reason="provider_refused",
    )
    row = desk.row(status_by_key=statuses)
    assert row["trades"]["state"] == "blocked"
    assert "provider_refused" in row["trades"]["reasons"]


def test_explicit_primary_is_not_substituted_and_context_is_not_market_comparison():
    desk = Desk()
    desk.quote()
    context_instrument = synthetic_instrument(base="ETH")
    context = StreamSpec(
        "context",
        context_instrument,
        SubscriptionKey.for_instrument(context_instrument, channel="asset_context"),
        "authored-v1",
        "authored-config",
    )
    rows = market_readiness(
        "requested-but-not-owned",
        (*desk.streams, context),
        (desk.book,),
        desk.engine,
        desk.clock.reading,
    )
    assert [row["instrument_id"] for row in rows] == [
        "requested-but-not-owned",
        PRIMARY,
    ]
    assert rows[0]["role"] == "primary"
    assert not rows[0]["book"]["eligible"]
    assert rows[1]["role"] == "comparison"
    assert rows[1]["book"]["eligible"]


def test_replacing_live_comparisons_preserves_primary_history_and_checkpoint_identity():
    desk = Desk()
    desk.quote()
    desk.trade(SECOND, "primary-print", taker_side="buy")
    before = desk.engine.snapshot(PRIMARY, desk.clock.reading)
    checkpoint = desk.engine.checkpoint()
    peer_instrument = synthetic_instrument(base="ETH")
    peer = StreamSpec(
        "peer-trades",
        peer_instrument,
        SubscriptionKey.for_instrument(peer_instrument, channel="trades"),
        "authored-v1",
        "authored-config",
    )
    desk.engine.replace_streams((*desk.streams, peer))
    assert desk.engine.snapshot(PRIMARY, desk.clock.reading) == before
    rows = market_readiness(
        PRIMARY,
        desk.engine.streams,
        (desk.book,),
        desk.engine,
        desk.clock.reading,
    )
    assert rows[0]["trades"]["eligible"]
    assert rows[1]["trades"]["state"] == "waiting"
    with pytest.raises(ValueError, match="incompatible analytics checkpoint"):
        desk.engine.restore(checkpoint)
    desk.engine.replace_streams(desk.streams)
    assert desk.engine.snapshot(PRIMARY, desk.clock.reading) == before
    changed = replace(desk.streams[1], adapter_revision="authored-v2")
    desk.engine.replace_streams((desk.streams[0], changed))
    assert desk.engine.stream_trade_evidence(changed) is None
    assert desk.engine.snapshot(PRIMARY, desk.clock.reading).tape == ()


def test_unverified_pinned_metadata_withholds_both_native_channels():
    desk = Desk()
    desk.quote()
    desk.trade(SECOND)
    unverified = replace(
        desk.instrument,
        metadata_status="streaming_only",
        status="unknown",
        tick_size=None,
        lot_size=None,
        constraints=OrderConstraints(
            price_rule="unconstrained", size_rule="unconstrained"
        ),
    )
    streams = tuple(replace(spec, instrument=unverified) for spec in desk.streams)
    row = market_readiness(
        PRIMARY,
        streams,
        (desk.book,),
        desk.engine,
        desk.clock.reading,
    )[0]
    for channel in ("book", "trades"):
        assert not row[channel]["eligible"]
        assert "instrument_metadata_unverified" in row[channel]["reasons"]


def test_one_sided_book_and_ambiguous_native_keys_never_become_current():
    desk = Desk()
    desk.quote()
    one_sided = replace(
        desk.book,
        asks=(),
        quality=replace(desk.book.quality, integrity="unknown"),
    )
    row = market_readiness(
        PRIMARY,
        desk.streams,
        (one_sided,),
        desk.engine,
        desk.clock.reading,
    )[0]
    assert not row["book"]["eligible"]
    assert "empty_side" in row["book"]["reasons"]
    second = replace(
        desk.streams[0],
        stream_id="book-10",
        key=replace(desk.streams[0].key, depth=10),
    )
    row = market_readiness(
        PRIMARY,
        (*desk.streams, second),
        (desk.book,),
        desk.engine,
        desk.clock.reading,
    )[0]
    assert row["book"]["state"] == "unavailable"
    assert "ambiguous_book_stream" in row["book"]["reasons"]


def test_rebootstrap_status_withholds_old_snapshot_without_losing_last_observation():
    desk = Desk()
    desk.quote()
    status = desk.statuses(lifecycle="waiting_snapshot")
    row = desk.row(status_by_key=status)
    assert row["book"]["state"] == "rebuilding"
    assert row["book"]["last_observed_mono_ns"] == str(SECOND)
    assert row["trades"]["state"] == "waiting"
    status = desk.statuses(lifecycle="unsupported", reason="channel_not_supported")
    row = desk.row(status_by_key=status)
    assert row["book"]["state"] == "unsupported"
    assert row["trades"]["state"] == "unsupported"


def test_peer_loss_freezes_accepted_tape_without_poisoning_primary():
    desk = Desk()
    desk.quote()
    desk.trade(SECOND, "primary-before")
    peer_instrument = synthetic_instrument(base="ETH")
    peer = StreamSpec(
        "peer-trades",
        peer_instrument,
        SubscriptionKey.for_instrument(peer_instrument, channel="trades"),
        "authored-v1",
        "authored-config",
    )
    desk.engine.replace_streams((*desk.streams, peer))
    desk.ordinal += 1
    event = synthetic_envelope(
        peer_instrument,
        Trade("accepted", "accepted", Decimal(10), Decimal(2)),
        ordinal=desk.ordinal,
        mono_ns=SECOND,
        stream_id=peer.stream_id,
        key=peer.key,
        source_mode="ws_delta",
    )
    desk.deliver(event)
    before = desk.engine.snapshot(peer_instrument.instrument_id, desk.clock.reading)
    desk.engine.invalidate_streams((peer.key,), "peer_queue_overflow")
    desk.trade(2 * SECOND, "primary-after")
    primary = desk.row(2 * SECOND)
    assert primary["trades"]["eligible"]
    failed = desk.engine.snapshot(peer_instrument.instrument_id, desk.clock.reading)
    assert failed.tape == before.tape
    assert "analytics_incomplete" in failed.reasons
    assert "peer_queue_overflow" in failed.reasons
    assert not desk.engine.trade_evidence(
        peer_instrument.instrument_id,
        desk.clock.reading,
    )[1].eligible
    desk.ordinal += 1
    desk.deliver(
        replace(
            event,
            ingest_ordinal=desk.ordinal,
            receive_mono_ns=3 * SECOND,
            payload=Trade("after-loss", "after-loss", Decimal(10), Decimal(3)),
        )
    )
    assert (
        desk.engine.snapshot(peer_instrument.instrument_id, desk.clock.reading).tape
        == before.tape
    )
    restored = AnalyticsEngine(desk.engine.streams)
    restored.restore(desk.engine.checkpoint())
    failed = restored.snapshot(peer_instrument.instrument_id, desk.clock.reading)
    assert failed.tape == before.tape
    assert "peer_queue_overflow" in failed.reasons
    assert not restored.trade_evidence(
        peer_instrument.instrument_id, desk.clock.reading
    )[1].eligible


def test_book_analytical_loss_survives_native_updates_and_unrelated_ownership_edits():
    desk = Desk()
    desk.quote()
    desk.trade(SECOND)
    before = desk.engine.snapshot(PRIMARY, desk.clock.reading)
    desk.engine.invalidate_streams((desk.streams[0].key,), "book_queue_overflow")
    desk.quote(2 * SECOND)
    desk.trade(2 * SECOND, "still-independent")
    snapshot = desk.engine.snapshot(PRIMARY, desk.clock.reading)
    assert snapshot.asof == before.asof
    assert "book_queue_overflow" in snapshot.reasons
    assert not {metric.name: metric for metric in snapshot.metrics}[
        "mid"
    ].eligibility.eligible
    assert desk.engine.trade_evidence(PRIMARY, desk.clock.reading)[1].eligible
    peer_instrument = synthetic_instrument(base="ETH")
    peer = StreamSpec(
        "peer-trades",
        peer_instrument,
        SubscriptionKey.for_instrument(peer_instrument, channel="trades"),
        "authored-v1",
        "authored-config",
    )
    desk.engine.replace_streams((*desk.streams, peer))
    assert (
        "book_queue_overflow"
        in desk.engine.snapshot(PRIMARY, desk.clock.reading).reasons
    )
    desk.engine.replace_streams(desk.streams)
    assert (
        "book_queue_overflow"
        in desk.engine.snapshot(PRIMARY, desk.clock.reading).reasons
    )


def test_quiet_joined_book_supplies_current_metrics_without_inventing_flow_history():
    desk = Desk()
    desk.quote()
    desk.trade(SECOND, "primary-print", taker_side="buy")
    primary_before = desk.engine.snapshot(PRIMARY, desk.clock.reading)
    delivery_before = desk.engine.delivery_index
    instrument = synthetic_instrument(base="ETH")
    peer = StreamSpec(
        "peer-book",
        instrument,
        SubscriptionKey.for_instrument(instrument, channel="book"),
        "authored-v1",
        "authored-config",
    )
    baseline = replace(
        desk.book,
        instrument_id=instrument.instrument_id,
        metadata_version=instrument.metadata_version,
        key=peer.key,
        bids=(Level(Decimal("99.99"), Decimal("3")),),
        asks=(Level(Decimal("100.01"), Decimal("4")),),
        quality=replace(
            desk.book.quality,
            coverage=replace(
                desk.book.quality.coverage,
                full_depth=True,
            ),
        ),
    )
    # Even an unrelated supplied primary snapshot must not overwrite its window.
    other_primary = replace(desk.book, bids=(Level(Decimal("98"), Decimal("8")),))
    desk.engine.replace_streams(
        (*desk.streams, peer),
        baseline_books=(other_primary, baseline),
    )
    assert desk.engine.delivery_index == delivery_before
    assert desk.engine.snapshot(PRIMARY, desk.clock.reading) == primary_before
    joined = desk.engine.snapshot(instrument.instrument_id, desk.clock.reading)
    metrics = {metric.name: metric for metric in joined.metrics}
    assert metrics["spread_native"].value == Decimal("0.02")
    assert metrics["depth_bid_5bps_base"].value == Decimal("3")
    assert metrics["depth_ask_5bps_base"].value == Decimal("4")
    assert metrics["spread_native"].asof == baseline.asof
    assert metrics["spread_native"].quality == baseline.quality
    assert metrics["event_ofi"].value is None
    assert "book_window_warming" in metrics["event_ofi"].reasons
    assert metrics["snapshot_best_quote_flow"].value is None
    assert joined.tape == joined.profile == joined.display_evidence == ()
    # A primary delivery cannot manufacture a peer observation or receipt.
    desk.trade(2 * SECOND, "next-primary", taker_side="buy")
    quiet = desk.engine.snapshot(instrument.instrument_id, desk.clock.reading)
    assert quiet.asof == baseline.asof
    assert next(m for m in quiet.metrics if m.name == "spread_native").value == Decimal(
        "0.02"
    )
    stale = desk.engine.snapshot(
        instrument.instrument_id,
        ClockReading(baseline.asof.clock_id, 7 * SECOND),
    )
    assert next(m for m in stale.metrics if m.name == "spread_native").value is None
    # Repeated ownership publication cannot refresh an existing analytical book.
    before = desk.engine.snapshot(instrument.instrument_id, desk.clock.reading)
    desk.engine.replace_streams(
        desk.engine.streams,
        baseline_books=(replace(baseline, bids=other_primary.bids),),
    )
    assert desk.engine.snapshot(instrument.instrument_id, desk.clock.reading) == before


def test_joined_book_baseline_metadata_mismatch_rejects_atomically():
    desk = Desk()
    desk.quote()
    instrument = synthetic_instrument(base="ETH")
    peer = StreamSpec(
        "peer-book",
        instrument,
        SubscriptionKey.for_instrument(instrument, channel="book"),
        "authored-v1",
        "authored-config",
    )
    baseline = replace(
        desk.book,
        instrument_id=instrument.instrument_id,
        metadata_version="wrong-era",
        key=peer.key,
    )
    checkpoint = desk.engine.checkpoint()
    with pytest.raises(ValueError, match="initial book metadata mismatch"):
        desk.engine.replace_streams((*desk.streams, peer), baseline_books=(baseline,))
    assert desk.engine.streams == desk.streams
    assert desk.engine.checkpoint() == checkpoint
