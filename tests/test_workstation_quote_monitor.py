"""Authored quote sockets: no provider access, service patches, or wall-clock waits."""

import asyncio
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
import json
from typing import Any

import pytest
from websockets.datastructures import Headers
from websockets.exceptions import InvalidStatus
from websockets.http11 import Response

from src.workstation.instruments import AssetId, AssetIdentity, Instrument, InstrumentId
from src.workstation.quote_monitor import QuoteMonitor
from src.workstation.transport import PublicTransportError


class ManualClock:
    def __init__(self) -> None:
        self.now = 1_000

    def __call__(self) -> int:
        return self.now


class Socket:
    """A next-read barrier acknowledges consumption, not merely queue insertion."""

    def __init__(self) -> None:
        self.incoming: asyncio.Queue[tuple[Any, asyncio.Future[None] | None]] = (
            asyncio.Queue()
        )
        self.reading = asyncio.Event()
        self.entered = asyncio.Event()
        self.closing = asyncio.Event()
        self.closed = asyncio.Event()
        self.allow_enter = asyncio.Event()
        self.allow_close = asyncio.Event()
        self.allow_enter.set()
        self.allow_close.set()
        self.enter_error: Exception | None = None
        self.pending: asyncio.Future[None] | None = None
        self.sent: list[str] = []
        self.pinging = asyncio.Event()
        self.allow_ping = asyncio.Event()
        self.allow_ping.set()
        self.ping_cancelled = asyncio.Event()
        self.allow_ping_cleanup = asyncio.Event()
        self.allow_ping_cleanup.set()
        self.ping_finished = asyncio.Event()
        self.ping_error: Exception | None = None
        self.ping_cancel_error: Exception | None = None
        self.blocked_subscription: int | None = None
        self.subscription_count = 0
        self.subscribing = asyncio.Event()
        self.allow_subscription = asyncio.Event()
        self.allow_subscription.set()
        self.subscription_cancelled = asyncio.Event()
        self.allow_subscription_cleanup = asyncio.Event()
        self.allow_subscription_cleanup.set()
        self.subscription_finished = asyncio.Event()
        self.subscription_error: Exception | None = None
        self.subscription_cancel_error: Exception | None = None

    async def __aenter__(self) -> "Socket":
        self.entered.set()
        await self.allow_enter.wait()
        if self.enter_error is not None:
            raise self.enter_error
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.closing.set()
        await self.allow_close.wait()
        self.closed.set()

    async def send(self, payload: str) -> None:
        self.sent.append(payload)
        if payload == '{"method":"ping"}':
            self.pinging.set()
            try:
                await self.allow_ping.wait()
                if self.ping_error is not None:
                    raise self.ping_error
            except asyncio.CancelledError:
                self.ping_cancelled.set()
                await self.allow_ping_cleanup.wait()
                if self.ping_cancel_error is not None:
                    raise self.ping_cancel_error
                raise
            finally:
                self.ping_finished.set()
        else:
            self.subscription_count += 1
            if self.subscription_count == self.blocked_subscription:
                self.subscribing.set()
                try:
                    await self.allow_subscription.wait()
                    if self.subscription_error is not None:
                        raise self.subscription_error
                except asyncio.CancelledError:
                    self.subscription_cancelled.set()
                    await self.allow_subscription_cleanup.wait()
                    if self.subscription_cancel_error is not None:
                        raise self.subscription_cancel_error
                    raise
                finally:
                    self.subscription_finished.set()

    def __aiter__(self) -> "Socket":
        return self

    async def __anext__(self) -> str | bytes:
        if self.pending is not None:
            self.pending.set_result(None)
            self.pending = None
        self.reading.set()
        payload, self.pending = await self.incoming.get()
        if payload is None:
            raise StopAsyncIteration
        if isinstance(payload, Exception):
            raise payload
        return payload

    async def publish(self, payload: dict[str, Any] | str | bytes) -> None:
        if isinstance(payload, dict):
            payload = json.dumps(payload, separators=(",", ":"))
        consumed = asyncio.get_running_loop().create_future()
        self.incoming.put_nowait((payload, consumed))
        await consumed

    async def fault(self, payload: Any) -> None:
        if isinstance(payload, dict):
            payload = json.dumps(payload, separators=(",", ":"))
        self.incoming.put_nowait((payload, None))
        await self.closing.wait()


class SocketFactory:
    def __init__(self) -> None:
        self.planned: deque[Socket] = deque()
        self.started: asyncio.Queue[Socket] = asyncio.Queue()
        self.sockets: list[Socket] = []

    def plan(self) -> Socket:
        socket = Socket()
        self.planned.append(socket)
        return socket

    def __call__(self, endpoint: str, **options: Any) -> Socket:
        socket = self.planned.popleft() if self.planned else Socket()
        self.sockets.append(socket)
        self.started.put_nowait(socket)
        return socket

    async def ready(self) -> Socket:
        socket = await self.started.get()
        await socket.reading.wait()
        return socket


class HeartbeatTimer:
    """Author deadlines explicitly, without advancing the event loop's clock."""

    def __init__(self) -> None:
        self.pending: asyncio.Queue[asyncio.Future[None]] = asyncio.Queue()

    async def pause(self) -> None:
        deadline = asyncio.get_running_loop().create_future()
        self.pending.put_nowait(deadline)
        await deadline

    async def ready(self) -> asyncio.Future[None]:
        return await self.pending.get()


@asynccontextmanager
async def running(*, stale_ns=100):
    factory, clock = SocketFactory(), ManualClock()
    monitor = QuoteMonitor(
        factory, clock_ns=clock, stale_ns=stale_ns, reconnect_seconds=0
    )
    async with asyncio.timeout(5):
        try:
            yield monitor, factory, clock
        finally:
            for socket in (*factory.sockets, *factory.planned):
                socket.allow_enter.set()
                socket.allow_close.set()
                socket.allow_ping.set()
                socket.allow_ping_cleanup.set()
                socket.allow_subscription.set()
                socket.allow_subscription_cleanup.set()
            await monitor.close()


async def turn() -> None:
    """Join one explicitly scheduled callback, never poll for readiness."""
    reached = asyncio.get_running_loop().create_future()
    asyncio.get_running_loop().call_soon(reached.set_result, None)
    await reached


def instrument(symbol: str = "BTC", *, venue: str = "kraken") -> Instrument:
    families = {
        "kraken": "spot-v2",
        "binance-us": "spot-v3",
        "coinbase": "advanced-trade",
        "hyperliquid": "info",
    }
    market = "perpetual" if venue == "hyperliquid" else "spot"
    quote = "USDT" if venue == "hyperliquid" else "USD"
    native = {
        "kraken": f"{symbol}/{quote}",
        "binance-us": f"{symbol}{quote}",
        "coinbase": f"{symbol}-{quote}",
        "hyperliquid": symbol,
    }[venue]
    return Instrument(
        instrument_id=InstrumentId(f"{venue}:{families[venue]}:{market}:{native}"),
        metadata_version="authored-v1",
        venue=venue,
        api_family=families[venue],
        native_symbol=native,
        base=AssetIdentity(
            AssetId(symbol),
            symbol,
            native_token_id=symbol if venue == "coinbase" else None,
        ),
        quote=AssetIdentity(
            AssetId(quote),
            quote,
            native_token_id=quote if venue == "coinbase" else None,
        ),
        tick_size=Decimal("0.01"),
        lot_size=Decimal("0.01"),
        market_type=market,
        dex_namespace="default" if venue == "hyperliquid" else None,
        native_asset_id=(
            "0" if venue == "hyperliquid" else native if venue == "coinbase" else None
        ),
        settlement=(
            AssetIdentity(AssetId("USDC"), "USDC") if venue == "hyperliquid" else None
        ),
        data_access="available",
        metadata_source="authored-offline",
    )


