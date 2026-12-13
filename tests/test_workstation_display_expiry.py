"""Real display authority retirement over authored sockets, never provider I/O."""

import asyncio
from contextlib import asynccontextmanager
import socket

import httpx
import pytest

from src.workstation.api import create_app
from src.workstation.display_profile import DISPLAY_VENUES, DisplayProfile
from src.workstation.runtime import TerminalRuntime
from tools.display_fixture import AuthoredMarkets


PRIMARY = "kraken:spot-v2:spot:BTC/USD"
OTHER = "kraken:spot-v2:spot:ETH/USD"


@pytest.fixture(autouse=True)
def numeric_loopback_only(monkeypatch):
    """Record forbidden attempts even when a background collector catches them."""
    attempts = []
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_getaddrinfo = socket.getaddrinfo

    def check(host):
        if host != "127.0.0.1":
            attempts.append(host)
            raise AssertionError("expiry witness permits numeric IPv4 loopback only")

    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            check(address[0])
        return original_connect(sock, address)

    def connect_ex(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            check(address[0])
        return original_connect_ex(sock, address)

    def getaddrinfo(host, *args, **kwargs):
        check(host)
        return original_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    for name in ("WEB_CONCURRENCY", "UVICORN_WORKERS"):
        monkeypatch.setenv(name, "1")
    monkeypatch.delenv("LOB_INTELLIGENCE_ROOT", raising=False)
    yield
    assert attempts == []


@asynccontextmanager
async def _display(monkeypatch, markets=None):
    markets = AuthoredMarkets() if markets is None else markets
    profile = DisplayProfile(DISPLAY_VENUES, PRIMARY, fixture=markets)
    # Change only this injected transport's authority clock. Native feed ages,
    # owner clocks, event-loop deadlines and authored event times stay real.
    now = [0.0]
    monkeypatch.setattr(profile.transport, "_clock", lambda: now[0])
    runtime = TerminalRuntime(display=profile)
    app = create_app(runtime)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8026"
        ) as client:
            yield client, runtime, profile, markets, now
    assert runtime.closed
    assert profile.registry.snapshot() == ()
    assert profile.transport.status()["state"] in ("closed", "expired")
    assert profile.transport.status()["connections"] == 0
    assert not any(markets._sockets.values())


def _action(frame):
    return {key: frame[key] for key in ("session_id", "generation")}


async def _post(client, path, body):
    response = await client.post("/api/v1/" + path, json=body)
    assert response.status_code in (200, 201), response.text
    return response.json()


async def _frame(client, session_id):
    response = await client.get("/api/v1/sessions/" + session_id)
    assert response.status_code == 200, response.text
    return response.json()


async def _admitted(client):
    frame = await _post(
        client,
        "sessions",
        {"mode": "live", "source_id": "live", "instrument_id": PRIMARY},
    )
    async with asyncio.timeout(4):
        while True:
            frame = await _frame(client, frame["session_id"])
            rows = frame["monitor"]["rows"]
            if (
                frame["health"]["ready"]
                and frame["book"] is not None
                and frame["analytics"] is not None
                and rows
                and all(row["state"] == "current" and row["touch"] for row in rows)
                and any(
                    row["instrument_id"] == PRIMARY
                    and row["book"]["eligible"]
                    and row["trades"]["eligible"]
                    for row in frame["market_readiness"]
                )
            ):
                return frame


async def _terminate(profile, now, state):
    assert profile.transport.status()["state"] == "open"
    assert profile.transport.status()["connections"] > 0
    if state == "closed":
        await profile.transport.close()
    else:
        # The first admitted dial started at zero; crossing the actual budget
        # boundary invokes the production termination and socket cleanup path.
        now[0] = float(profile.transport.duration_seconds)
    status = profile.transport.status()
    assert status["state"] == state
    assert status["remaining_seconds"] == 0


async def _drained(profile, markets):
    async with asyncio.timeout(4):
        while True:
            status = profile.transport.status()
            if status["connections"] == status["opening"] == 0 and not any(
                markets._sockets.values()
            ):
                return status
            # Yield to close handshakes, never infer retirement from elapsed time.
            await asyncio.sleep(0)


def _withheld(frame, admitted, state):
    assert int(frame["frame_id"]) > int(admitted["frame_id"])
    assert _action(frame) == _action(admitted)
    assert frame["selection"] == admitted["selection"]
    assert frame["book"] is None
    assert frame["analytics"] is None
    assert not frame["health"]["ready"]
    assert "display_" + state in frame["health"]["reasons"]
    assert frame["budget"]["state"] == state
    assert frame["market_readiness"]
    for row in frame["market_readiness"]:
        for channel in ("book", "trades"):
            assert not row[channel]["eligible"]
            assert "display_" + state in row[channel]["reasons"]
    assert {row["instrument_id"] for row in frame["monitor"]["rows"]} == {
        row["instrument_id"] for row in admitted["monitor"]["rows"]
    }
    for row in frame["monitor"]["rows"]:
        assert row["state"] != "current"
        assert row["touch"] is None
        assert row["context"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ("expired", "closed"))
