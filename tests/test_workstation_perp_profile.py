"""Test-only authored CDE and Hyperliquid display, never a public market fixture."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import socket
import time

import httpx
import pytest
import uvicorn

from src.workstation.adapters.coinbase import CoinbaseAdapter
from src.workstation.api import create_app
from src.workstation.cli import _display_profile, parser
from src.workstation.display_profile import DisplayProfile
from src.workstation.runtime import TerminalRuntime
from tools.display_fixture import AuthoredMarkets, LABEL


BIP = "coinbase:advanced-cde:perpetual:BIP-20DEC30-CDE"
HL = "hyperliquid:info:perpetual:BTC"


@pytest.fixture(autouse=True)
def numeric_loopback_only(monkeypatch):
    attempts = []
    connect = socket.socket.connect
    connect_ex = socket.socket.connect_ex
    getaddrinfo = socket.getaddrinfo

    def check(host):
        if host != "127.0.0.1":
            attempts.append(host)
            raise AssertionError("perp fixture permits only numeric loopback")

    def local_connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            check(address[0])
        return connect(sock, address)

    def local_connect_ex(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            check(address[0])
        return connect_ex(sock, address)

    def local_getaddrinfo(host, *args, **kwargs):
        check(host)
        return getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", local_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", local_connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", local_getaddrinfo)
    monkeypatch.setenv("WEB_CONCURRENCY", "1")
    monkeypatch.setenv("UVICORN_WORKERS", "1")
    yield
    assert not attempts


class PerpMarkets(AuthoredMarkets):
    """One explicitly authored Prime-example ID; not a claim of current listing."""

    def __init__(self):
        super().__init__()
        adapter = CoinbaseAdapter(include_us_perps=True)
        row = {
            "product_id": "BIP-20DEC30-CDE",
            "product_type": "FUTURE",
            "product_venue": "FCM",
            "status": "online",
            "base_currency_id": "BTC",
            "quote_currency_id": "USD",
            "price_increment": "5",
            "base_increment": "1",
            "future_product_details": {
                "contract_code": "BIP",
                "contract_root_unit": "BTC",
                "contract_size": "0.01",
                "contract_expiry_type": "PERPETUAL",
                "contract_expiry": "2089-12-30T16:00:00Z",
            },
        }
        snapshot = adapter._metadata_snapshot("a" * 64, [row], time.time_ns(), True)
        assert len(snapshot.instruments) == 1
        cde = snapshot.instruments[0]
        self._adapters["coinbase"] = adapter
        original = self._snapshots["coinbase"]
        self._snapshots["coinbase"] = replace(
            original,
            source=LABEL,
            payload_hash="authored-cde-plus-spot",
            instruments=(*original.instruments, cde),
        )
        self.instruments[str(cde.instrument_id)] = cde
        self._markets["coinbase"][cde.native_symbol] = cde
        self.coinbase_snapshot = self._snapshots["coinbase"]

    async def funding_reference(self, asset: str) -> bytes:
        if asset != "BTC":
            raise ValueError("authored funding fixture covers BTC only")
        return json.dumps(
            {
                "updatedAt": datetime.now(timezone.utc)
                .isoformat(timespec="seconds")
                .replace("+00:00", "Z"),
                "dataStatus": "ok",
                "rows": [
                    {
                        "asset": "BTC",
                        "exchanges": {
                            "Authored Venue": {
                                "rate1h": 0.00001,
                                "rawRate": 0.00008,
                                "intervalHours": 8,
                                "intervalSource": "reported",
                                "intervalAgeMs": None,
                            }
                        },
                    }
                ],
            },
            separators=(",", ":"),
        ).encode()


def perp_fixture_profile(*, perpfinder: bool = True) -> DisplayProfile:
    """Standalone opted-in loopback supplier for Uvicorn/UI tests; not --authored."""
    return DisplayProfile(
        ("coinbase", "hyperliquid"),
        HL,
        fixture=PerpMarkets(),
        coinbase_us_perps=True,
        perpfinder=perpfinder,
    )


@asynccontextmanager
async def perp_app(*, perpfinder=True):
    profile = perp_fixture_profile(perpfinder=perpfinder)
    runtime = TerminalRuntime(display=profile)
    app = create_app(runtime)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8026",
            trust_env=False,
        ) as client:
            yield profile, runtime, client


async def _create(client):
    response = await client.post(
        "/api/v1/sessions",
        json={"mode": "live", "source_id": "live", "instrument_id": HL},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _action(frame):
    return {"session_id": frame["session_id"], "generation": frame["generation"]}


def test_public_opt_ins_require_named_venue_and_never_extend_authored():
    def profile(*flags, venues=("coinbase", "hyperliquid")):
        args = ["display"]
        for venue in venues:
            args.extend(("--authorized-venue", venue))
        args.extend(
            (
                "--primary",
                HL
                if "hyperliquid" in venues
                else "coinbase:advanced-trade:spot:BTC-USD",
                "--confirm-personal-display",
                *flags,
            )
        )
        return _display_profile(parser().parse_args(args))

    baseline = profile()
    assert not baseline.coinbase_us_perps and not baseline.perpfinder
    assert baseline.transport.venues == ("coinbase", "hyperliquid")
    opted = profile("--coinbase-us-perps", "--perpfinder")
    assert opted.coinbase_us_perps and opted.perpfinder
    assert opted.transport.venues == ("coinbase", "hyperliquid")
    with pytest.raises(ValueError, match="--authorized-venue coinbase"):
        profile("--coinbase-us-perps", venues=("hyperliquid",))
    with pytest.raises(ValueError, match="--authorized-venue hyperliquid"):
        profile("--perpfinder", venues=("coinbase",))
    for flag in ("--coinbase-us-perps", "--perpfinder"):
        with pytest.raises(ValueError, match="authored"):
            _display_profile(parser().parse_args(("display", "--authored", flag)))
    with pytest.raises(ValueError, match="CDE"):
        DisplayProfile(("coinbase", "hyperliquid"), BIP, coinbase_us_perps=True)


@pytest.mark.asyncio
async def test_opted_catalog_is_quote_only_and_refresh_preserves_exact_lifecycle():
    async with perp_app() as (profile, runtime, client):
        assert profile.starter_ids[-1] == BIP
        assert profile.starter_ids.count(BIP) == 1
        assert profile.resolve((BIP,))[0].native_symbol == "BIP-20DEC30-CDE"
        assert profile.transport.status()["http_requests"] == 0
        response = await client.get("/api/v1/instruments?source_id=live")
        assert response.status_code == 200
        entries = {row["instrument_id"]: row for row in response.json()["instruments"]}
        assert BIP in entries and entries[BIP]["market_type"] == "perpetual"
        assert runtime.source("live")["perpfinder"] is True
        assert not any(
            row.instrument_id == BIP
            for row in runtime.source_instruments[runtime.demo_id]
        )
        for route in ("/api/v1/sources", "/api/v1/discovery"):
            assert (await client.get(route)).status_code == 200
        assert profile.transport.status()["http_requests"] == 0
        with pytest.raises(ValueError):
            profile.resolve(("coinbase:advanced-cde:perpetual:BIT-28JUL23-CDE",))
        markets = profile._fixture
        original = markets.coinbase_snapshot
        markets._snapshots["coinbase"] = replace(
            original,
            payload_hash="authored-removed-bip",
            instruments=tuple(
                row for row in original.instruments if row.instrument_id != BIP
            ),
        )
        result = await client.post(
            "/api/v1/display/listings", json={"venue": "coinbase"}
        )
        assert result.status_code == 200, result.text
        assert BIP not in profile.starter_ids
        with pytest.raises(ValueError):
            profile.resolve((BIP,))
        tombstone = profile.registry.catalog.instruments.get(BIP)
        assert tombstone.status == "unavailable"
        assert tombstone.metadata_version.startswith("display-unavailable:")
        assert profile.transport.status()["http_requests"] == 0


@pytest.mark.asyncio
async def test_expiry_and_replay_never_promote_cde_quotes_to_analytics(monkeypatch):
    profile = perp_fixture_profile()
    authority_now = [0.0]
    monkeypatch.setattr(profile.transport, "_clock", lambda: authority_now[0])
    runtime = TerminalRuntime(display=profile)
    app = create_app(runtime)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8026",
            trust_env=False,
        ) as client:
            frame = await _create(client)
            watch = await client.post(
                "/api/v1/display/watch",
                json={**_action(frame), "instrument_ids": [BIP]},
            )
            assert watch.status_code == 200, watch.text
            assert all(
                key.instrument_id != BIP
                for key in runtime.sessions[frame["session_id"]].live_keys
            )
            assert profile.transport.status()["state"] == "open"
            authority_now[0] = profile.transport.duration_seconds
            expired = await client.get(f"/api/v1/sessions/{frame['session_id']}")
            assert expired.status_code == 200
            body = expired.json()
            assert body["budget"]["state"] == "expired"
            assert body["book"] is None and body["analytics"] is None
            assert all(row["touch"] is None for row in body["monitor"]["rows"])
            assert not any(
                instrument.instrument_id == BIP
                for instrument in runtime.source_instruments[runtime.demo_id]
            )
            assert profile.transport.status()["http_requests"] == 0


@pytest.mark.asyncio
async def test_real_loopback_ui_and_native_cde_watch_without_analytical_ownership():
    profile = perp_fixture_profile()
    runtime = TerminalRuntime(display=profile)
    app = create_app(runtime)
    ready = asyncio.Event()

    class ReadyServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            ready.set()

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    port = listener.getsockname()[1]
    server = ReadyServer(
        uvicorn.Config(
            app, host="127.0.0.1", log_level="critical", lifespan="on", access_log=False
        )
    )
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(10):
            await ready.wait()
        assert server.started
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", trust_env=False
        ) as client:
            # Serve the real UI when an existing bundle is present; never build it here.
            if (
                Path(__file__).resolve().parents[1] / "frontend" / "dist" / "index.html"
            ).is_file():
                page = await client.get("/")
                assert page.status_code == 200 and "<html" in page.text.lower()
            frame = await _create(client)
            assert frame["selection"]["instrument_id"] == HL
            assert frame["source"]["perpfinder"] is True
            watch = await client.post(
                "/api/v1/display/watch",
                json={**_action(frame), "instrument_ids": [BIP, HL]},
            )
            assert watch.status_code == 200, watch.text
            async with asyncio.timeout(5):
                while True:
                    current = (
                        await client.get(f"/api/v1/sessions/{frame['session_id']}")
                    ).json()
                    rows = {
                        row["instrument_id"]: row for row in current["monitor"]["rows"]
                    }
                    if rows[BIP]["touch"] is not None:
                        break
                    await asyncio.sleep(0.05)
            assert current["selection"]["instrument_id"] == HL
            assert (
                current["book"] is None or current["book"]["key"]["instrument_id"] == HL
            )
            touch = rows[BIP]["touch"]
            assert touch["channel"] == "ticker"
            assert touch["bid"] and touch["ask"] and touch["mid"] and touch["spread"]
            assert "bid_size" not in touch and "ask_size" not in touch
            assert rows[BIP]["context"] is None
            assert all(
                key.instrument_id != BIP
                for key in runtime.sessions[frame["session_id"]].live_keys
            )
            for route, body in (
                ("/api/v1/subscriptions", {"instrument_id": BIP}),
                (
                    "/api/v1/comparisons",
                    {"instrument_id": BIP, "enabled": True, "scope": "market"},
                ),
                (
                    "/api/v1/comparisons",
                    {"instrument_id": BIP, "enabled": True, "scope": "context"},
                ),
                (
                    "/api/v1/candles",
                    {
                        "instrument_ids": [BIP],
                        "interval": "1m",
                        "source": "venue_ohlcv",
                    },
                ),
            ):
                denied = await client.post(route, json={**_action(frame), **body})
                assert denied.status_code == 422, denied.text
            denied_paper = await client.post(
                "/api/v1/paper/orders",
                json={
                    **_action(frame),
                    "instrument_id": BIP,
                    "side": "buy",
                    "quantity": "1",
                },
            )
            assert denied_paper.status_code == 403
            assert profile.transport.status()["http_requests"] == 0
            assert runtime.state_dir is None
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 10)
        listener.close()
    assert profile.transport.status()["connections"] == 0