def ticker(item: Instrument, *, bid: str = "100.00") -> dict[str, Any]:
    return {
        "symbol": item.native_symbol,
        "bid": bid,
        "ask": "102.00",
        "bid_qty": "1.00",
        "ask_qty": "2.00",
        "last": "101.00",
    }


def kraken(*items: Instrument, bid: str = "100.00") -> dict[str, Any]:
    return {
        "channel": "ticker",
        "type": "snapshot",
        "data": [ticker(item, bid=bid) for item in items],
    }


def binance(item: Instrument, sequence: int, *, bid: str = "100.00") -> dict:
    return {
        "stream": f"{item.native_symbol.lower()}@bookTicker",
        "data": {
            "u": sequence,
            "s": item.native_symbol,
            "b": bid,
            "B": "1.00",
            "a": "102.00",
            "A": "2.00",
        },
    }


def hyperliquid_bbo(stamp: int = 1) -> dict[str, Any]:
    return {
        "channel": "bbo",
        "data": {
            "coin": "BTC",
            "time": stamp,
            "bbo": [
                {"px": "100.00", "sz": "1.00", "n": 1},
                {"px": "102.00", "sz": "2.00", "n": 1},
            ],
        },
    }


def coinbase(sequence: int, *members: Instrument) -> dict[str, Any]:
    return {
        "channel": "ticker",
        "sequence_num": sequence,
        "events": [
            {
                "type": "update",
                "tickers": [
                    {
                        "product_id": item.native_symbol,
                        "best_bid": "100",
                        "best_ask": "102",
                    }
                    for item in members
                ],
            }
        ],
    }


def rows(monitor: QuoteMonitor, owner: str = "desk") -> list[dict[str, Any]]:
    return monitor.snapshot(owner)["rows"]


def row(monitor: QuoteMonitor, owner: str = "desk") -> dict[str, Any]:
    selected = rows(monitor, owner)
    assert len(selected) == 1
    return selected[0]


@pytest.mark.asyncio
async def test_overlapping_owners_share_multiplexed_latest_quotes_without_scope_leaks():
    btc, eth, sol = (instrument(name) for name in ("BTC", "ETH", "SOL"))
    async with running() as (monitor, factory, _):
        await monitor.replace("left", (btc, eth, sol))
        socket = await factory.ready()
        await socket.publish(kraken(btc, eth, sol))
        await monitor.replace("right", (eth, btc))
        assert [r["instrument_id"] for r in rows(monitor, "right")] == [
            eth.instrument_id,
            btc.instrument_id,
        ]
        assert all(r["state"] == "current" for r in rows(monitor, "right"))
        baseline = monitor.snapshot("left")
        assert baseline["connections"] == 1
        assert baseline["subscriptions"] == 3
        assert rows(monitor, "unknown") == []
        assert all("SOL" not in json.dumps(r) for r in rows(monitor, "right"))

        await monitor.replace("left", (sol, btc, eth))
        await monitor.replace("left", (sol, btc, eth))
        await monitor.replace("right", (btc,))
        assert monitor.snapshot("left")["attempts"] == baseline["attempts"]
        assert [r["instrument_id"] for r in rows(monitor, "left")] == [
            sol.instrument_id,
            btc.instrument_id,
            eth.instrument_id,
        ]
        await socket.publish(kraken(btc, bid="99.00"))
        assert row(monitor, "right")["touch"]["bid"] == "99.00"
        assert rows(monitor, "left")[1]["touch"]["bid"] == "99.00"
        detached = row(monitor, "right")
        detached["touch"]["bid"] = "1.00"
        assert row(monitor, "right")["touch"]["bid"] == "99.00"

        await monitor.release("right")
        await monitor.release("right")
        assert rows(monitor, "right") == []
        assert monitor.snapshot("left")["connections"] == 1
        assert monitor.snapshot("left")["attempts"] == baseline["attempts"]
        await monitor.release("left")
        assert socket.closed.is_set()
        empty = monitor.snapshot("left")
        assert empty["rows"] == []
        assert empty["connections"] == empty["subscriptions"] == 0
        await monitor.replace("right", (btc,))
        fresh = await factory.ready()
        assert fresh is not socket
        assert row(monitor, "right")["touch"] is None
        await fresh.publish(kraken(btc, bid="98.00"))
        assert row(monitor, "right")["touch"]["bid"] == "98.00"


@pytest.mark.asyncio
async def test_changed_group_is_joined_before_replacement_other_venue_stays_current():
    btc, eth = instrument(), instrument("ETH")
    other = instrument(venue="binance-us")
    async with running() as (monitor, factory, _):
        await monitor.replace("desk", (btc,))
        old = await factory.ready()
        await old.publish(kraken(btc))
        await monitor.replace("peer", (other,))
        independent = await factory.ready()
        await independent.publish(binance(other, 10))
        old.allow_close.clear()
        replacement = asyncio.create_task(monitor.replace("desk", (eth,)))
        try:
            await old.closing.wait()
            assert not replacement.done()
            assert all(r["touch"] is None for r in rows(monitor))
            assert row(monitor, "peer")["state"] == "current"
            assert monitor.snapshot("peer")["attempts"] == 2
            old.allow_close.set()
            await replacement
            fresh = await factory.ready()
            assert old.closed.is_set()
            assert row(monitor)["instrument_id"] == eth.instrument_id
            assert row(monitor)["touch"] is None
            await fresh.publish(kraken(eth, bid="97.00"))
            assert row(monitor)["touch"]["bid"] == "97.00"
            assert row(monitor, "peer")["touch"]["bid"] == "100.00"
        finally:
            old.allow_close.set()
            await asyncio.gather(replacement, return_exceptions=True)


@pytest.mark.asyncio
async def test_repeated_release_cancellation_cannot_outlive_socket_cleanup():
    btc = instrument()
    async with running() as (monitor, factory, _):
        await monitor.replace("desk", (btc,))
        socket = await factory.ready()
        await socket.publish(kraken(btc))
        socket.allow_close.clear()
        releasing = asyncio.create_task(monitor.release("desk"))
        try:
            await socket.closing.wait()
            assert rows(monitor) == []
            for _ in range(2):
                releasing.cancel()
                await turn()
                assert not releasing.done()
                assert not socket.closed.is_set()
            socket.allow_close.set()
            with pytest.raises(asyncio.CancelledError):
                await releasing
            assert socket.closed.is_set()
            assert monitor.snapshot("desk")["subscriptions"] == 0
            assert monitor.snapshot("desk")["connections"] == 0
            await monitor.replace("desk", (btc,))
            await factory.ready()
            assert row(monitor)["touch"] is None
        finally:
            socket.allow_close.set()
            await asyncio.gather(releasing, return_exceptions=True)


