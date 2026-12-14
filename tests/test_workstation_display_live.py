"""Production display API over authored native localhost sockets; no providers."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
import json
import time

import httpx
import pytest

from src.workstation.api import create_app
from src.workstation.display_profile import DISPLAY_VENUES, DisplayProfile
from src.workstation.events import Control, RawFrame
from src.workstation.instruments import Instrument, MetadataSnapshot, OrderConstraints
from src.workstation.ownership import join_owned
from src.workstation.runtime import TerminalRuntime
from tools.display_fixture import AuthoredMarkets


PRODUCTS = {
    "kraken": tuple(
        f"kraken:spot-v2:spot:{asset}/USD" for asset in ("BTC", "ETH", "SOL")
    ),
    "coinbase": tuple(
        f"coinbase:advanced-trade:spot:{asset}-USD" for asset in ("BTC", "ETH", "SOL")
    ),
    "binance-us": tuple(
        f"binance-us:spot-v3:spot:{asset}USDT" for asset in ("BTC", "ETH", "SOL")
    ),
    "hyperliquid": tuple(
        f"hyperliquid:info:perpetual:{asset}" for asset in ("BTC", "ETH", "SOL")
    ),
}
PRIMARY = PRODUCTS["kraken"][0]
STARTERS = frozenset(
    identity for products in PRODUCTS.values() for identity in products
)
PRICE_RANGES = {"BTC": (80_000, 120_000), "ETH": (2_000, 5_000), "SOL": (80, 250)}


class _UnverifiedMarkets(AuthoredMarkets):
    """Native fixture metadata with one explicitly unverified product."""

    def populate(self, catalog):
        super().populate(catalog)
        candidate = catalog.instruments.get(PRODUCTS["kraken"][1])
        unverified = replace(
            candidate,
            metadata_version=candidate.metadata_version + "-streaming",
            metadata_status="streaming_only",
            tick_size=None,
            lot_size=None,
            constraints=OrderConstraints(
                price_rule="unconstrained", size_rule="unconstrained"
            ),
            metadata_asof_wall_ns=candidate.metadata_asof_wall_ns + 1,
        )
        catalog.instruments.apply_metadata(
            MetadataSnapshot(
                "authored-invalid-metadata", time.time_ns(), "unverified", (unverified,)
            )
        )


@asynccontextmanager
async def display(primary=PRIMARY, *, fixture=None, raw_frames=None):
    fixture = AuthoredMarkets() if fixture is None else fixture
    profile = DisplayProfile(DISPLAY_VENUES, primary, fixture=fixture)
    runtime = TerminalRuntime(display=profile)
    app = create_app(runtime)

    def observe(raw: RawFrame) -> None:
        assert len(raw_frames) < 2048, "authored raw observation capacity exceeded"
        raw_frames.append(raw)

    unsubscribe = (
        profile.registry.subscribe_raw(observe) if raw_frames is not None else None
    )
    try:
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8026"
            ) as client:
                yield fixture, profile, runtime, client
    finally:
        if unsubscribe is not None:
            unsubscribe()
    assert profile.registry.snapshot() == ()
    assert profile.transport.status()["state"] == "closed"
    assert profile.transport.status()["connections"] == 0


async def post(client, path, body):
    response = await client.post("/api/v1/" + path, json=body)
    assert response.status_code in (200, 201), response.text
    return response.json()


async def create(client, primary=PRIMARY):
    return await post(
        client,
        "sessions",
        {"mode": "live", "source_id": "live", "instrument_id": primary},
    )


def action(frame):
    return {"session_id": frame["session_id"], "generation": frame["generation"]}


async def frame_for(client, frame):
    response = await client.get("/api/v1/sessions/" + frame["session_id"])
    assert response.status_code == 200, response.text
    return response.json()


def _observation_status(frame):
    """Keep timeout diagnostics to readiness, not retained depth or analytics."""
    monitor = frame.get("monitor", {})
    book = frame.get("book") or {}
    return {
        "session_id": frame.get("session_id"),
        "generation": frame.get("generation"),
        "instrument_id": frame.get("selection", {}).get("instrument_id"),
        "market_readiness": frame.get("market_readiness"),
        "book": {
            "revision": book.get("revision"),
            "connection_epoch": book.get("connection_epoch"),
            "integrity": book.get("quality", {}).get("integrity"),
        },
        "monitor": {
            key: monitor.get(key)
            for key in ("connections", "subscriptions", "attempts", "stale_ns")
        },
        "quotes": [
            {
                "instrument_id": row["instrument_id"],
                "state": row["state"],
                "reason": row["reason"],
                "epoch": row["epoch"],
                "age_ns": (row["touch"] or {}).get("age_ns"),
                "bid_observed": (row["touch"] or {}).get("bid") is not None,
                "ask_observed": (row["touch"] or {}).get("ask") is not None,
            }
            for row in monitor.get("rows", ())
        ],
        "budget": {
            key: frame.get("budget", {}).get(key)
            for key in ("state", "connections", "attempts", "blocked")
        },
    }


async def observed(client, frame, predicate):
    """Bound real API observations, not a sleep intended to imply readiness."""
    try:
        async with asyncio.timeout(4):
            while True:
                frame = await frame_for(client, frame)
                if predicate(frame):
                    return frame
    except TimeoutError as exc:
        raise AssertionError(
            f"display observation deadline; status={_observation_status(frame)!r}"
        ) from exc


def quotes(frame):
    return {row["instrument_id"]: row for row in frame["monitor"]["rows"]}


def quote_epochs(frame):
    return {identity: row["epoch"] for identity, row in quotes(frame).items()}


def _book_ingestion(frame):
    return next(
        status
        for status in frame["telemetry"]["ingestion"]
        if status["key"]["channel"] == "book"
        and status["key"]["instrument_id"] == frame["selection"]["instrument_id"]
    )


def current_quotes(frame, identities=STARTERS):
    rows = quotes(frame)
    return all(identity in rows for identity in identities) and all(
        row["state"] == "current"
        and row["touch"] is not None
        and row["touch"].get("bid") is not None
        and row["touch"].get("ask") is not None
        for row in rows.values()
    )


def ready(frame, identity=None):
    identity = identity or frame["selection"]["instrument_id"]
    return any(
        row["instrument_id"] == identity
        and row["book"]["eligible"]
        and row["trades"]["eligible"]
        for row in frame["market_readiness"]
    )


def scopes(profile):
    return {
        (str(status.key.instrument_id), status.key.channel)
        for status in profile.registry.snapshot()
    }


def market_scope(*identities):
    return {
        (identity, channel) for identity in identities for channel in ("book", "trades")
    }


def assert_price(value, instrument):
    price = Decimal(value)
    low, high = PRICE_RANGES[instrument.base.ticker]
    assert low < price < high
    if instrument.tick_size is not None:
        assert price % instrument.tick_size == 0
    else:
        assert instrument.venue == "hyperliquid"
        assert instrument.constraints.price_rule == "hyperliquid_significant_digits"
        assert instrument.lot_size is not None
        # Independent exact Hyperliquid rule: integers are always allowed;
        # fractional prices have <=5 significant digits and market/size precision.
        parts = price.as_tuple()
        significant, exponent = len(parts.digits), int(parts.exponent)
        while parts.digits[significant - 1] == 0:
            significant -= 1
            exponent += 1
        if exponent < 0:
            maximum = 8 if instrument.market_type == "spot" else 6
            maximum += int(instrument.lot_size.as_tuple().exponent)
            assert significant <= 5 and -exponent <= maximum
    return price


def assert_native(frame, instrument):
    identity = str(instrument.instrument_id)
    assert frame["selection"]["instrument_id"] == identity
    assert frame["selection"]["metadata_status"] == "verified"
    assert frame["selection"]["metadata_version"] == instrument.metadata_version
    assert ready(frame, identity)
    book = frame["book"]
    assert book["key"]["instrument_id"] == identity
    assert book["quality"]["integrity"] == "valid"
    assert book["quality"]["source_mode"] != "rest_snapshot"
    bids = [assert_price(level["price"], instrument) for level in book["bids"]]
    asks = [assert_price(level["price"], instrument) for level in book["asks"]]
    assert len(bids) >= 2 and len(asks) >= 2
    assert bids == sorted(set(bids), reverse=True)
    assert asks == sorted(set(asks)) and bids[0] < asks[0]
    for side in (book["bids"], book["asks"]):
        sizes = [Decimal(level["quantity"]) for level in side]
        assert all(size > 0 and size % instrument.lot_size == 0 for size in sizes)
        assert len(set(sizes)) > 1
    if instrument.venue == "kraken":
        assert book["quality"]["capabilities"]["checksum_scope"] == "top10"


@dataclass(frozen=True)
class _WirePrint:
    raw: RawFrame
    trade_id: str
    history: bool
    price: Decimal
    quantity: Decimal
    side: str
    exchange_ns: int


def _wire_prints(raw_frames: list[RawFrame], instrument: Instrument):
    """Read actual authored input, independently of native normalization."""
    symbol = instrument.native_symbol
    for raw in raw_frames:
        message = json.loads(raw.payload, parse_float=Decimal)
        channel = message.get("channel")
        if instrument.venue == "kraken" and channel == "trade":
            rows = (
                (
                    row["trade_id"],
                    message["type"] == "snapshot",
                    row["price"],
                    row["qty"],
                    row["side"],
                    row["timestamp"],
                )
                for row in message["data"]
                if row["symbol"] == symbol
            )
        elif instrument.venue == "coinbase" and channel == "market_trades":
            rows = (
                (
                    row["trade_id"],
                    event["type"] == "snapshot",
                    row["price"],
                    row["size"],
                    {"SELL": "buy", "BUY": "sell"}[row["side"]],
                    row["time"],
                )
                for event in message["events"]
                for row in event["trades"]
                if row["product_id"] == symbol
            )
        elif (
            instrument.venue == "binance-us"
            and message.get("data", {}).get("e") == "trade"
            and message["data"]["s"] == symbol
        ):
            row = message["data"]
            rows = (
                (
                    row["t"],
                    False,
                    row["p"],
                    row["q"],
                    "sell" if row["m"] else "buy",
                    row["T"],
                ),
            )
        elif instrument.venue == "hyperliquid" and channel == "trades":
            rows = (
                (
                    row["tid"],
                    False,
                    row["px"],
                    row["sz"],
                    {"B": "buy", "A": "sell"}[row["side"]],
                    row["time"],
                )
                for row in message["data"]
                if row["coin"] == symbol
            )
        else:
            continue
        for trade_id, history, price, quantity, side, stamp in rows:
            if isinstance(stamp, str):
                second, fraction = stamp.removesuffix("Z").split(".")
                exchange_ns = int(
                    datetime.fromisoformat(second + "+00:00").timestamp()
                ) * 1_000_000_000 + int(fraction.ljust(9, "0"))
            else:
                exchange_ns = stamp * 1_000_000
            yield _WirePrint(
                raw,
                str(trade_id),
                history,
                Decimal(price),
                Decimal(quantity),
                side,
                exchange_ns,
            )


def _assert_tape_rows(market, instrument, raw_frames, epoch):
    identity = str(instrument.instrument_id)
    assert market["time_basis"] == "receive_utc"
    assert not market["has_more"]
    (owned,) = market["owned_trade_streams"]
    assert owned["instrument_id"] == identity
    prints = [
        row
        for row in market["trades"]
        if int(row["source_identity"]["connection_epoch"]) == epoch
    ]
    live = [row for row in prints if not row["trade"]["is_subscription_history"]]
    assert live, "readiness requires genuine non-history evidence in this epoch"
    through = max(int(row["asof"]["receive_mono_ns"]) for row in prints)
    seen, expected, authored_history = set(), {}, set()
    for item in _wire_prints(raw_frames, instrument):
        if item.raw.receive_mono_ns > through:
            continue
        current = (
            item.raw.stream_id == owned["stream_id"]
            and item.raw.connection_epoch == epoch
        )
        if current and item.history:
            authored_history.add(item.trade_id)
        # Native IDs deduplicate across reconnects and replacement subscriptions.
        if item.trade_id in seen:
            continue
        seen.add(item.trade_id)
        if current:
            expected[item.trade_id] = item
    if instrument.venue in ("kraken", "coinbase"):
        assert authored_history, "the native subscription must author its snapshot"
    else:
        assert not authored_history
    assert len(prints) == len({row["trade"]["trade_id"] for row in prints})
    assert {row["trade"]["trade_id"] for row in prints} == set(expected)
    assert {
        row["trade"]["trade_id"]
        for row in prints
        if row["trade"]["is_subscription_history"]
    } == {key for key, item in expected.items() if item.history}
    for row in prints:
        trade = row["trade"]
        item = expected[trade["trade_id"]]
        assert row["instrument_id"] == identity
        assert row["stream_id"] == owned["stream_id"]
        assert trade["is_subscription_history"] == item.history
        assert assert_price(trade["price"], instrument) == item.price
        assert Decimal(trade["quantity"]) == item.quantity > 0
        assert Decimal(row["base_quantity"]) == item.quantity
        assert trade["taker_side"] == item.side
        assert int(row["asof"]["exchange_event_wall_ns"]) == item.exchange_ns
        assert int(row["asof"]["receive_mono_ns"]) == item.raw.receive_mono_ns
        assert int(row["asof"]["receive_wall_ns"]) == item.raw.receive_wall_ns
        assert int(row["asof"]["ingest_ordinal"]) == item.raw.ingest_ordinal
        # Display UTC is projected from the first receive pair, not the latest
        # wall clock; exact freshness belongs to the native receive clock.
        assert int(row["display_time_ns"]) > 0
        if item.history:
            assert item.exchange_ns < item.raw.receive_wall_ns
    return live


async def assert_tape(client, frame, instrument, raw_frames):
    # Compare aggregation to a completed candle cut, not a later moving tape.
    candle = await post(
        client,
        "candles",
        {**action(frame), "source": "session_trades", "interval": "1m", "limit": 8},
    )
    market = await post(client, "market-data", {**action(frame), "limit": 2000})
    _assert_tape_rows(
        market, instrument, raw_frames, int(frame["book"]["connection_epoch"])
    )
    prefix = [
        row
        for row in market["trades"]
        if int(row["cursor"]["delivery"]) <= int(candle["highwater"])
    ]
    history = [row for row in prefix if row["trade"]["is_subscription_history"]]
    live = [row for row in prefix if not row["trade"]["is_subscription_history"]]
    assert live and candle["status"] == "ready"
    assert ("subscription_history_excluded" in candle["reasons"]) == bool(history)
    buckets = {}
    for row in live:
        start = int(row["display_time_ns"]) // 60_000_000_000 * 60_000_000_000
        buckets.setdefault(start, []).append(row)
    assert {int(bar["start_ns"]) for bar in candle["candles"]} == set(buckets)
    for bar in candle["candles"]:
        rows = buckets[int(bar["start_ns"])]
        prices = [Decimal(row["trade"]["price"]) for row in rows]
        assert Decimal(bar["open"]) == prices[0]
        assert Decimal(bar["close"]) == prices[-1]
        assert Decimal(bar["high"]) == max(prices)
        assert Decimal(bar["low"]) == min(prices)
        assert Decimal(bar["volume"]) == sum(
            (Decimal(row["base_quantity"]) for row in rows), Decimal(0)
        )
    return market


@pytest.mark.asyncio
@pytest.mark.parametrize("venue", tuple(PRODUCTS))
async def test_four_venue_starters_are_independent_of_exact_native_depth_tape_and_candles(
    venue,
):
    raw_frames: list[RawFrame] = []
    async with display(PRODUCTS[venue][0], raw_frames=raw_frames) as (
        _,
        profile,
        _,
        client,
    ):
        frame = await create(client, PRODUCTS[venue][0])
        frame = await observed(
            client,
            frame,
            lambda item: (
                current_quotes(item)
                and ready(item)
                and all(
                    quotes(item)[identity]["context"] is not None
                    for identity in PRODUCTS["hyperliquid"]
                )
            ),
        )
        assert set(profile.starter_ids) == STARTERS
        assert len(profile.starter_ids) <= 16
        assert frame["source"]["display_only"] and frame["source"]["synthetic"]
        assert frame["source"]["display_primary"] == PRODUCTS[venue][0]
        assert frame["monitor"]["connections"] == 4
        assert frame["monitor"]["subscriptions"] == 12
        assert frame["monitor"]["limit"] == 48
        assert (
            frame["selection"]["comparison_ids"]
            == frame["selection"]["context_ids"]
            == []
        )
        epochs, attempts = quote_epochs(frame), frame["monitor"]["attempts"]
        for identity, row in quotes(frame).items():
            (instrument,) = profile.resolve([identity])
            assert row["metadata_version"] == instrument.metadata_version
            assert assert_price(row["touch"]["bid"], instrument) < assert_price(
                row["touch"]["ask"], instrument
            )
            if instrument.venue == "hyperliquid":
                touch, context = row["touch"], row["context"]
                assert touch["channel"] == "bbo"
                assert int(touch["exchange_ns"]) > 0
                assert int(touch["exchange_ns"]) % 1_000_000 == 0
                assert int(touch["received_wall_ns"]) > 0
                assert "last" not in touch
                assert context["channel"] == "activeAssetCtx"
                assert context["exchange_ns"] is None
                assert int(context["received_wall_ns"]) > 0
                assert Decimal(context["mark"]) > 0
                assert not {"bid", "ask", "last", "mid"} & context.keys()
        for identity in PRODUCTS[venue]:
            if frame["selection"]["instrument_id"] != identity:
                generation = int(frame["generation"])
                frame = await post(
                    client,
                    "subscriptions",
                    {**action(frame), "instrument_id": identity},
                )
                assert int(frame["generation"]) == generation + 1
                frame = await observed(client, frame, ready)
            (instrument,) = profile.resolve([identity])
            assert_native(frame, instrument)
            previous_book = frame["book"]
            frame = await observed(
                client,
                frame,
                lambda item: (
                    ready(item)
                    and int(item["book"]["revision"]) > int(previous_book["revision"])
                ),
            )
            assert_native(frame, instrument)
            assert (
                frame["book"]["bids"] != previous_book["bids"]
                or frame["book"]["asks"] != previous_book["asks"]
            )
            await assert_tape(client, frame, instrument, raw_frames)
            assert scopes(profile) == market_scope(identity)
            candle = await post(
                client,
                "candles",
                {
                    **action(frame),
                    "source": "venue_ohlcv",
                    "interval": "1m",
                    "limit": 8,
                },
            )
            assert candle["status"] == "ready" and candle["source"] == "venue_ohlcv"
            assert candle["instrument_id"] == identity and candle["venue"] == venue
            assert "synthetic_authored_display_only" in candle["reasons"]
            assert candle["partial"]
            assert candle["time_basis"] == "exchange_utc"
            bars = candle["candles"]
            assert 2 <= len(bars) <= 8
            assert all(bar["closed"] for bar in bars[:-1]) and not bars[-1]["closed"]
            assert int(candle["coverage_start_ns"]) == int(bars[0]["start_ns"])
            assert (
                int(bars[-1]["start_ns"])
                <= int(candle["coverage_end_ns"])
                <= int(bars[-1]["end_ns"])
            )
            assert len({bar["close"] for bar in bars}) > 1
            for index, bar in enumerate(bars):
                values = {
                    key: assert_price(bar[key], instrument)
                    for key in ("open", "high", "low", "close")
                }
                assert values["low"] <= min(values["open"], values["close"])
                assert values["high"] >= max(values["open"], values["close"])
                assert Decimal(bar["volume"]) >= 0
                if bar["closed"]:
                    assert Decimal(bar["volume"]) > 0
                assert int(bar["end_ns"]) - int(bar["start_ns"]) == 60_000_000_000
                if index:
                    assert bars[index - 1]["end_ns"] == bar["start_ns"]
            frame = await frame_for(client, frame)
            assert quote_epochs(frame) == epochs
            assert frame["monitor"]["attempts"] == attempts
            assert scopes(profile) == market_scope(identity)
            assert frame["budget"]["http_requests"] == 0
            assert frame["budget"]["connections"] <= 10


@pytest.mark.asyncio
async def test_watch_replacement_shared_owners_and_atomic_invalid_metadata_rejection():
    async with display() as (_, profile, _, client):
        left = await create(client)
        left = await observed(
            client, left, lambda item: current_quotes(item) and ready(item)
        )
        right = await create(client)
        right = await observed(
            client, right, lambda item: current_quotes(item) and ready(item)
        )
        epochs, attempts = quote_epochs(right), right["monitor"]["attempts"]
        assert all(
            status.reference_count == 2 for status in profile.registry.snapshot()
        )
        left = await post(
            client, "display/watch", {**action(left), "instrument_ids": []}
        )
        assert quotes(left) == {}
        right = await frame_for(client, right)
        assert (
            quote_epochs(right) == epochs and right["monitor"]["attempts"] == attempts
        )
        assert scopes(profile) == market_scope(PRIMARY)
        shared = [PRODUCTS["coinbase"][1], PRODUCTS["hyperliquid"][2]]
        left = await post(
            client, "display/watch", {**action(left), "instrument_ids": shared}
        )
        assert set(quotes(left)) == set(shared)
        assert {key: row["epoch"] for key, row in quotes(left).items()} == {
            key: epochs[key] for key in shared
        }
        assert left["monitor"]["attempts"] == attempts
        for invalid in (
            [PRIMARY, PRIMARY],
            ["kraken:spot-v2:spot:ADA/USD"],
            ["coinbase:advanced-trade:spot:BTC-USDC"],
            ["kraken:spot-v2:spot:DOES-NOT-EXIST/USD"],
            [PRIMARY] * 49,
        ):
            response = await client.post(
                "/api/v1/display/watch",
                json={**action(left), "instrument_ids": invalid},
            )
            assert response.status_code == 422, response.text
            left = await frame_for(client, left)
            assert set(quotes(left)) == set(shared)
            assert left["monitor"]["attempts"] == attempts
            assert left["selection"]["instrument_id"] == PRIMARY
        response = await client.delete("/api/v1/sessions/" + left["session_id"])
        assert response.status_code == 200
        right = await frame_for(client, right)
        assert quote_epochs(right) == epochs and ready(right)
        assert all(
            status.reference_count == 1 for status in profile.registry.snapshot()
        )
        assert profile.monitor.snapshot(left["session_id"])["rows"] == []


@pytest.mark.asyncio
async def test_coinbase_busy_owner_fences_both_native_lanes_without_disturbing_shared_quotes():
    identity = PRODUCTS["coinbase"][0]
    watches = PRODUCTS["kraken"] + PRODUCTS["coinbase"]
    raw_frames: list[RawFrame] = []
    async with display(identity, raw_frames=raw_frames) as (
        _,
        profile,
        runtime,
        client,
    ):
        left = await create(client, identity)
        left = await post(
            client,
            "display/watch",
            {**action(left), "instrument_ids": list(watches)},
        )
        right = await create(client, identity)
        right = await post(
            client,
            "display/watch",
            {**action(right), "instrument_ids": list(watches)},
        )
        for owner in (left, right):
            await observed(
                client,
                owner,
                lambda item: current_quotes(item, watches) and ready(item),
            )
        instruments = profile.resolve(list(watches))
        (instrument,) = profile.resolve([identity])
        assert instrument.native_symbol == "BTC-USD"
        left = await frame_for(client, left)
        assert_native(left, instrument)
        await assert_tape(client, left, instrument, raw_frames)
        assert scopes(profile) == market_scope(identity)
        leases = {
            status.key: (
                status.stream_id,
                status.connection_epoch,
                status.reference_count,
            )
            for status in profile.registry.snapshot()
        }
        assert len(leases) == 2
        assert {lease[2] for lease in leases.values()} == {2}
        sockets = frozenset(profile.transport._sockets)
        assert len(sockets) == 4
        epochs = quote_epochs(left)
        assert set(epochs) == set(watches)
        assert left["monitor"]["connections"] == 2
        assert left["monitor"]["subscriptions"] == 6
        attempts = profile.transport.status()["attempts"]
        quote_attempts = left["monitor"]["attempts"]
        metadata = {
            str(item.instrument_id): item.metadata_version for item in instruments
        }
        generation = left["generation"]
        session = runtime.sessions[left["session_id"]]
        busy_read = None
        try:
            async with session.lock:
                # No new presentation for this owner can replace this completed
                # cut. Native and quote sockets continue delivering independently.
                completed_book = left["book"]
                completed_analytics = left["analytics"]
                quote_receipts = {
                    key: int(row["touch"]["received_wall_ns"])
                    for key, row in quotes(left).items()
                }
                busy_read = asyncio.create_task(
                    observed(
                        client,
                        left,
                        lambda item: (
                            current_quotes(item, watches)
                            and all(
                                int(quotes(item)[key]["touch"]["received_wall_ns"])
                                > quote_receipts[key]
                                for key in watches
                            )
                        ),
                    )
                )
                # Exercise the real 50 ms owner acquisition deadline, without
                # asserting wall-clock duration or waiting for a fixed ticker.
                async with asyncio.timeout(4):
                    busy = await asyncio.shield(busy_read)
                assert busy["generation"] == generation
                assert busy["selection"] == left["selection"]
                assert busy["book"] == completed_book
                assert busy["analytics"] == completed_analytics
                assert not busy["health"]["ready"]
                assert set(busy["health"]["reasons"]) == {
                    "owner_busy",
                    "last_completed_presentation",
                }
                (readiness,) = busy["market_readiness"]
                assert readiness["instrument_id"] == identity
                for channel in ("book", "trades"):
                    assert readiness[channel]["state"] == "unavailable"
                    assert not readiness[channel]["eligible"]
                    assert "owner_busy" in readiness[channel]["reasons"]
                    assert (
                        "last_completed_presentation" in readiness[channel]["reasons"]
                    )
                assert current_quotes(busy, watches)
                assert quote_epochs(busy) == epochs
                assert {
                    key: row["metadata_version"] for key, row in quotes(busy).items()
                } == metadata
                right = await observed(
                    client,
                    right,
                    lambda item: current_quotes(item, watches) and ready(item),
                )
                assert_native(right, instrument)
                assert quote_epochs(right) == epochs
                assert profile.resolve(list(watches)) == instruments
                assert {
                    status.key: (
                        status.stream_id,
                        status.connection_epoch,
                        status.reference_count,
                    )
                    for status in profile.registry.snapshot()
                } == leases
                assert frozenset(profile.transport._sockets) == sockets
                assert profile.transport.status()["attempts"] == attempts
                assert busy["monitor"]["attempts"] == quote_attempts
        finally:
            # Release the owner before joining a failed/cancelled observation.
            if busy_read is not None:
                if not busy_read.done():
                    busy_read.cancel()
                await join_owned(asyncio.gather(busy_read, return_exceptions=True))

        released_at = time.monotonic_ns()
        resumed = await observed(
            client,
            left,
            lambda item: (
                current_quotes(item, watches)
                and ready(item)
                and all(
                    int(row[channel]["last_observed_mono_ns"]) >= released_at
                    for row in item["market_readiness"]
                    for channel in ("book", "trades")
                )
            ),
        )
        assert resumed["generation"] == generation
        assert resumed["selection"] == left["selection"]
        assert resumed["health"]["ready"]
        assert "owner_busy" not in resumed["health"]["reasons"]
        assert "last_completed_presentation" not in resumed["health"]["reasons"]
        assert int(resumed["book"]["revision"]) > int(completed_book["revision"])
        assert resumed["book"]["connection_epoch"] == completed_book["connection_epoch"]
        assert_native(resumed, instrument)
        market = await assert_tape(client, resumed, instrument, raw_frames)
        assert any(
            not row["trade"]["is_subscription_history"]
            and int(row["asof"]["receive_mono_ns"]) >= released_at
            for row in market["trades"]
        )
        assert quote_epochs(resumed) == epochs
        assert frozenset(profile.transport._sockets) == sockets
        assert {
            status.key: (
                status.stream_id,
                status.connection_epoch,
                status.reference_count,
            )
            for status in profile.registry.snapshot()
        } == leases

        response = await client.delete("/api/v1/sessions/" + left["session_id"])
        assert response.status_code == 200
        assert session.closed and left["session_id"] not in runtime.sessions
        assert profile.monitor.snapshot(left["session_id"])["rows"] == []
        right = await observed(
            client,
            right,
            lambda item: current_quotes(item, watches) and ready(item),
        )
        assert right["generation"] == generation
        assert quote_epochs(right) == epochs
        assert set(quotes(right)) == set(watches)
        assert {
            status.key: (
                status.stream_id,
                status.connection_epoch,
                status.reference_count,
            )
            for status in profile.registry.snapshot()
        } == {key: (*lease[:2], 1) for key, lease in leases.items()}
        assert frozenset(profile.transport._sockets) == sockets
        assert profile.transport.status()["attempts"] == attempts
        assert right["monitor"]["attempts"] == quote_attempts
        response = await client.delete("/api/v1/sessions/" + right["session_id"])
        assert response.status_code == 200
        assert right["session_id"] not in runtime.sessions
        assert profile.registry.snapshot() == ()
        assert profile.monitor.snapshot(right["session_id"])["rows"] == []
        assert profile.monitor.snapshot(right["session_id"])["connections"] == 0
        assert profile.transport.status()["connections"] == 0
        assert profile.transport.status()["attempts"] == attempts


@pytest.mark.asyncio
async def test_native_book_clocks_distinguish_busy_projection_pong_and_receive_silence(
    monkeypatch,
):
    from tools.display_wire import _Market

    identity = PRODUCTS["hyperliquid"][0]
    original_book = _Market.book
    authored_ns = time.time_ns()
    book_owner = []

    async def controlled_book(market, lane, instrument, ns):
        if str(instrument.instrument_id) != identity:
            await original_book(market, lane, instrument, ns)
        elif not book_owner:
            book_owner.append((market, lane, instrument))
            await original_book(market, lane, instrument, authored_ns)
        # Subsequent book inputs are explicitly authored below. Quote and trade
        # lanes keep their ordinary independent fixture cadence.

    monkeypatch.setattr(_Market, "book", controlled_book)
    async with display(identity) as (_, profile, runtime, client):
        left = await create(client, identity)
        left = await observed(
            client, left, lambda item: ready(item) and current_quotes(item)
        )
        right = await create(client, identity)
        right = await observed(client, right, ready)
        left = await frame_for(client, left)
        initial = _book_ingestion(left)
        observed_ns = int(initial["last_book_observation_mono_ns"])
        owner = runtime.sessions[left["session_id"]]
        market, lane, instrument = book_owner[0]

        async with owner.lock:
            # Identical levels AND identical exchange time are still a newly
            # received native snapshot. A busy owner must retain its old cut.
            await original_book(market, lane, instrument, authored_ns)
            busy = await observed(
                client,
                left,
                lambda item: (
                    int(_book_ingestion(item)["last_book_observation_mono_ns"] or 0)
                    > observed_ns
                ),
            )
            native = _book_ingestion(busy)
            current_ns = int(native["last_book_observation_mono_ns"])
            assert native["stream_id"] == initial["stream_id"]
            assert native["connection_epoch"] == initial["connection_epoch"]
            assert native["reference_count"] == "2"
            assert int(native["analytical_queue_depth"]) > 0
            assert int(native["last_receive_mono_ns"]) >= current_ns
            assert busy["book"] == left["book"]
            assert busy["analytics"] == left["analytics"]
            assert not busy["health"]["ready"]
            assert "last_completed_presentation" in busy["health"]["reasons"]
            assert not busy["market_readiness"][0]["book"]["eligible"]
            assert (
                int(busy["book"]["quality"]["last_book_observation_mono_ns"])
                == observed_ns
            )

            right = await observed(
                client,
                right,
                lambda item: (
                    ready(item)
                    and int(item["book"]["quality"]["last_book_observation_mono_ns"])
                    == current_ns
                ),
            )
            assert right["book"]["bids"] == left["book"]["bids"]
            assert right["book"]["asks"] == left["book"]["asks"]
            assert int(right["book"]["revision"]) > int(left["book"]["revision"])
            assert (
                right["book"]["quality"]["last_book_change_mono_ns"]
                == left["book"]["quality"]["last_book_change_mono_ns"]
            )
            assert _book_ingestion(right)["analytical_queue_depth"] == "0"
            owner.ack(busy["frame_id"], 1.0)
            acknowledged = await frame_for(client, busy)
            assert acknowledged["telemetry"]["browser_receive_to_paint_ms"] == 1.0
            assert (
                acknowledged["telemetry"]["publish_to_ack_upper_bound_ms"] is not None
            )
            assert acknowledged["book"] == left["book"]
            assert not acknowledged["health"]["ready"]
            assert _book_ingestion(acknowledged)[
                "last_book_observation_mono_ns"
            ] == str(current_ns)

        resumed = await observed(
            client,
            left,
            lambda item: (
                ready(item)
                and int(item["book"]["quality"]["last_book_observation_mono_ns"])
                == current_ns
            ),
        )
        assert _book_ingestion(resumed)["analytical_queue_depth"] == "0"
        # A pong advances actual reception/processing but not accepted depth.
        await market.send({"channel": "pong"})
        pong = await observed(
            client,
            resumed,
            lambda item: (
                int(_book_ingestion(item)["last_processing"]["receive_mono_ns"])
                > current_ns
            ),
        )
        status = _book_ingestion(pong)
        assert status["last_book_observation_mono_ns"] == str(current_ns)
        assert pong["book"]["quality"]["last_book_observation_mono_ns"] == str(
            current_ns
        )
        assert pong["book"]["quality"]["last_healthy_observation_mono_ns"] == str(
            current_ns
        )
        processing = status["last_processing"]
        stages = [
            int(processing[name])
            for name in (
                "receive_mono_ns",
                "queue_exit_mono_ns",
                "decode_start_mono_ns",
                "decode_end_mono_ns",
                "validation_end_mono_ns",
                "normalized_mono_ns",
                "publish_mono_ns",
            )
        ]
        assert stages == sorted(stages)
        assert int(status["last_receive_mono_ns"]) >= stages[0]
        quote_received = int(quotes(pong)[identity]["touch"]["received_wall_ns"])
        silent = await observed(
            client,
            pong,
            lambda item: (
                int(quotes(item)[identity]["touch"]["received_wall_ns"])
                > quote_received
            ),
        )
        silent_status = _book_ingestion(silent)
        assert silent_status["last_receive_mono_ns"] == status["last_receive_mono_ns"]
        assert silent_status["last_processing"] == processing
        assert silent_status["last_book_observation_mono_ns"] == str(current_ns)
        assert int(silent["telemetry"]["published_mono_ns"]) - current_ns > (
            int(pong["telemetry"]["published_mono_ns"]) - current_ns
        )

        # Retirement must also suppress the fresh operational cut, even while
        # the owner still has a previously completed, acknowledged presentation.
        async with owner.lock:
            await profile.transport.close()
            denied = await frame_for(client, silent)
            assert denied["book"] is None
            assert denied["analytics"] is None
            assert not denied["health"]["ready"]
            assert denied["telemetry"]["ingestion"] == []


@pytest.mark.asyncio
async def test_unverified_native_metadata_never_enters_watch_primary_or_peer_scope():
    identity = PRODUCTS["kraken"][1]
    async with display(fixture=_UnverifiedMarkets()) as (_, profile, _, client):
        frame = await create(client)
        frame = await observed(
            client,
            frame,
            lambda item: (
                ready(item)
                and set(quotes(item)) == set(profile.starter_ids)
                and current_quotes(item, profile.starter_ids)
            ),
        )
        assert identity not in profile.starter_ids
        assert identity not in quotes(frame)
        generation = frame["generation"]
        attempts = profile.transport.status()["attempts"]
        for endpoint, body in (
            ("display/watch", {"instrument_ids": [identity]}),
            ("subscriptions", {"instrument_id": identity}),
            (
                "comparisons",
                {"instrument_id": identity, "enabled": True, "scope": "market"},
            ),
        ):
            response = await client.post(
                "/api/v1/" + endpoint, json={**action(frame), **body}
            )
            assert response.status_code == 422, response.text
            current = await frame_for(client, frame)
            assert current["generation"] == generation
            assert current["selection"] == frame["selection"]
            assert identity not in quotes(current)
            assert scopes(profile) == market_scope(PRIMARY)
            assert profile.transport.status()["attempts"] == attempts


@pytest.mark.asyncio
async def test_watch_capacity_and_four_session_owners_reject_before_new_io():
    async with display() as (_, profile, _, client):
        owner = await create(client)
        instruments = profile.registry.catalog.instruments.list()
        ids = [
            str(item.instrument_id)
            for item in instruments
            if item.streamable and item.metadata_status == "verified"
        ]
        assert len(ids) > 48
        selected = ids[:48]
        owner = await post(
            client, "display/watch", {**action(owner), "instrument_ids": selected}
        )
        owner = await observed(
            client,
            owner,
            lambda item: len(quotes(item)) == 48 and current_quotes(item, selected),
        )
        assert set(quotes(owner)) == set(selected)
        assert owner["monitor"]["subscriptions"] == 48
        assert scopes(profile) == market_scope(PRIMARY)
        budget = profile.transport.status()
        response = await client.post(
            "/api/v1/display/watch",
            json={**action(owner), "instrument_ids": ids[:49]},
        )
        assert response.status_code == 422
        assert profile.transport.status()["attempts"] == budget["attempts"]
        assert set(quotes(await frame_for(client, owner))) == set(selected)
        # Return to the shared starter union before adding owners, so a capacity
        # refusal cannot be confused with aggregate watch-set exhaustion.
        owner = await post(
            client,
            "display/watch",
            {**action(owner), "instrument_ids": list(profile.starter_ids)},
        )
        owners = [owner]
        for _ in range(3):
            owners.append(await create(client))
        owners[-1] = await observed(
            client, owners[-1], lambda item: current_quotes(item) and ready(item)
        )
        assert all(
            status.reference_count == 4 for status in profile.registry.snapshot()
        )
        attempts = profile.transport.status()["attempts"]
        leases = {
            status.key: (
                status.stream_id,
                status.connection_epoch,
                status.reference_count,
            )
            for status in profile.registry.snapshot()
        }
        response = await client.post(
            "/api/v1/sessions",
            json={"mode": "live", "source_id": "live", "instrument_id": PRIMARY},
        )
        assert response.status_code == 503, response.text
        assert response.json() == {"detail": "display source unavailable"}
        assert profile.transport.status()["attempts"] == attempts
        assert {
            status.key: (
                status.stream_id,
                status.connection_epoch,
                status.reference_count,
            )
            for status in profile.registry.snapshot()
        } == leases
        assert all(
            status.reference_count == 4 for status in profile.registry.snapshot()
        )
        assert scopes(profile) == market_scope(PRIMARY)
        assert profile.transport.status()["connections"] <= 10
        await client.delete("/api/v1/sessions/" + owners[-1]["session_id"])
        replacement = await create(client)
        replacement = await observed(
            client, replacement, lambda item: current_quotes(item) and ready(item)
        )
        assert replacement["session_id"] != owners[-1]["session_id"]
        assert profile.transport.status()["attempts"] == attempts


@pytest.mark.asyncio
async def test_optional_comparison_and_context_are_exact_bounded_and_do_not_replace_primary():
    async with display() as (_, profile, _, client):
        frame = await create(client)
        frame = await observed(
            client, frame, lambda item: current_quotes(item) and ready(item)
        )
        generation, epochs = frame["generation"], quote_epochs(frame)
        peer, context = PRODUCTS["coinbase"][1], PRODUCTS["hyperliquid"][0]
        original_streams = {
            status.key: (status.stream_id, status.connection_epoch)
            for status in profile.registry.snapshot()
        }
        for scope, identity in (("market", peer), ("context", context)):
            frame = await post(
                client,
                "comparisons",
                {
                    **action(frame),
                    "instrument_id": identity,
                    "enabled": True,
                    "scope": scope,
                },
            )
        frame = await observed(
            client, frame, lambda item: ready(item) and ready(item, peer)
        )
        assert frame["generation"] == generation
        assert frame["selection"]["instrument_id"] == PRIMARY
        assert frame["selection"]["comparison_ids"] == [peer]
        assert frame["selection"]["context_ids"] == [context]
        expected = market_scope(PRIMARY, peer) | {
            (context, channel) for channel in ("reference", "context")
        }
        assert scopes(profile) == expected
        rows = []
        try:
            async with asyncio.timeout(4):
                while True:
                    result = await post(client, "context", action(frame))
                    rows = result["snapshot"]["contexts"]
                    if any(
                        row["instrument"]["instrument_id"] == context
                        and row["eligibility"]["eligible"]
                        for row in rows
                    ):
                        break
        except TimeoutError as exc:
            status = [
                {
                    "instrument_id": row["instrument"]["instrument_id"],
                    "eligibility": row["eligibility"],
                }
                for row in rows
            ]
            raise AssertionError(
                f"context observation deadline; instrument={context}; status={status!r}"
            ) from exc
        assert len(rows) == 1
        (instrument,) = profile.resolve([context])
        assert_price(rows[0]["value"]["mark"], instrument)
        assert Decimal(rows[0]["value"]["open_interest"]) > 0
        for scope, identity in (
            ("market", PRODUCTS["kraken"][2]),
            ("context", PRODUCTS["hyperliquid"][1]),
        ):
            before = profile.transport.status()["attempts"]
            response = await client.post(
                "/api/v1/comparisons",
                json={
                    **action(frame),
                    "instrument_id": identity,
                    "enabled": True,
                    "scope": scope,
                },
            )
            assert response.status_code == 429, response.text
            assert scopes(profile) == expected
            assert profile.transport.status()["attempts"] == before
        for scope, identity in (("market", peer), ("context", context)):
            frame = await post(
                client,
                "comparisons",
                {
                    **action(frame),
                    "instrument_id": identity,
                    "enabled": False,
                    "scope": scope,
                },
            )
        assert frame["generation"] == generation and quote_epochs(frame) == epochs
        assert scopes(profile) == market_scope(PRIMARY)
        assert {
            status.key: (status.stream_id, status.connection_epoch)
            for status in profile.registry.snapshot()
        } == original_streams
        assert ready(frame)


@pytest.mark.asyncio
async def test_spot_perpetual_switches_fence_generation_without_quote_redial_or_substitution():
    raw_frames: list[RawFrame] = []
    async with display(raw_frames=raw_frames) as (_, profile, _, client):
        frame = await create(client)
        frame = await observed(
            client, frame, lambda item: current_quotes(item) and ready(item)
        )
        epochs, attempts = quote_epochs(frame), frame["monitor"]["attempts"]
        for identity in (PRODUCTS["hyperliquid"][0], PRIMARY):
            previous = frame
            old_streams = {status.stream_id for status in profile.registry.snapshot()}
            frame = await post(
                client, "subscriptions", {**action(previous), "instrument_id": identity}
            )
            assert int(frame["generation"]) == int(previous["generation"]) + 1
            assert frame["selection"]["instrument_id"] == identity
            frame = await observed(client, frame, ready)
            (instrument,) = profile.resolve([identity])
            assert_native(frame, instrument)
            await assert_tape(client, frame, instrument, raw_frames)
            assert scopes(profile) == market_scope(identity)
            assert old_streams.isdisjoint(
                status.stream_id for status in profile.registry.snapshot()
            )
            assert {
                status.connection_epoch for status in profile.registry.snapshot()
            } == {1}
            assert frame["book"]["connection_epoch"] == "1"
            assert (
                quote_epochs(frame) == epochs
                and frame["monitor"]["attempts"] == attempts
            )
            response = await client.post(
                "/api/v1/display/watch", json={**action(previous), "instrument_ids": []}
            )
            assert response.status_code == 409, response.text
            response = await client.post(
                "/api/v1/subscriptions",
                json={**action(frame), "instrument_id": "kraken:spot-v2:spot:ADA/USD"},
            )
            assert response.status_code == 422, response.text
            unchanged = await frame_for(client, frame)
            assert unchanged["generation"] == frame["generation"]
            assert unchanged["selection"] == frame["selection"]
            assert quote_epochs(unchanged) == epochs
            assert scopes(profile) == market_scope(identity)


@pytest.mark.asyncio
@pytest.mark.parametrize("venue", tuple(PRODUCTS))
async def test_interrupt_observes_invalidation_then_fresh_native_and_quote_epochs(
    venue,
):
    identity = PRODUCTS[venue][0]
    raw_frames: list[RawFrame] = []
    async with display(identity, raw_frames=raw_frames) as (
        fixture,
        profile,
        _,
        client,
    ):
        frame = await create(client, identity)
        frame = await observed(
            client, frame, lambda item: current_quotes(item) and ready(item)
        )
        generation, epochs = frame["generation"], quote_epochs(frame)
        native_epochs = {
            status.key.channel: status.connection_epoch
            for status in profile.registry.snapshot()
        }
        (instrument,) = profile.resolve([identity])
        old_market = await assert_tape(client, frame, instrument, raw_frames)
        cut = time.time_ns()
        cut_mono = time.monotonic_ns()
        epoch_cuts = {}

        def observe_epoch(events, books):
            first = events[0]
            if (
                isinstance(first.payload, Control)
                and first.payload.kind == "source_change"
            ):
                for status in profile.registry.snapshot():
                    if status.stream_id == first.stream_id:
                        epoch_cuts[status.key.channel] = status

        unsubscribe = profile.registry.subscribe_processed(observe_epoch)
        interruption = asyncio.create_task(fixture.interrupt(venue))
        try:
            invalid_quotes, invalid_native = await asyncio.gather(
                observed(
                    client,
                    frame,
                    lambda item: all(
                        quotes(item)[key]["touch"] is None for key in PRODUCTS[venue]
                    ),
                ),
                observed(
                    client,
                    frame,
                    lambda item: any(
                        row["instrument_id"] == identity
                        and not row["book"]["eligible"]
                        and not row["trades"]["eligible"]
                        for row in item["market_readiness"]
                    ),
                ),
            )
            assert (
                invalid_quotes["generation"]
                == invalid_native["generation"]
                == generation
            )
            assert all(
                quotes(invalid_quotes)[key]["state"] != "current"
                for key in PRODUCTS[venue]
            )
            for key in STARTERS - set(PRODUCTS[venue]):
                assert quotes(invalid_quotes)[key]["epoch"] == epochs[key]
            await interruption
        finally:
            if not interruption.done():
                interruption.cancel()
            await asyncio.gather(interruption, return_exceptions=True)
        recovered = await observed(
            client, invalid_native, lambda item: current_quotes(item) and ready(item)
        )
        assert recovered["generation"] == generation
        assert recovered["selection"]["instrument_id"] == identity
        for key in PRODUCTS[venue]:
            row = quotes(recovered)[key]
            assert row["epoch"] == max(epochs.values()) + 1
            assert int(row["touch"]["received_wall_ns"]) >= cut
        for key in STARTERS - set(PRODUCTS[venue]):
            assert quotes(recovered)[key]["epoch"] == epochs[key]
        for status in profile.registry.snapshot():
            assert status.connection_epoch == native_epochs[status.key.channel] + 1
        unsubscribe()
        assert set(epoch_cuts) == {"book", "trades"}
        for channel, status in epoch_cuts.items():
            assert status.connection_epoch == native_epochs[channel] + 1
            assert status.last_receive_mono_ns is None
            assert status.last_processing is None
            assert status.last_book_observation_mono_ns is None
        recovered_status = _book_ingestion(recovered)
        assert int(recovered_status["last_receive_mono_ns"]) >= cut_mono
        assert int(recovered_status["last_book_observation_mono_ns"]) >= cut_mono
        assert int(recovered_status["last_processing"]["receive_mono_ns"]) >= cut_mono
        assert int(recovered["book"]["connection_epoch"]) == native_epochs["book"] + 1
        market = await post(
            client,
            "market-data",
            {
                **action(recovered),
                "after_delivery": old_market["cursor"]["delivery"],
                "after_event": old_market["cursor"]["event"],
                "limit": 2000,
            },
        )
        live_prints = _assert_tape_rows(
            market, instrument, raw_frames, native_epochs["trades"] + 1
        )
        # Subscription history may arrive after the cut; its receive time alone
        # is not evidence of fresh trading. Require actual new-epoch updates.
        assert all(
            int(row["asof"]["receive_mono_ns"]) >= cut_mono
            and int(row["asof"]["exchange_event_wall_ns"]) >= cut
            for row in live_prints
        )
        assert {row["trade"]["dedup_key"] for row in old_market["trades"]}.isdisjoint(
            row["trade"]["dedup_key"] for row in market["trades"]
        )
        await assert_tape(client, recovered, instrument, raw_frames)
        assert scopes(profile) == market_scope(identity)


@pytest.mark.asyncio
async def test_offline_transition_releases_native_and_monitor_ownership_without_new_io():
    async with display() as (_, profile, runtime, client):
        assert runtime.demo is None and runtime.demo_task is None
        assert not runtime.demo_ready.is_set()
        live = await create(client)
        live = await observed(
            client, live, lambda item: current_quotes(item) and ready(item)
        )
        assert runtime.demo is None and runtime.demo_task is None
        assert not runtime.demo_ready.is_set()
        response = await client.delete("/api/v1/sessions/" + live["session_id"])
        assert response.status_code == 200
        assert profile.registry.snapshot() == ()
        assert profile.monitor.snapshot(live["session_id"])["rows"] == []
        assert profile.monitor.snapshot(live["session_id"])["connections"] == 0
        assert profile.transport.status()["connections"] == 0
        budget = profile.transport.status()
        assert runtime.demo is None and runtime.demo_task is None
        assert not runtime.demo_ready.is_set()
        offline = await post(
            client, "sessions", {"mode": "demo", "source_id": runtime.demo_id}
        )
        assert runtime.demo is not None and runtime.demo_ready.is_set()
        owner = runtime.sessions[offline["session_id"]]
        assert owner.reader is runtime.demo and owner.replay is not None
        assert offline["source"]["display_only"]
        assert offline["source"]["mode"] == "demo"
        assert profile.monitor.snapshot(offline["session_id"])["rows"] == []
        response = await client.post(
            "/api/v1/display/watch",
            json={**action(offline), "instrument_ids": [PRIMARY]},
        )
        assert response.status_code == 422, response.text
        response = await client.delete("/api/v1/sessions/" + offline["session_id"])
        assert response.status_code == 200
        assert offline["session_id"] not in runtime.sessions
        assert owner.closed and owner.play_task is None
        assert owner.visuals is None and not owner.trade_history.trades
        assert profile.monitor.snapshot(offline["session_id"])["rows"] == []
        assert profile.registry.snapshot() == ()
        for counter in (
            "connections",
            "attempts",
            "subscriptions",
            "http_requests",
            "payload_bytes",
        ):
            assert profile.transport.status()[counter] == budget[counter]
