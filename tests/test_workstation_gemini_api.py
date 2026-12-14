"""The opt-in Gemini picker crosses the real display ASGI boundary with authored metadata."""

import asyncio
from contextlib import asynccontextmanager
import socket

import httpx
import pytest

from src.workstation.api import create_app
from src.workstation.display_profile import DISPLAY_VENUES, DisplayProfile
from src.workstation.runtime import TerminalRuntime
from src.workstation.transport import PublicTransportError
from test_workstation_gemini_profile import GeminiAuthoredMarkets
from tools.display_fixture import AuthoredMarkets


BTC = "gemini:ws-v1:spot:BTCUSD"
ETH = "gemini:ws-v1:spot:ETHUSD"


def gemini_fixture_profile():
    """Independent localhost Gemini native frames and explicit authored listings."""
    return DisplayProfile(("gemini",), BTC, fixture=GeminiAuthoredMarkets())


@pytest.fixture(autouse=True)
def local_network_only(monkeypatch):
    attempts = []
    connect = socket.socket.connect
    connect_ex = socket.socket.connect_ex
    getaddrinfo = socket.getaddrinfo

    def admit(host):
        if host != "127.0.0.1":
            attempts.append(host)
            raise AssertionError("Gemini API tests allow numeric loopback only")

    def local_connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            admit(address[0])
        return connect(sock, address)

    def local_connect_ex(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            admit(address[0])
        return connect_ex(sock, address)

    def local_getaddrinfo(host, *args, **kwargs):
        admit(host)
        return getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", local_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", local_connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", local_getaddrinfo)
    monkeypatch.setenv("WEB_CONCURRENCY", "1")
    monkeypatch.setenv("UVICORN_WORKERS", "1")
    yield
    assert attempts == []


@asynccontextmanager
async def display_client(profile=None):
    profile = gemini_fixture_profile() if profile is None else profile
    runtime = TerminalRuntime(display=profile)
    app = create_app(runtime)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8026"
        ) as client:
            yield profile, runtime, client
    assert profile.registry.snapshot() == ()
    assert profile.transport.status()["connections"] == 0


async def live_session(client):
    response = await client.post("/api/v1/sessions", json={"mode": "live"})
    assert response.status_code == 201, response.text
    return response.json()


def product_action(frame, symbol="ETHUSD"):
    return {
        "session_id": frame["session_id"],
        "generation": frame["generation"],
        "symbol": symbol,
    }


async def live_catalog(client):
    response = await client.get("/api/v1/instruments?source_id=live")
    assert response.status_code == 200, response.text
    return response, {
        item["instrument_id"]: item for item in response.json()["instruments"]
    }