@pytest.mark.asyncio
async def test_quiet_market_and_heartbeats_never_refresh_receiver_age():
    btc, eth = instrument(), instrument("ETH")
    async with running() as (monitor, factory, clock):
        await monitor.replace("desk", (btc, eth))
        socket = await factory.ready()
        assert all(r["state"] == "waiting" for r in rows(monitor))
        await socket.publish({"channel": "heartbeat"})
        assert all(r["touch"] is None for r in rows(monitor))
        await socket.publish(kraken(btc, eth))
        clock.now = 1_099
        before = rows(monitor)
        assert all(r["state"] == "current" for r in before)
        assert all(r["touch"]["age_ns"] == "99" for r in before)
        clock.now = 1_100
        await socket.publish({"channel": "heartbeat"})
        assert all(r["state"] == "stale" for r in rows(monitor))
        assert all(r["touch"] is None for r in rows(monitor))
        await socket.publish(kraken(btc, bid="99.00"))
        current, quiet = rows(monitor)
        assert current["state"] == "current"
        assert quiet["state"] == "stale" and quiet["touch"] is None
        clock.now = 1_050
        assert rows(monitor)[0]["touch"]["age_ns"] == "0"
        assert monitor.snapshot("desk")["attempts"] == 1


@pytest.mark.asyncio
async def test_context_freshness_is_independent_and_never_substitutes_for_touch():
    btc = instrument(venue="hyperliquid")
    async with running() as (monitor, factory, clock):
        await monitor.replace("desk", (btc,))
        socket = await factory.ready()
        context = {
            "channel": "activeAssetCtx",
            "data": {
                "coin": "BTC",
                "ctx": {
                    "markPx": "101.00",
                    "oraclePx": "100.00",
                    "funding": "0.0001",
                    "openInterest": "2.00",
                },
            },
        }
        await socket.publish(context)
        assert row(monitor)["state"] == "waiting"
        assert row(monitor)["touch"] is None
        assert row(monitor)["context"]["mark"] == "101.00"
        assert "index" not in row(monitor)["context"]
        clock.now = 1_050
        await socket.publish(hyperliquid_bbo())
        touch = row(monitor)["touch"]
        assert touch["exchange_ns"] == "1000000"
        assert "last" not in touch
        clock.now = 1_100
        assert row(monitor)["state"] == "current"
        assert row(monitor)["touch"]["age_ns"] == "50"
        assert row(monitor)["context"] is None
        clock.now = 1_150
        context["data"]["ctx"]["markPx"] = "102.00"
        await socket.publish(context)
        assert row(monitor)["state"] == "stale"
        assert row(monitor)["touch"] is None
        assert row(monitor)["context"]["mark"] == "102.00"


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked_subscription", [2, 5, 96])
async def test_hyperliquid_large_union_receives_and_expires_during_paced_startup(
    monkeypatch, blocked_subscription
):
    members = tuple(
        instrument(symbol, venue="hyperliquid")
        for symbol in ("BTC", *(f"COIN{index:02}" for index in range(47)))
    )
    timer = HeartbeatTimer()
    async with running() as (monitor, factory, clock):
        monkeypatch.setattr(monitor, "_heartbeat_pause", timer.pause)
        socket = factory.plan()
        socket.blocked_subscription = blocked_subscription
        socket.allow_subscription.clear()
        await monitor.replace("desk", members)
        await factory.ready()
        await socket.subscribing.wait()
        deadline = await timer.ready()
        await monitor.replace("peer", (members[0],))
        assert socket.subscription_count == blocked_subscription
        assert all(item["state"] == "waiting" for item in rows(monitor))

        await socket.publish(hyperliquid_bbo())
        initial = row(monitor, "peer")
        assert initial["state"] == "current"
        assert initial["touch"]["age_ns"] == "0"
        assert all(item["touch"] is None for item in rows(monitor)[1:])
        # Acknowledgements, including a later member, are not observations.
        await socket.publish(
            {
                "channel": "subscriptionResponse",
                "data": {
                    "method": "subscribe",
                    "subscription": {
                        "type": "bbo",
                        "coin": members[-1].native_symbol,
                    },
                },
            }
        )
        assert all(item["state"] == "waiting" for item in rows(monitor)[1:])
        clock.now += 99
        assert row(monitor, "peer")["touch"]["age_ns"] == "99"
        clock.now += 1
        assert row(monitor, "peer")["state"] == "stale"
        assert row(monitor, "peer")["touch"] is None
        assert not socket.subscription_finished.is_set()

        # Keepalive is already owned exactly once while later sends are paced.
        deadline.set_result(None)
        await socket.pinging.wait()
        deadline = await timer.ready()
        await socket.publish({"channel": "pong"})
        assert socket.sent.count('{"method":"ping"}') == 1
        assert row(monitor, "peer")["state"] == "stale"
        socket.allow_subscription.set()
        await socket.subscription_finished.wait()
        await turn()
        assert socket.subscription_count == 96
        assert row(monitor, "peer")["state"] == "stale"
        assert row(monitor, "peer")["epoch"] == initial["epoch"]
        assert monitor.snapshot("desk")["attempts"] == 1
        assert monitor.snapshot("desk")["connections"] == 1
        await monitor.release("desk")
        # The changed union retires the old receiver and heartbeat together.
        assert socket.closed.is_set()
        assert deadline.cancelled()
        fresh = await factory.ready()
        assert row(monitor, "peer")["touch"] is None
        await fresh.publish(hyperliquid_bbo())
        assert row(monitor, "peer")["state"] == "current"


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked_subscription", [1, 2, 5])
@pytest.mark.parametrize("withdraw", [False, True])
async def test_hyperliquid_blocked_subscription_retirement_joins_before_replacement(
    monkeypatch, blocked_subscription, withdraw
):
    members = tuple(
        instrument(symbol, venue="hyperliquid") for symbol in ("BTC", "ETH", "SOL")
    )
    timer = HeartbeatTimer()
    async with running() as (monitor, factory, _):
        monkeypatch.setattr(monitor, "_heartbeat_pause", timer.pause)
        socket = factory.plan()
        socket.blocked_subscription = blocked_subscription
        socket.allow_subscription.clear()
        socket.allow_subscription_cleanup.clear()
        socket.allow_close.clear()
        await monitor.replace("desk", members)
        assert await factory.started.get() is socket
        await socket.subscribing.wait()
        deadline = None
        if blocked_subscription > 1:
            await socket.reading.wait()
            deadline = await timer.ready()
            await socket.publish(hyperliquid_bbo())
            assert rows(monitor)[0]["state"] == "current"
        else:
            assert not socket.reading.is_set()
            assert all(item["state"] == "connecting" for item in rows(monitor))
        epoch = rows(monitor)[0]["epoch"]
        ingress = monitor.snapshot("desk")["messages"]
        mutation = asyncio.create_task(
            monitor.release("desk")
            if withdraw
            else monitor.replace("desk", (members[1],))
        )
        await socket.subscription_cancelled.wait()
        assert not socket.subscription_finished.is_set()
        assert not socket.closing.is_set()
        assert all(item["touch"] is None for item in rows(monitor))
        if deadline is not None:
            assert deadline.cancelled()
        # Queued old-epoch input cannot revive a retired or still-unsent row.
        socket.incoming.put_nowait((json.dumps(hyperliquid_bbo()), None))
        mutation.cancel()
        await turn()
        assert not mutation.done()
        assert monitor.snapshot("desk")["messages"] == ingress
        socket.allow_subscription_cleanup.set()
        await socket.closing.wait()
        assert socket.subscription_finished.is_set()
        assert socket.subscription_count == blocked_subscription
        assert not socket.closed.is_set()
        socket.allow_close.set()
        with pytest.raises(asyncio.CancelledError):
            await mutation
        assert socket.closed.is_set()
        if withdraw:
            assert rows(monitor) == []
            assert monitor.snapshot("desk")["connections"] == 0
        else:
            fresh = await factory.ready()
            assert fresh is not socket
            assert row(monitor)["epoch"] > epoch
            assert row(monitor)["instrument_id"] == members[1].instrument_id
            assert row(monitor)["touch"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked_subscription", [1, 2, 5])
async def test_hyperliquid_subscription_refusal_aborts_remaining_startup(
    monkeypatch, blocked_subscription
):
    members = tuple(
        instrument(symbol, venue="hyperliquid") for symbol in ("BTC", "ETH", "SOL")
    )
    timer = HeartbeatTimer()
    async with running() as (monitor, factory, _):
        monkeypatch.setattr(monitor, "_heartbeat_pause", timer.pause)
        socket = factory.plan()
        socket.blocked_subscription = blocked_subscription
        socket.allow_subscription.clear()
        socket.allow_close.clear()
        socket.subscription_error = PublicTransportError("blocked", status=403)
        await monitor.replace("desk", members)
        assert await factory.started.get() is socket
        await socket.subscribing.wait()
        deadline = None
        if blocked_subscription > 1:
            deadline = await timer.ready()
            await socket.publish(hyperliquid_bbo())
        socket.allow_subscription.set()
        await socket.closing.wait()
        assert socket.subscription_count == blocked_subscription
        assert all(
            item["state"] == "blocked"
            and item["reason"] == "blocked"
            and item["touch"] is None
            for item in rows(monitor)
        )
        if deadline is not None:
            assert deadline.cancelled()
        socket.allow_close.set()
        await socket.closed.wait()
        await monitor.replace("peer", (members[0],))
        await monitor.replace("desk", (members[1],))
        assert monitor.snapshot("desk")["attempts"] == 1
        assert monitor.snapshot("desk")["connections"] == 0
        assert row(monitor, "peer")["state"] == "blocked"
        assert row(monitor)["state"] == "blocked"
        await monitor.release("desk")
        await monitor.release("peer")
        await monitor.replace("desk", (members[0],))
        await factory.ready()
        assert row(monitor)["state"] == "waiting"
        assert row(monitor)["touch"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("late_refusal", [False, True])
async def test_hyperliquid_startup_refusal_wins_during_subscription_cleanup(
    monkeypatch, late_refusal
):
    btc, eth = (instrument(symbol, venue="hyperliquid") for symbol in ("BTC", "ETH"))
    timer = HeartbeatTimer()
    async with running() as (monitor, factory, _):
        monkeypatch.setattr(monitor, "_heartbeat_pause", timer.pause)
        socket = factory.plan()
        socket.blocked_subscription = 2
        socket.allow_subscription.clear()
        socket.allow_subscription_cleanup.clear()
        if late_refusal:
            socket.subscription_cancel_error = PublicTransportError(
                "blocked", status=403
            )
        await monitor.replace("desk", (btc, eth))
        await factory.ready()
        await socket.subscribing.wait()
        deadline = await timer.ready()
        await socket.publish(hyperliquid_bbo())
        socket.incoming.put_nowait(
            (
                OSError("private-receive-failure")
                if late_refusal
                else '{"channel":"error","data":"private-refusal"}',
                None,
            )
        )
        await socket.subscription_cancelled.wait()
        assert rows(monitor)[0]["reason"] == (
            "network_error" if late_refusal else "blocked"
        )
        assert all(item["touch"] is None for item in rows(monitor))
        assert not socket.closing.is_set()
        await monitor.replace("peer", (btc,))
        # Change the union without releasing the venue's final lease.
        replacement = asyncio.create_task(
            monitor.replace("desk", (eth, instrument("SOL", venue="hyperliquid")))
        )
        await turn()
        assert not replacement.done()
        socket.allow_subscription_cleanup.set()
        await replacement
        assert socket.closed.is_set()
        assert deadline.cancelled()
        assert socket.subscription_count == 2
        for owner in ("desk", "peer"):
            assert all(
                item["state"] == "blocked"
                and item["reason"] == "blocked"
                and item["touch"] is None
                for item in rows(monitor, owner)
            )
        assert monitor.snapshot("desk")["attempts"] == 1
        assert monitor.snapshot("desk")["connections"] == 0


@pytest.mark.asyncio
async def test_hyperliquid_concurrent_startup_faults_charge_one_retry_per_epoch(
    monkeypatch,
):
    btc = instrument(venue="hyperliquid")
    timer = HeartbeatTimer()
    async with running() as (monitor, factory, _):
        monkeypatch.setattr(monitor, "_heartbeat_pause", timer.pause)
        for _ in range(4):
            socket = factory.plan()
            socket.blocked_subscription = 2
            socket.allow_subscription.clear()
            socket.subscription_cancel_error = OSError("private-send-failure")
            socket.allow_close.clear()
        await monitor.replace("desk", (btc,))
        for attempt in range(4):
            socket = await factory.ready()
            await socket.subscribing.wait()
            deadline = await timer.ready()
            await socket.publish(hyperliquid_bbo())
            socket.incoming.put_nowait((OSError("private-receive-failure"), None))
            await socket.closing.wait()
            assert socket.subscription_cancelled.is_set()
            assert socket.subscription_finished.is_set()
            assert deadline.cancelled()
            failed = row(monitor)
            assert failed["state"] == ("unavailable" if attempt == 3 else "recovering")
            assert failed["reason"] == (
                "retry_exhausted:network_error" if attempt == 3 else "network_error"
            )
            assert failed["touch"] is None
            assert monitor.snapshot("desk")["attempts"] == attempt + 1
            socket.allow_close.set()
            await socket.closed.wait()
        await monitor.replace("desk", (btc, instrument("ETH", venue="hyperliquid")))
        assert monitor.snapshot("desk")["attempts"] == 4
        assert all(item["state"] == "unavailable" for item in rows(monitor))


@pytest.mark.asyncio
async def test_hyperliquid_keepalive_is_shared_without_refresh_or_owner_leakage(
    monkeypatch,
):
    btc, eth = (instrument(symbol, venue="hyperliquid") for symbol in ("BTC", "ETH"))
    other = instrument()
    timer = HeartbeatTimer()
    async with running() as (monitor, factory, clock):
        monkeypatch.setattr(monitor, "_heartbeat_pause", timer.pause)
        await monitor.replace("desk", (btc, eth))
        socket = await factory.ready()
        deadline = await timer.ready()
        await monitor.replace("peer", (btc,))
        await monitor.replace("other", (other,))
        independent = await factory.ready()
        await independent.publish(kraken(other))
        context = {
            "channel": "activeAssetCtx",
            "data": {"coin": "BTC", "ctx": {"markPx": "101.00"}},
        }
        await socket.publish(context)
        await socket.publish(hyperliquid_bbo())
        ingress = monitor.snapshot("desk")["messages"]
        clock.now += 100
        deadline.set_result(None)
        await socket.pinging.wait()
        deadline = await timer.ready()
        assert socket.sent.count('{"method":"ping"}') == 1
        assert '{"method":"ping"}' not in independent.sent
        assert monitor.snapshot("desk")["messages"] == ingress
        await socket.publish({"channel": "pong"})
        await socket.publish(context)
        for owner in ("desk", "peer"):
            selected = rows(monitor, owner)[0]
            assert selected["state"] == "stale"
            assert selected["touch"] is selected["context"] is None
        assert len(rows(monitor, "peer")) == 1
        assert rows(monitor, "stranger") == []
        assert rows(monitor, "desk")[1]["state"] == "waiting"
        await monitor.release("peer")
        assert not socket.closed.is_set()
        deadline.set_result(None)
        deadline = await timer.ready()
        await socket.publish({"channel": "pong"})
        assert socket.sent.count('{"method":"ping"}') == 2
        assert monitor.snapshot("desk")["attempts"] == 2
        await monitor.release("desk")
        assert socket.closed.is_set()
        assert deadline.cancelled()
        assert rows(monitor, "peer") == []
        assert monitor.snapshot("other")["connections"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["silence", "send"])
async def test_hyperliquid_heartbeat_faults_exhaust_once_per_epoch(monkeypatch, fault):
    btc = instrument(venue="hyperliquid")
    timer = HeartbeatTimer()
    async with running(stale_ns=120_000_000_000) as (monitor, factory, clock):
        monkeypatch.setattr(monitor, "_heartbeat_pause", timer.pause)
        await monitor.replace("desk", (btc,))
        await monitor.replace("peer", (btc,))
        for attempt in range(4):
            socket = await factory.ready()
            deadline = await timer.ready()
            socket.allow_close.clear()
            if fault == "send":
                socket.ping_error = OSError("private-authored-ping-failure")
            await socket.publish(hyperliquid_bbo())
            # Pong-only liveness is not the sustained touch delivery needed to
            # forgive previous failures, even after the healthy-time threshold.
            if fault == "silence":
                for _ in range(3):
                    clock.now += 30_000_000_000
                    deadline.set_result(None)
                    deadline = await timer.ready()
                    await socket.publish({"channel": "pong"})
            deadline.set_result(None)
            # Every ping arms its own deadline. Drain this epoch's registration
            # and prove a failed write retires it before opening another socket.
            response_deadline = await timer.ready()
            if fault == "silence":
                response_deadline.set_result(None)
            await socket.closing.wait()
            if fault == "send":
                assert response_deadline.cancelled()
            for owner in ("desk", "peer"):
                failed = row(monitor, owner)
                assert failed["state"] == (
                    "unavailable" if attempt == 3 else "recovering"
                )
                assert failed["reason"] == (
                    "retry_exhausted:network_error" if attempt == 3 else "network_error"
                )
                assert failed["touch"] is failed["context"] is None
                assert "private-authored" not in json.dumps(failed)
                assert monitor.snapshot(owner)["attempts"] == attempt + 1
            assert not socket.closed.is_set()
            socket.allow_close.set()
            await socket.closed.wait()
        await monitor.release("desk")
        await monitor.replace("peer", (btc, instrument("ETH", venue="hyperliquid")))
        assert monitor.snapshot("peer")["attempts"] == 4
        assert all(item["state"] == "unavailable" for item in rows(monitor, "peer"))


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["withdrawal", "retirement", "deadline", "failure"])
async def test_hyperliquid_blocked_ping_is_joined_before_socket_closure(
    monkeypatch, ending
):
    btc = instrument(venue="hyperliquid")
    timer = HeartbeatTimer()
    async with running() as (monitor, factory, _):
        monkeypatch.setattr(monitor, "_heartbeat_pause", timer.pause)
        await monitor.replace("desk", (btc,))
        socket = await factory.ready()
        deadline = await timer.ready()
        socket.allow_ping.clear()
        socket.allow_ping_cleanup.clear()
        socket.allow_close.clear()
        await socket.publish(hyperliquid_bbo())
        assert row(monitor)["state"] == "current"
        deadline.set_result(None)
        await socket.pinging.wait()
        deadline = await timer.ready()
        mutation = None
        if ending == "withdrawal":
            mutation = asyncio.create_task(monitor.release("desk"))
        elif ending == "retirement":
            mutation = asyncio.create_task(
                monitor.replace("desk", (instrument("ETH", venue="hyperliquid"),))
            )
        elif ending == "deadline":
            deadline.set_result(None)
        else:
            socket.incoming.put_nowait((OSError("authored-receive-failure"), None))
        await socket.ping_cancelled.wait()
        assert not socket.ping_finished.is_set()
        assert not socket.closing.is_set()
        assert all(item["touch"] is None for item in rows(monitor))
        if ending in ("deadline", "failure"):
            assert row(monitor)["reason"] == "network_error"
        if mutation is not None:
            mutation.cancel()
            await turn()
            assert not mutation.done()
        socket.allow_ping_cleanup.set()
        await socket.closing.wait()
        assert socket.ping_finished.is_set()
        assert not socket.closed.is_set()
        socket.allow_close.set()
        if mutation is not None:
            with pytest.raises(asyncio.CancelledError):
                await mutation
        await socket.closed.wait()
        if ending == "withdrawal":
            assert rows(monitor) == []
            assert monitor.snapshot("desk")["connections"] == 0
        else:
            fresh = await factory.ready()
            assert fresh is not socket
            assert row(monitor)["touch"] is None


@pytest.mark.asyncio
async def test_hyperliquid_send_failure_is_counted_when_retirement_races_delivery(
    monkeypatch,
):
    btc = instrument(venue="hyperliquid")
    timer = HeartbeatTimer()
    async with running() as (monitor, factory, _):
        monkeypatch.setattr(monitor, "_heartbeat_pause", timer.pause)
        await monitor.replace("desk", (btc,))
        for _ in range(3):
            socket = await factory.ready()
            deadline = await timer.ready()
            await socket.fault(None)
            assert deadline.cancelled()
        socket = await factory.ready()
        deadline = await timer.ready()
        socket.allow_ping.clear()
        socket.allow_close.clear()
        socket.ping_error = OSError("private-ping-delivery-race")
        deadline.set_result(None)
        await socket.pinging.wait()
        await timer.ready()
        # Wake the real send error, then retire before its completion callback
        # gets a turn. The last allowed failed epoch must not be forgiven.
        socket.allow_ping.set()
        replacement = asyncio.create_task(
            monitor.replace("peer", (instrument("ETH", venue="hyperliquid"),))
        )
        await socket.closing.wait()
        assert not replacement.done()
        socket.allow_close.set()
        await replacement
        for owner in ("desk", "peer"):
            assert row(monitor, owner)["state"] == "unavailable"
            assert row(monitor, owner)["reason"] == "retry_exhausted:network_error"
            assert row(monitor, owner)["touch"] is None
        assert monitor.snapshot("desk")["attempts"] == 4
        assert monitor.snapshot("desk")["connections"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("replace_during_join", [False, True])
async def test_hyperliquid_concurrent_ping_refusal_dominates_receive_failure(
    monkeypatch, replace_during_join
):
    btc = instrument(venue="hyperliquid")
    timer = HeartbeatTimer()
    async with running() as (monitor, factory, _):
        monkeypatch.setattr(monitor, "_heartbeat_pause", timer.pause)
        await monitor.replace("desk", (btc,))
        await monitor.replace("peer", (btc,))
        socket = await factory.ready()
        deadline = await timer.ready()
        socket.allow_ping.clear()
        socket.allow_ping_cleanup.clear()
        socket.ping_cancel_error = PublicTransportError("blocked", status=403)
        deadline.set_result(None)
        await socket.pinging.wait()
        await timer.ready()
        socket.incoming.put_nowait((OSError("private-receive-failure"), None))
        await socket.ping_cancelled.wait()
        assert row(monitor)["reason"] == "network_error"
        replacement = None
        if replace_during_join:
            replacement = asyncio.create_task(
                monitor.replace("peer", (btc, instrument("ETH", venue="hyperliquid")))
            )
            await turn()
            assert not replacement.done()
        socket.allow_ping_cleanup.set()
        await socket.closed.wait()
        if replacement is not None:
            await replacement
        for owner in ("desk", "peer"):
            assert all(
                item["state"] == "blocked"
                and item["reason"] == "blocked"
                and item["touch"] is None
                for item in rows(monitor, owner)
            )
        await monitor.release("desk")
        await monitor.replace("peer", (btc, instrument("ETH", venue="hyperliquid")))
        assert monitor.snapshot("peer")["attempts"] == 1
        assert all(item["state"] == "blocked" for item in rows(monitor, "peer"))


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [None, OSError("authored-private-failure"), "{"])
async def test_fault_invalidates_before_close_and_reconnect_resets_sequence(fault):
    btc = instrument(venue="binance-us")
    async with running() as (monitor, factory, _):
        await monitor.replace("desk", (btc,))
        old = await factory.ready()
        await old.publish(binance(btc, 900))
        epoch = row(monitor)["epoch"]
        old.allow_close.clear()
        await old.fault(fault)
        failed = row(monitor)
        assert failed["state"] == "recovering"
        assert failed["touch"] is failed["context"] is None
        assert "authored-private-failure" not in json.dumps(failed)
        assert not old.closed.is_set()
        assert monitor.snapshot("desk")["attempts"] == 1
        old.allow_close.set()
        fresh = await factory.ready()
        assert row(monitor)["touch"] is None
        assert row(monitor)["epoch"] > epoch
        await fresh.publish(binance(btc, 1, bid="99.00"))
        restored = row(monitor)
        assert restored["state"] == "current"
        assert restored["touch"]["bid"] == "99.00"
        assert "last" not in restored["touch"]
        assert monitor.snapshot("desk")["attempts"] == 2


@pytest.mark.asyncio
async def test_recovered_touches_end_a_failure_streak_but_heartbeats_do_not():
    btc, eth = instrument(), instrument("ETH")
    async with running(stale_ns=5_000_000_000) as (monitor, factory, clock):
        await monitor.replace("desk", (btc, eth))
        for _ in range(3):
            socket = await factory.ready()
            await socket.fault(None)
        recovered = await factory.ready()
        await recovered.publish(kraken(eth))
        for i in range(16):
            await recovered.publish(kraken(btc, bid=f"100.{i:02d}"))
            clock.now += 4_000_000_000
        active, quiet = rows(monitor)
        assert active["state"] == "current"
        assert quiet["state"] == "stale" and quiet["touch"] is None
        await recovered.fault(None)
        for _ in range(3):
            socket = await factory.ready()
            await socket.publish(kraken(btc))
            clock.now += 61_000_000_000
            await socket.publish({"channel": "heartbeat"})
            await socket.fault(OSError("private-error"))
        failed = rows(monitor)[0]
        assert monitor.snapshot("desk")["attempts"] == 7
        assert failed["state"] == "unavailable"
        assert failed["reason"] == "retry_exhausted:network_error"
        assert failed["touch"] is None


@pytest.mark.asyncio
async def test_unusable_absolute_ticker_withdraws_only_its_batch_until_next_quote():
    btc, eth, sol = (
        instrument(name, venue="coinbase") for name in ("BTC", "ETH", "SOL")
    )

    async with running() as (monitor, factory, clock):
        await monitor.replace("desk", (btc, eth, sol))
        socket = await factory.ready()
        await socket.publish(coinbase(0, btc, eth, sol))
        epoch = rows(monitor)[0]["epoch"]
        clock.now += 10
        invalid = coinbase(1, btc, eth)
        invalid["events"][0]["tickers"][1]["best_bid"] = "103"
        await socket.publish(invalid)
        await socket.publish(coinbase(1, btc, eth))
        first, second, third = rows(monitor)
        assert first["touch"] is second["touch"] is None
        assert first["state"] == second["state"] == "waiting"
        assert third["state"] == "current" and third["touch"]["age_ns"] == "10"
        await socket.publish(coinbase(2, eth))
        assert rows(monitor)[0]["touch"] is None
        assert rows(monitor)[1]["touch"]["bid"] == "100"
        assert rows(monitor)[1]["epoch"] == epoch
        assert monitor.snapshot("desk")["attempts"] == 1
        # An ordinal gap is not a replaceable observation; it fences the socket.
        socket.allow_close.clear()
        await socket.fault(coinbase(4, btc))
        assert all(
            item["state"] == "recovering" and item["touch"] is None
            for item in rows(monitor)
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("venue", "symbols"),
    [
        ("coinbase", ("BTC",)),
        ("coinbase", ("BTC", "ETH")),
        ("hyperliquid", ("BTC",)),
    ],
)
@pytest.mark.parametrize("sustained_recovery", [False, True])
async def test_withdrawal_breaks_health_until_new_sustained_native_touches(
    venue, symbols, sustained_recovery
):
    members = tuple(instrument(symbol, venue=venue) for symbol in symbols)

    def touch(sequence):
        if venue == "coinbase":
            return coinbase(sequence, *members)
        return hyperliquid_bbo(sequence)

    async with running(stale_ns=5_000_000_000) as (monitor, factory, clock):
        await monitor.replace("desk", members)
        await monitor.replace("peer", members)
        for _ in range(3):
            socket = await factory.ready()
            await socket.fault(None)
        socket = await factory.ready()
        epoch = rows(monitor)[0]["epoch"]
        start = clock.now
        for sequence in range(15):
            clock.now = start + sequence * 4_000_000_000
            await socket.publish(touch(sequence))
        clock.now = start + 59_000_000_000
        withdrawal = touch(15)
        if venue == "coinbase":
            withdrawal["events"][0]["tickers"][-1]["best_bid"] = "103"
        else:
            withdrawal["data"]["bbo"] = [None, None]
        await socket.publish(withdrawal)
        for owner in ("desk", "peer"):
            assert all(
                item["state"] == "waiting" and item["touch"] is None
                for item in rows(monitor, owner)
            )
        clock.now = start + 60_000_000_000
        # Replaying a withdrawn ordinal cannot restore it or count as health.
        await socket.publish(touch(15) if venue == "coinbase" else withdrawal)
        if venue == "coinbase":
            await socket.publish(
                {"channel": "heartbeats", "sequence_num": 16, "events": []}
            )
        else:
            await socket.publish(
                {
                    "channel": "activeAssetCtx",
                    "data": {
                        "coin": members[0].native_symbol,
                        "ctx": {"markPx": "101.00"},
                    },
                }
            )
            assert rows(monitor)[0]["context"]["mark"] == "101.00"
        assert all(item["touch"] is None for item in rows(monitor))
        await socket.publish(touch(17))
        for owner in ("desk", "peer"):
            assert all(
                item["state"] == "current"
                and item["touch"]["age_ns"] == "0"
                and item["epoch"] == epoch
                for item in rows(monitor, owner)
            )
        if sustained_recovery:
            for sequence in range(18, 33):
                clock.now += 4_000_000_000
                await socket.publish(touch(sequence))
        socket.allow_close.clear()
        await socket.fault(OSError("authored-outage"))
        expected = "recovering" if sustained_recovery else "unavailable"
        assert all(
            item["state"] == expected and item["touch"] is None
            for item in rows(monitor)
        )
        assert monitor.snapshot("desk")["attempts"] == 4
        assert not socket.closed.is_set()
        socket.allow_close.set()
        if sustained_recovery:
            for _ in range(3):
                socket = await factory.ready()
                await socket.fault(OSError("authored-outage"))
        for owner in ("desk", "peer"):
            snapshot = monitor.snapshot(owner)
            assert snapshot["attempts"] == (7 if sustained_recovery else 4)
            assert all(
                item["state"] == "unavailable"
                and item["reason"] == "retry_exhausted:network_error"
                and item["touch"] is item["context"] is None
                for item in snapshot["rows"]
            )
        await monitor.release("desk")
        await monitor.replace("peer", members[:1])
        assert monitor.snapshot("peer")["attempts"] == (7 if sustained_recovery else 4)
        assert rows(monitor, "peer")[0]["state"] == "unavailable"


@pytest.mark.asyncio
async def test_shared_scope_replacement_cannot_erase_fault_during_socket_cleanup():
    btc, eth = instrument(), instrument("ETH")
    async with running() as (monitor, factory, _):
        await monitor.replace("desk", (btc,))
        for _ in range(2):
            socket = await factory.ready()
            await socket.fault(None)
        socket = await factory.ready()
        await socket.publish(kraken(btc))
        socket.allow_close.clear()
        await socket.fault(OSError("authored-outage"))
        replacement = asyncio.create_task(monitor.replace("peer", (eth,)))
        try:
            await turn()
            assert not replacement.done()
            assert row(monitor)["touch"] is None
            socket.allow_close.set()
            await replacement
            latest = await factory.ready()
            await latest.publish(kraken(btc, eth))
            assert row(monitor)["state"] == row(monitor, "peer")["state"] == "current"
            latest.allow_close.clear()
            await latest.fault(None)
            for owner in ("desk", "peer"):
                assert row(monitor, owner)["state"] == "unavailable"
                assert row(monitor, owner)["reason"] == (
                    "retry_exhausted:connection_closed"
                )
                assert row(monitor, owner)["touch"] is None
                assert monitor.snapshot(owner)["attempts"] == 4
        finally:
            socket.allow_close.set()
            await asyncio.gather(replacement, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("binary", [False, True])
async def test_oversized_utf8_payload_invalidates_without_exposing_new_values(binary):
    btc = instrument()
    async with running() as (monitor, factory, _):
        await monitor.replace("desk", (btc,))
        socket = await factory.ready()
        await socket.publish(kraken(btc))
        oversized = json.dumps(
            {**kraken(btc, bid="1.00"), "padding": "é" * 600_000},
            ensure_ascii=False,
        )
        assert len(oversized) < 1_048_576 < len(oversized.encode("utf-8"))
        socket.allow_close.clear()
        await socket.fault(oversized.encode("utf-8") if binary else oversized)
        assert row(monitor)["state"] == "recovering"
        assert row(monitor)["touch"] is None
        assert "padding" not in json.dumps(monitor.snapshot("desk"))
        assert not socket.closed.is_set()
        socket.allow_close.set()
        fresh = await factory.ready()
        await fresh.publish(kraken(btc, bid="99.00"))
        assert row(monitor)["state"] == "current"
        assert row(monitor)["touch"]["bid"] == "99.00"


@pytest.mark.asyncio
async def test_duplicate_updates_do_not_refresh_age_or_double_count_shared_ingress():
    btc = instrument(venue="binance-us")
    async with running() as (monitor, factory, clock):
        await monitor.replace("desk", (btc,))
        socket = await factory.ready()
        await monitor.replace("peer", (btc,))
        first = json.dumps(binance(btc, 7), separators=(",", ":")).encode()
        await socket.publish(first)
        clock.now = 1_100
        duplicate = json.dumps(binance(btc, 7, bid="1.00"), separators=(",", ":"))
        await socket.publish(duplicate)
        assert row(monitor)["state"] == "stale"
        assert row(monitor, "peer")["touch"] is None
        latest = json.dumps(binance(btc, 90, bid="99.00"), separators=(",", ":"))
        await socket.publish(latest)
        for owner in ("desk", "peer"):
            snapshot = monitor.snapshot(owner)
            assert snapshot["rows"][0]["touch"]["bid"] == "99.00"
            assert snapshot["rows"][0]["touch"]["age_ns"] == "0"
            assert snapshot["messages"] == 3
            assert snapshot["payload_bytes"] == (
                len(first) + len(duplicate.encode()) + len(latest.encode())
            )
            assert snapshot["connections"] == snapshot["subscriptions"] == 1


@pytest.mark.asyncio
async def test_unowned_member_rejects_entire_message_without_partial_publication():
    btc, unowned = instrument(), instrument("PRIVATE")
    async with running() as (monitor, factory, _):
        await monitor.replace("desk", (btc,))
        socket = await factory.ready()
        await socket.publish(kraken(btc))
        socket.allow_close.clear()
        await socket.fault(kraken(btc, unowned, bid="1.00"))
        failed = monitor.snapshot("desk")
        assert [r["instrument_id"] for r in failed["rows"]] == [btc.instrument_id]
        assert failed["rows"][0]["touch"] is None
        assert failed["rows"][0]["state"] == "recovering"
        assert "PRIVATE" not in json.dumps(failed)
        assert rows(monitor, "stranger") == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "state"),
    [
        (401, "blocked"),
        (403, "blocked"),
        (451, "blocked"),
        (404, "unavailable"),
        (410, "unavailable"),
        (429, "blocked"),
    ],
)
async def test_remote_denial_is_sanitized_and_parked_across_shared_owners(
    status, state
):
    btc = instrument()
    async with running() as (monitor, factory, _):
        refused = factory.plan()
        refused.allow_enter.clear()
        refused.enter_error = InvalidStatus(
            Response(status, "authored-private-status", Headers(), b"private-body")
        )
        await monitor.replace("desk", (btc,))
        await refused.entered.wait()
        assert row(monitor)["state"] == "connecting"
        refused.allow_enter.set()
        await turn()
        denied = row(monitor)
        assert denied["state"] == state
        assert denied["touch"] is denied["context"] is None
        assert denied["reason"]
        assert "private" not in json.dumps(denied)
        await monitor.replace("desk", (btc,))
        await monitor.replace("peer", (btc,))
        await turn()
        assert row(monitor, "peer")["state"] == state
        assert monitor.snapshot("desk")["attempts"] == 1
        await monitor.release("desk")
        assert row(monitor, "peer")["state"] == state
        await monitor.release("peer")
        assert monitor.snapshot("peer")["connections"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("venue", ["kraken", "coinbase"])
async def test_protocol_refusal_removes_current_touch_before_close_and_parks(venue):
    btc, eth = (instrument(symbol, venue=venue) for symbol in ("BTC", "ETH"))
    async with running() as (monitor, factory, _):
        await monitor.replace("desk", (btc,))
        socket = await factory.ready()
        await socket.publish(coinbase(0, btc) if venue == "coinbase" else kraken(btc))
        socket.allow_close.clear()
        await socket.fault(
            {
                "method": "subscribe",
                "success": False,
                "sequence_num": 0,
                "error": "authored-private-provider-refusal",
            }
        )
        denied = row(monitor)
        assert denied["state"] == "blocked"
        assert denied["touch"] is None
        assert "authored-private-provider-refusal" not in json.dumps(denied)
        socket.allow_close.set()
        await socket.closed.wait()
        await monitor.replace("peer", (btc, eth))
        assert all(item["state"] == "blocked" for item in rows(monitor, "peer"))
        await monitor.release("desk")
        await monitor.replace("peer", (eth,))
        assert row(monitor, "peer")["state"] == "blocked"
        assert monitor.snapshot("peer")["attempts"] == 1
        await monitor.release("peer")
        await monitor.replace("desk", (btc,))
        fresh = await factory.ready()
        await fresh.publish(coinbase(0, btc) if venue == "coinbase" else kraken(btc))
        assert row(monitor)["state"] == "current"
        assert monitor.snapshot("desk")["attempts"] == 2


@pytest.mark.asyncio
async def test_invalid_membership_and_metadata_collision_leave_previous_scope_intact():
    btc, eth = instrument(), instrument("ETH")
    async with running() as (monitor, factory, _):
        await monitor.replace("desk", (btc,))
        socket = await factory.ready()
        await socket.publish(kraken(btc))
        original = monitor.snapshot("desk")
        invalid = (
            (btc, btc),
            (btc, replace(eth, status="unavailable")),
            (btc, replace(eth, data_access="blocked")),
            (btc, replace(eth, api_family="unrecognized")),
            (btc, replace(eth, native_symbol=btc.native_symbol)),
        )
        for proposed in invalid:
            with pytest.raises(ValueError):
                await monitor.replace("desk", proposed)
            assert monitor.snapshot("desk") == original
        for changed in (
            replace(btc, metadata_version="authored-v2"),
            replace(btc, tick_size=Decimal("1")),
        ):
            with pytest.raises(ValueError):
                await monitor.replace("peer", (changed,))
            assert rows(monitor, "peer") == []
            assert monitor.snapshot("desk") == original
        with pytest.raises(ValueError):
            await monitor.replace("", (eth,))
        assert monitor.snapshot("desk") == original
        await monitor.release("desk")
        updated = replace(btc, metadata_version="authored-v2")
        await monitor.replace("peer", (updated,))
        fresh = await factory.ready()
        assert row(monitor, "peer")["metadata_version"] == "authored-v2"
        assert row(monitor, "peer")["touch"] is None
        await fresh.publish(kraken(updated))
        assert row(monitor, "peer")["state"] == "current"


@pytest.mark.asyncio
async def test_owner_and_watch_capacity_reject_atomically_and_release_restores_room():
    instruments = tuple(instrument(f"ASSET{index}") for index in range(65))
    async with running() as (monitor, factory, _):
        await monitor.replace("desk", instruments[:48])
        first = await factory.ready()
        await first.publish(kraken(*instruments[:48]))
        assert monitor.snapshot("desk")["limit"] == 48
        assert monitor.snapshot("desk")["stale_ns"] == "100"
        original = monitor.snapshot("desk")
        with pytest.raises(ValueError):
            await monitor.replace("desk", instruments[:49])
        assert monitor.snapshot("desk") == original
        await monitor.replace("peer", instruments[48:64])
        multiplexed = await factory.ready()
        await multiplexed.publish(kraken(*instruments[:64]))
        await monitor.replace("third", instruments[:1])
        await monitor.replace("fourth", instruments[1:2])
        full = monitor.snapshot("desk")
        assert full["subscriptions"] == 64
        assert full["connections"] == 1
        with pytest.raises(ValueError):
            await monitor.replace("peer", instruments[48:65])
        with pytest.raises(ValueError):
            await monitor.replace("fifth", instruments[:1])
        assert monitor.snapshot("desk") == full
        assert len(rows(monitor, "peer")) == 16
        assert rows(monitor, "fifth") == []
        await monitor.release("fourth")
        await monitor.replace("fifth", instruments[1:2])
        assert row(monitor, "fifth")["state"] == "current"
        assert monitor.snapshot("desk")["attempts"] == full["attempts"]
        await monitor.replace("peer", instruments[49:65])
        replacement = await factory.ready()
        await replacement.publish(kraken(*instruments[:48], *instruments[49:65]))
        assert monitor.snapshot("desk")["subscriptions"] == 64
        assert [r["instrument_id"] for r in rows(monitor, "peer")] == [
            item.instrument_id for item in instruments[49:65]
        ]
        assert all(r["state"] == "current" for r in rows(monitor, "peer"))
        await monitor.close()
        await monitor.close()
        assert all(socket.closed.is_set() for socket in factory.sockets)
        for owner in ("desk", "peer", "third", "fourth", "fifth"):
            snapshot = monitor.snapshot(owner)
            assert snapshot["rows"] == []
            assert snapshot["connections"] == snapshot["subscriptions"] == 0
        with pytest.raises(RuntimeError):
            await monitor.replace("desk", instruments[:1])