async def test_retired_authority_denies_retained_evidence_and_preserves_demo(
    monkeypatch, state
):
    async with _display(monkeypatch) as (client, runtime, profile, markets, now):
        admitted = await _admitted(client)
        action = _action(admitted)
        assert runtime.demo is None and runtime.demo_task is None
        assert not runtime.demo_ready.is_set()
        market = await _post(client, "market-data", action)
        assert any(
            not row["trade"]["is_subscription_history"] for row in market["trades"]
        )
        # Warm both independent sources before the cut: this must reject retained
        # observations and authored venue history, not just prevent a cold fetch.
        for source in ("session_trades", "venue_ohlcv"):
            candles = await _post(
                client,
                "candles",
                {**action, "source": source, "interval": "1m", "limit": 8},
            )
            assert candles["status"] == "ready"
            assert candles["candles"]
        for path in ("visualization", "ladder", "context"):
            await _post(client, path, action)
        await _post(client, "positioning", {**action, "interval": "1m"})
        healthy = await client.get("/health/ready")
        assert healthy.status_code == 200, healthy.text
        assert healthy.json()["ready"]
        owner = runtime.sessions[admitted["session_id"]]

        await _terminate(profile, now, state)
        # Query health before requesting any replacement frame: cached completed
        # native evidence cannot keep the service ready after authority ends.
        health = await client.get("/health/ready")
        assert health.status_code == 503, health.text
        assert not health.json()["ready"]
        assert any("display_" + state in reason for reason in health.json()["reasons"])
        _withheld(await _frame(client, admitted["session_id"]), admitted, state)
        budget = await _drained(profile, markets)
        assert budget["http_requests"] == 0

        denied = [
            (
                "sessions",
                {"mode": "live", "source_id": "live", "instrument_id": PRIMARY},
            ),
            ("subscriptions", {**action, "instrument_id": OTHER}),
            ("display/watch", {**action, "instrument_ids": [OTHER]}),
            (
                "comparisons",
                {**action, "instrument_id": OTHER, "enabled": True, "scope": "market"},
            ),
            *(
                (path, action)
                for path in ("market-data", "visualization", "ladder", "context")
            ),
            ("positioning", {**action, "interval": "1m"}),
            *(
                ("candles", {**action, "source": source, "interval": "1m", "limit": 8})
                for source in ("session_trades", "venue_ohlcv")
            ),
        ]
        for path, body in denied:
            response = await client.post("/api/v1/" + path, json=body)
            assert response.status_code == 403, (path, response.text)
            assert response.json() == {"detail": "display operation not allowed"}
            assert "no-store" in response.headers["cache-control"].lower()
        assert set(runtime.sessions) == {admitted["session_id"]}
        _withheld(await _frame(client, admitted["session_id"]), admitted, state)
        for path in ("/api/v1/sources", "/api/v1/instruments", "/api/v1/sessions"):
            response = await client.get(path)
            assert response.status_code == 200, response.text
        assert (await client.get("/health/live")).json() == {"live": True}

        response = await client.delete("/api/v1/sessions/" + admitted["session_id"])
        assert response.status_code == 200 and response.json() == {"closed": True}
        assert owner.closed
        assert owner.visuals is None and not owner.trade_history.trades
        assert profile.registry.snapshot() == ()
        assert profile.monitor.snapshot(admitted["session_id"])["rows"] == []
        assert runtime.demo is None and runtime.demo_task is None
        missing = await client.get("/api/v1/sessions/" + admitted["session_id"])
        assert missing.status_code == 404

        demo = await _post(
            client, "sessions", {"mode": "demo", "source_id": runtime.demo_id}
        )
        assert runtime.demo is not None and runtime.demo_ready.is_set()
        assert demo["source"]["mode"] == "demo"
        assert demo["source"]["display_only"]
        assert demo["book"] is not None and demo["health"]["ready"]
        healthy = await client.get("/health/ready")
        assert healthy.status_code == 200 and healthy.json()["ready"]
        demo_owner = runtime.sessions[demo["session_id"]]
        assert demo_owner.reader is runtime.demo and demo_owner.replay is not None
        await _post(client, "market-data", _action(demo))
        await _post(
            client,
            "candles",
            {**_action(demo), "source": "session_trades", "interval": "1m", "limit": 8},
        )
        response = await client.delete("/api/v1/sessions/" + demo["session_id"])
        assert response.status_code == 200
        assert demo_owner.closed and demo_owner.play_task is None
        assert demo_owner.visuals is None and not demo_owner.trade_history.trades
        assert runtime.sessions == {}
        assert profile.registry.snapshot() == ()
        assert profile.transport.status() == budget
        assert not any(markets._sockets.values())


class _HeldCandles(AuthoredMarkets):
    def __init__(self):
        super().__init__()
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def candles(self, instrument, interval, limit=300, *, before_ns=None):
        result = await super().candles(instrument, interval, limit, before_ns=before_ns)
        self.entered.set()
        await self.release.wait()
        return result


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ("expired", "closed"))
async def test_venue_candle_response_cannot_cross_authority_retirement(
    monkeypatch, state
):
    markets = _HeldCandles()
    async with _display(monkeypatch, markets) as (client, _, profile, _, now):
        admitted = await _admitted(client)
        request = asyncio.create_task(
            client.post(
                "/api/v1/candles",
                json={
                    **_action(admitted),
                    "source": "venue_ohlcv",
                    "interval": "1m",
                    "limit": 8,
                },
            )
        )
        try:
            async with asyncio.timeout(4):
                await markets.entered.wait()
                await _terminate(profile, now, state)
                markets.release.set()
                response = await request
            assert response.status_code == 403, response.text
            assert response.json() == {"detail": "display operation not allowed"}
            assert "no-store" in response.headers["cache-control"].lower()
            _withheld(await _frame(client, admitted["session_id"]), admitted, state)
            budget = await _drained(profile, markets)
            assert budget["http_requests"] == 0
        finally:
            markets.release.set()
            if not request.done():
                request.cancel()
            await asyncio.gather(request, return_exceptions=True)