@pytest.mark.asyncio
async def test_gemini_discovery_lists_without_acquisition_and_explicit_post_appends():
    async with display_client() as (profile, runtime, client):
        original, rows = await live_catalog(client)
        assert BTC in rows and ETH not in rows
        assert profile.transport.status()["http_requests"] == 0
        discovery = await client.get("/api/v1/discovery")
        assert discovery.status_code == 200
        assert discovery.json()["gemini_symbols"] == list(profile.gemini_symbols)
        assert {"BTCUSD", "ETHUSD"} <= set(discovery.json()["gemini_symbols"])
        assert ETH not in (await live_catalog(client))[1]
        assert profile.transport.status()["attempts"] == 0
        assert profile.transport.status()["http_requests"] == 0

        frame = await live_session(client)
        assert frame["selection"]["instrument_id"] == BTC
        async with asyncio.timeout(4):
            while True:
                response = await client.get("/api/v1/sessions/" + frame["session_id"])
                assert response.status_code == 200
                frame = response.json()
                quote = next(
                    (
                        row
                        for row in frame["monitor"]["rows"]
                        if row["instrument_id"] == BTC
                    ),
                    None,
                )
                if (
                    frame["book"] is not None
                    and frame["book"]["quality"]["integrity"] == "valid"
                    and any(
                        row["instrument_id"] == BTC
                        and row["book"]["eligible"]
                        and row["trades"]["eligible"]
                        for row in frame["market_readiness"]
                    )
                    and quote is not None
                    and quote["state"] == "current"
                    and quote["touch"] is not None
                    and quote["touch"]["bid"] is not None
                    and quote["touch"]["ask"] is not None
                ):
                    break
                await asyncio.sleep(0.01)
        tape = await client.post(
            "/api/v1/market-data",
            json={
                "session_id": frame["session_id"],
                "generation": frame["generation"],
            },
        )
        assert tape.status_code == 200, tape.text
        assert tape.json()["trades"]
        assert ETH not in (await live_catalog(client))[1]
        before_scope = {
            (str(item.key.instrument_id), item.key.channel)
            for item in profile.registry.snapshot()
        }
        assert (ETH, "book") not in before_scope
        assert (ETH, "trades") not in before_scope
        accepted = await client.post(
            "/api/v1/display/gemini-product", json=product_action(frame)
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json() == {
            "venue": "gemini",
            "symbol": "ETHUSD",
            "status": "active",
        }
        updated, rows = await live_catalog(client)
        assert ETH in rows
        assert rows[ETH]["metadata_status"] == "verified"
        assert updated.headers["etag"] != original.headers["etag"]
        assert (await client.get("/api/v1/sources")).status_code == 200
        assert {
            (str(item.key.instrument_id), item.key.channel)
            for item in profile.registry.snapshot()
        } == before_scope
        assert (
            runtime.source_instruments["live"]
            == profile.registry.catalog.instruments.list()
        )
        later = await live_session(client)
        assert ETH not in {row["instrument_id"] for row in later["monitor"]["rows"]}
        assert ETH not in {
            str(item.key.instrument_id) for item in profile.registry.snapshot()
        }


@pytest.mark.asyncio
async def test_verified_eth_selection_uses_its_own_venue_candles_not_primary_btc():
    async with display_client() as (profile, _runtime, client):
        frame = await live_session(client)
        btc = await client.post(
            "/api/v1/candles",
            json={
                "session_id": frame["session_id"],
                "generation": frame["generation"],
                "source": "venue_ohlcv",
                "interval": "1m",
                "limit": 3,
            },
        )
        assert btc.status_code == 200, btc.text
        btc = btc.json()
        assert btc["status"] == "ready"
        assert btc["instrument_id"] == BTC
        assert btc["candles"]
        verified = await client.post(
            "/api/v1/display/gemini-product", json=product_action(frame)
        )
        assert verified.status_code == 200, verified.text
        selected = await client.post(
            "/api/v1/subscriptions",
            json={
                "session_id": frame["session_id"],
                "generation": frame["generation"],
                "instrument_id": ETH,
            },
        )
        assert selected.status_code == 200, selected.text
        selected = selected.json()
        assert selected["selection"]["instrument_id"] == ETH
        assert selected["selection"]["metadata_status"] == "verified"
        assert selected["generation"] != frame["generation"]
        candle = await client.post(
            "/api/v1/candles",
            json={
                "session_id": selected["session_id"],
                "generation": selected["generation"],
                "source": "venue_ohlcv",
                "interval": "1m",
                "limit": 3,
            },
        )
        assert candle.status_code == 200, candle.text
        eth = candle.json()
        assert eth["status"] == "ready"
        assert eth["source"] == "venue_ohlcv"
        assert eth["venue"] == "gemini"
        assert eth["instrument_id"] == ETH
        assert eth["series_key"] != btc["series_key"]
        assert eth["candles"]
        assert {(bar["start_ns"], bar["close"]) for bar in eth["candles"]}.isdisjoint(
            (bar["start_ns"], bar["close"]) for bar in btc["candles"]
        )
        assert profile.transport.status()["http_requests"] == 0


@pytest.mark.asyncio
async def test_gemini_product_requires_current_live_owner_and_exact_unverified_symbol():
    async with display_client() as (profile, _runtime, client):
        frame = await live_session(client)
        original, rows = await live_catalog(client)
        assert ETH not in rows
        for payload, status in (
            (product_action(frame, "NOTLISTED"), 422),
            (product_action(frame, "ethusd"), 422),
            (product_action(frame, "BTCUSD"), 422),
            ({**product_action(frame), "generation": "0"}, 409),
            ({**product_action(frame), "session_id": "0" * 32}, 404),
            ({**product_action(frame), "extra": "forbidden"}, 422),
        ):
            response = await client.post("/api/v1/display/gemini-product", json=payload)
            assert response.status_code == status, response.text
            assert set(response.json()) == {"detail"}
            assert ETH not in (await live_catalog(client))[1]
        unchanged, _ = await live_catalog(client)
        assert unchanged.headers["etag"] == original.headers["etag"]
        assert profile.transport.status()["http_requests"] == 0
        wrong_method = await client.get("/api/v1/display/gemini-product")
        assert wrong_method.status_code == 403
        await client.delete("/api/v1/sessions/" + frame["session_id"])
        gone = await client.post(
            "/api/v1/display/gemini-product", json=product_action(frame)
        )
        assert gone.status_code == 404
        assert ETH not in (await live_catalog(client))[1]


@pytest.mark.asyncio
async def test_gemini_picker_is_absent_from_other_authorized_display_profiles():
    profile = DisplayProfile(
        DISPLAY_VENUES,
        "kraken:spot-v2:spot:BTC/USD",
        fixture=AuthoredMarkets(),
    )
    async with display_client(profile) as (_profile, _runtime, client):
        discovery = await client.get("/api/v1/discovery")
        assert discovery.status_code == 200
        assert "gemini_symbols" not in discovery.json()
        response = await client.post(
            "/api/v1/display/gemini-product",
            json={"session_id": "0" * 32, "generation": "1", "symbol": "ETHUSD"},
        )
        assert response.status_code == 404


@pytest.mark.asyncio
async def test_gemini_denial_during_verification_cannot_publish_unverified_metadata():
    async with display_client() as (profile, _runtime, client):
        frame = await live_session(client)
        second = await live_session(client)
        entered, release = asyncio.Event(), asyncio.Event()
        fixture = profile._fixture
        verify = fixture.verify_gemini_product

        async def delayed_verify(symbol):
            entered.set()
            await release.wait()
            return await verify(symbol)

        fixture.verify_gemini_product = delayed_verify
        original, rows = await live_catalog(client)
        assert ETH not in rows
        pending = asyncio.create_task(
            client.post("/api/v1/display/gemini-product", json=product_action(frame))
        )
        try:
            await asyncio.wait_for(entered.wait(), 3)
            busy = await asyncio.wait_for(
                client.post(
                    "/api/v1/display/gemini-product",
                    json=product_action(second),
                ),
                2,
            )
            assert busy.status_code == 409
            with pytest.raises(PublicTransportError):
                profile.transport._block("gemini")
        finally:
            release.set()
        denied = await pending
        assert denied.status_code == 403
        assert set(denied.json()) == {"detail"}
        updated, rows = await live_catalog(client)
        assert updated.headers["etag"] == original.headers["etag"]
        assert ETH not in rows
        assert ETH not in {
            str(item.instrument_id) for item in profile._eligible.values()
        }
        assert profile.transport.status()["http_requests"] == 0
