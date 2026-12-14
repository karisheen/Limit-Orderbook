"""Explicit listing refresh over authored metadata and loopback-only native owners."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from hashlib import sha256
import json
import socket
import time

import httpx
import pytest

from src.workstation.adapter_catalog import VenueStatus
from src.workstation.adapters import kraken as kraken_module
from src.workstation.api import create_app
from src.workstation.display_profile import DISPLAY_VENUES, DisplayProfile
from src.workstation.runtime import TerminalRuntime
from src.workstation.transport import (
    PublicTransportError,
    _DISPLAY_POLICY,
    _EXPLICIT_METADATA_REQUEST,
    fetch_public,
)
from tools.display_fixture import AuthoredMarkets


PRIMARY = "kraken:spot-v2:spot:BTC/USD"
ETH = "kraken:spot-v2:spot:ETH/USD"
SOL = "kraken:spot-v2:spot:SOL/USD"
ALTCOINS = (
    "HYPE",
    "DOGE",
    "XRP",
    "SUI",
    "AVAX",
    "LINK",
    "AAVE",
    "kPEPE",
    "WIF",
    "ENA",
    "ARB",
    "OP",
    "TAO",
    "FARTCOIN",
    "PENDLE",
)


@pytest.fixture(autouse=True)
def numeric_loopback_only(monkeypatch):
    attempts = []
    connect = socket.socket.connect
    connect_ex = socket.socket.connect_ex
    getaddrinfo = socket.getaddrinfo

    def check(host):
        if host != "127.0.0.1":
            attempts.append(host)
            raise AssertionError("listing refresh tests permit numeric loopback only")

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
    monkeypatch.delenv("LOB_INTELLIGENCE_ROOT", raising=False)
    yield
    assert attempts == []


class ListingsMarkets(AuthoredMarkets):
    def __init__(self):
        super().__init__()
        self.overrides = {}
        self.failure = None
        self.populations = []

    def populate(self, catalog):
        self.populations.append(tuple(catalog.statuses))
        if self.failure is not None:
            raise self.failure
        for venue in catalog.statuses:
            snapshot = self.overrides.get(venue, self._snapshots[venue])
            catalog.adapters[venue] = self._adapters[venue]
            catalog.instruments.apply_metadata(snapshot)
            catalog.statuses[venue] = VenueStatus(
                venue, "available", "authored_listings", (("metadata", "available"),)
            )


@asynccontextmanager
async def display(markets=None, *, primary=PRIMARY):
    markets = ListingsMarkets() if markets is None else markets
    profile = DisplayProfile(DISPLAY_VENUES, primary, fixture=markets)
    runtime = TerminalRuntime(display=profile)
    app = create_app(runtime)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8026"
        ) as client:
            yield markets, profile, runtime, client
    assert profile.registry.snapshot() == ()
    assert profile.transport.status()["connections"] == 0
    assert not any(markets._sockets.values())


async def refresh(client, venue="kraken"):
    return await client.post("/api/v1/display/listings", json={"venue": venue})


async def catalog(client):
    response = await client.get("/api/v1/instruments?source_id=live")
    assert response.status_code == 200, response.text
    return response, {
        item["instrument_id"]: item for item in response.json()["instruments"]
    }


def elapsed_cooldown(profile, venue="kraken"):
    # Exercise a settled cooldown without sleeping for thirty real seconds.
    # The transport authority/deadline and every owner clock remain unchanged.
    profile.registry.catalog._discovery_next[venue] = time.monotonic() - 1


def kraken_payload(symbols):
    return json.dumps(
        {
            "error": [],
            "result": {
                "XXBTZUSD" if symbol == "BTC" else symbol + "USD": {
                    "wsname": ("XBT" if symbol == "BTC" else symbol) + "/USD",
                    "base": "XXBT" if symbol == "BTC" else symbol,
                    "quote": "ZUSD",
                    "lot_decimals": 3,
                    "pair_decimals": 2,
                    "tick_size": "0.01",
                    "ordermin": "0.001",
                    "status": "online",
                }
                for symbol in symbols
            },
        }
    ).encode()


def kraken_snapshot(markets, symbols, *, stamp=1_700_000_000_000_000_001):
    return markets._adapters["kraken"].parse_metadata(
        kraken_payload(symbols), fetch_wall_ns=stamp
    )


def changed_snapshot(snapshot, instruments, revision):
    return replace(
        snapshot,
        payload_hash=revision,
        instruments=tuple(
            replace(
                item,
                metadata_version=revision,
                metadata_asof_wall_ns=item.metadata_asof_wall_ns + 1,
            )
            for item in instruments
        ),
    )


@pytest.mark.asyncio
async def test_thousands_are_discoverable_without_automatic_watches_or_get_io():
    async with display() as (markets, profile, runtime, client):
        original, before = await catalog(client)
        assert sum(item["status"] == "active" for item in before.values()) == 51
        assert len(profile.starter_ids) == 12
        other = tuple(
            item
            for item in runtime.source_instruments["live"]
            if item.venue != "kraken"
        )
        offline = runtime.source_instruments[runtime.demo_id]
        markets.overrides["kraken"] = kraken_snapshot(
            markets, ("BTC", "ETH", "SOL", *(f"LIST{i}" for i in range(2400)))
        )
        for path in ("/api/v1/sources", "/api/v1/instruments", "/api/v1/discovery"):
            response = await client.get(path)
            assert response.status_code == 200
        assert markets.populations == [DISPLAY_VENUES]
        assert profile.transport.status()["attempts"] == 0
        response = await refresh(client)
        assert response.status_code == 200, response.text
        expected_ids = set(before) | {
            str(item.instrument_id) for item in markets.overrides["kraken"].instruments
        }
        assert response.json() == {
            "venue": "kraken",
            "active": 2403,
            "total": sum(identity.startswith("kraken:") for identity in expected_ids),
        }
        assert markets.populations == [DISPLAY_VENUES, ("kraken",)]
        updated, rows = await catalog(client)
        assert set(rows) == expected_ids
        assert updated.headers["etag"] != original.headers["etag"]
        assert updated.headers["cache-control"] == "private, no-store"
        conditional = await client.get(
            "/api/v1/instruments?source_id=live",
            headers={"If-None-Match": original.headers["etag"]},
        )
        assert conditional.status_code == 200
        conditional = await client.get(
            "/api/v1/instruments?source_id=live",
            headers={"If-None-Match": updated.headers["etag"]},
        )
        assert conditional.status_code == 304
        assert conditional.headers["cache-control"] == "private, no-store"
        assert (
            tuple(
                item
                for item in runtime.source_instruments["live"]
                if item.venue != "kraken"
            )
            == other
        )
        assert runtime.source_instruments[runtime.demo_id] is offline
        assert runtime.state_dir is None
        assert profile.registry.snapshot() == ()
        assert profile.monitor.snapshot("unowned")["subscriptions"] == 0
        assert profile.transport.status()["attempts"] == 0
        assert profile.transport.status()["http_requests"] == 0
        throttled = await refresh(client)
        assert throttled.status_code == 429
        assert throttled.json() == {"detail": "display listings throttled"}
        assert markets.populations == [DISPLAY_VENUES, ("kraken",)]
        created = await client.post("/api/v1/sessions", json={"mode": "live"})
        assert created.status_code == 201, created.text
        frame = created.json()
        assert {row["instrument_id"] for row in frame["monitor"]["rows"]} == set(
            profile.starter_ids
        )
        assert len(frame["monitor"]["rows"]) == 12
        assert not any(
            "LIST" in row["instrument_id"] for row in frame["monitor"]["rows"]
        )


@pytest.mark.asyncio
async def test_all_fifteen_native_altcoins_and_spot_ids_are_selectable_not_substituted():
    async with display() as (markets, profile, runtime, client):
        existing = markets._snapshots["hyperliquid"]
        native_names = [
            item.native_symbol
            for item in sorted(
                (
                    item
                    for item in existing.instruments
                    if item.market_type == "perpetual"
                ),
                key=lambda item: int(item.native_asset_id),
            )
        ]
        native_names.extend(name for name in ALTCOINS if name not in native_names)
        meta = {
            "collateralToken": 0,
            "universe": [
                {"name": name, "szDecimals": 2 if name == "HYPE" else 3}
                for name in native_names
            ],
        }
        spot = {
            "tokens": [
                {
                    "index": 0,
                    "name": "USDC",
                    "tokenId": "authored-usdc-collateral",
                    "szDecimals": 6,
                },
                {
                    "index": 150,
                    "name": "HYPE",
                    "tokenId": "authored-hype-token",
                    "szDecimals": 2,
                },
            ],
            "universe": [{"index": 107, "name": "@107", "tokens": [150, 0]}],
        }
        markets.overrides["hyperliquid"] = markets._adapters[
            "hyperliquid"
        ].parse_metadata(
            meta,
            spot,
            fetch_wall_ns=existing.fetch_wall_ns + 1,
            payload_hash=sha256(json.dumps([meta, spot]).encode()).hexdigest(),
        )
        response = await refresh(client, "hyperliquid")
        assert response.status_code == 200, response.text
        for name in ALTCOINS:
            (instrument,) = profile.resolve((f"hyperliquid:info:perpetual:{name}",))
            assert instrument.native_symbol == name
            assert instrument.base.asset_id == name
        assert "hyperliquid:info:perpetual:PEPE" not in profile._eligible
        perp, spot_product = profile.resolve(
            (
                "hyperliquid:info:perpetual:HYPE",
                "hyperliquid:info:spot:@107",
            )
        )
        assert perp.base.asset_id != spot_product.base.asset_id
        assert spot_product.base.native_token_id == "150"
        assert spot_product.native_asset_id == "10107"
        assert profile.monitor.snapshot("unowned")["rows"] == []
        assert profile.transport.status()["attempts"] == 0
        assert runtime.source("live")["status"] == "ready"


@pytest.mark.asyncio
async def test_removed_suspended_delisted_and_relisted_primary_update_readiness():
    async with display() as (markets, profile, runtime, client):
        frozen = profile.resolve((PRIMARY, ETH, SOL))
        snapshot = markets._snapshots["kraken"]
        markets.overrides["kraken"] = changed_snapshot(
            snapshot,
            (
                replace(item, status="suspended")
                if item.instrument_id == PRIMARY
                else replace(item, status="delisted")
                if item.instrument_id == SOL
                else item
                for item in snapshot.instruments
                if item.instrument_id != ETH
            ),
            "authored-withdrawals",
        )
        response = await refresh(client)
        assert response.status_code == 200, response.text
        _, rows = await catalog(client)
        assert rows[PRIMARY]["status"] == "suspended"
        assert rows[SOL]["status"] == "delisted"
        assert rows[ETH]["status"] == "unavailable"
        for identity in (PRIMARY, ETH, SOL):
            with pytest.raises(ValueError):
                profile.resolve((identity,))
            assert identity not in profile.starter_ids
        assert all(item.status == "active" for item in frozen)
        assert runtime.source("live")["status"] == "unavailable"
        assert runtime.source("live")["directory_state"] == "unavailable"
        refused = await client.post("/api/v1/sessions", json={"mode": "live"})
        assert refused.status_code == 503
        assert not runtime.sessions
        markets.overrides["kraken"] = changed_snapshot(
            snapshot, snapshot.instruments, "authored-relisted"
        )
        elapsed_cooldown(profile)
        response = await refresh(client)
        assert response.status_code == 200, response.text
        assert runtime.source("live")["status"] == "ready"
        assert runtime.source("live")["directory_state"] == "ready"
        assert profile.primary == PRIMARY
        assert profile.starter_ids[0] == PRIMARY
        assert len(profile.starter_ids) == 12
        assert all(
            item.status == "active" for item in profile.resolve((PRIMARY, ETH, SOL))
        )


@pytest.mark.asyncio
async def test_failed_refresh_withholds_stale_metadata_and_denial_cannot_be_reopened():
    async with display() as (markets, profile, runtime, client):
        frozen = profile.resolve((PRIMARY,))[0]
        other = profile.resolve(("coinbase:advanced-trade:spot:BTC-USD",))[0]
        markets.failure = PublicTransportError("network_error")
        failed = await refresh(client)
        assert failed.status_code == 503
        assert failed.json() == {"detail": "display listings unavailable"}
        _, rows = await catalog(client)
        assert all(
            row["status"] != "active"
            for row in rows.values()
            if row["venue"] == "kraken"
        )
        with pytest.raises(ValueError):
            profile.resolve((PRIMARY,))
        assert frozen.status == "active"
        assert profile.resolve((str(other.instrument_id),))[0] is other
        assert runtime.source("live")["status"] == "unavailable"
        count = len(markets.populations)
        assert (await refresh(client)).status_code == 429
        assert len(markets.populations) == count
        markets.failure = None
        elapsed_cooldown(profile)
        assert (await refresh(client)).status_code == 200
        assert profile.resolve((PRIMARY,))[0] is frozen
        elapsed_cooldown(profile)
        markets.failure = PublicTransportError("blocked", status=451)
        denied = await refresh(client)
        assert denied.status_code == 503
        assert denied.json() == {"detail": "display listings authority unavailable"}
        assert "kraken" in profile.registry.catalog._discovery_denied
        count = len(markets.populations)
        markets.failure = None
        elapsed_cooldown(profile)
        assert (await refresh(client)).status_code == 503
        assert len(markets.populations) == count
        assert (await refresh(client, "coinbase")).status_code == 200
        assert profile.resolve((str(other.instrument_id),))[0] is other
        assert profile.transport.status()["http_requests"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", ["version", "native_id", "token", "stale"])
async def test_refresh_rejects_immutable_metadata_or_native_identity_substitution(
    mutation,
):
    async with display() as (markets, profile, _runtime, client):
        frozen = profile.resolve((PRIMARY,))[0]
        snapshot = markets._snapshots["kraken"]
        if mutation == "version":
            replacement = replace(frozen, tick_size=frozen.tick_size * 2)
        elif mutation == "native_id":
            replacement = replace(
                frozen, native_asset_id="SUBSTITUTED", metadata_version="new"
            )
        elif mutation == "token":
            replacement = replace(
                frozen,
                base=replace(frozen.base, native_token_id="SUBSTITUTED"),
                metadata_version="new",
            )
        else:
            replacement = replace(
                frozen,
                metadata_asof_wall_ns=frozen.metadata_asof_wall_ns - 1,
                metadata_version="stale",
            )
        markets.overrides["kraken"] = replace(
            snapshot,
            instruments=tuple(
                replacement if item.instrument_id == PRIMARY else item
                for item in snapshot.instruments
            ),
        )
        response = await refresh(client)
        assert response.status_code == 503
        assert response.json() == {"detail": "display listings metadata rejected"}
        with pytest.raises(ValueError):
            profile.resolve((PRIMARY,))
        # Retrying after an unavailable overlay must not erase version evidence.
        elapsed_cooldown(profile)
        assert (await refresh(client)).status_code == 503
        assert frozen.native_asset_id == "XXBTZUSD"
        assert frozen.base.native_token_id == "XXBT"
        assert frozen.status == "active"


@pytest.mark.asyncio
async def test_repeated_delists_retain_identity_evidence_with_bounded_catalog_memory():
    async with display() as (markets, profile, runtime, client):
        original = markets._snapshots["kraken"]
        additions = kraken_snapshot(markets, (f"LIST{i}" for i in range(2000)))
        markets.overrides["kraken"] = replace(
            additions, instruments=original.instruments + additions.instruments
        )
        assert (await refresh(client)).status_code == 200
        retained = len(profile.registry.catalog.instruments.list())
        for turn in range(3):
            elapsed_cooldown(profile)
            markets.overrides["kraken"] = kraken_snapshot(
                markets,
                (f"NEW{turn}X{i}" for i in range(2200)),
                stamp=1_700_000_000_000_000_010 + turn,
            )
            response = await refresh(client)
            assert response.status_code == 503
            assert response.json() == {"detail": "display listings capacity reached"}
            assert len(profile.registry.catalog.instruments.list()) == retained
            assert len(profile.registry.catalog.instruments._versions) == retained
            assert len(profile._listing_metadata) == retained
            assert len(runtime.source_instruments["live"]) == retained
            assert all(
                not identity.startswith("kraken:") for identity in profile._eligible
            )
        _, rows = await catalog(client)
        assert rows["kraken:spot-v2:spot:LIST0/USD"]["status"] == "unavailable"
        assert not any("NEW" in identity for identity in rows)


@pytest.mark.asyncio
async def test_listing_contract_boundary_and_live_owner_conflict_are_pre_admission():
    async with display() as (markets, profile, runtime, client):
        for body in (
            {},
            {"venue": 1},
            {"venue": []},
            {"venue": ""},
            {"venue": "kraken", "probe": True},
            {"venue": "bybit"},
        ):
            response = await client.post("/api/v1/display/listings", json=body)
            assert response.status_code == 422
            assert response.headers["cache-control"] == "private, no-store"
        response = await client.post(
            "/api/v1/display/listings",
            json={"venue": "kraken"},
            headers={"Origin": "https://untrusted.invalid"},
        )
        assert response.status_code == 403
        response = await client.post("/api/v1/display/listings", content=b"x" * 65537)
        assert response.status_code == 413
        assert (await client.get("/api/v1/display/listings")).status_code == 403
        assert markets.populations == [DISPLAY_VENUES]
        first = await client.post("/api/v1/sessions", json={"mode": "live"})
        second = await client.post("/api/v1/sessions", json={"mode": "live"})
        assert first.status_code == second.status_code == 201
        response = await refresh(client)
        assert response.status_code == 409
        assert response.json() == {
            "detail": "display listings require idle live owners"
        }
        assert markets.populations == [DISPLAY_VENUES]
        await client.delete("/api/v1/sessions/" + first.json()["session_id"])
        assert (await refresh(client)).status_code == 409
        await client.delete("/api/v1/sessions/" + second.json()["session_id"])
        assert not runtime.sessions
        assert not profile._listings_owned()
        assert (await refresh(client)).status_code == 200


@pytest.mark.asyncio
async def test_inflight_session_reservation_and_retiring_physical_owner_refuse_refresh(
    monkeypatch,
):
    async with display() as (markets, profile, runtime, client):
        entered, release = asyncio.Event(), asyncio.Event()
        select = runtime._select_live

        async def blocked_select(*args):
            entered.set()
            await release.wait()
            return await select(*args)

        monkeypatch.setattr(runtime, "_select_live", blocked_select)
        create = asyncio.create_task(
            client.post("/api/v1/sessions", json={"mode": "live"})
        )
        try:
            async with asyncio.timeout(4):
                await entered.wait()
                assert runtime.reservations == 1
                assert (await refresh(client)).status_code == 409
        finally:
            release.set()
        created = await create
        assert created.status_code == 201, created.text
        owner = runtime.get(created.json()["session_id"])
        entered.clear()
        release.clear()
        close_owner = owner._close_owner

        async def blocked_close():
            entered.set()
            await release.wait()
            await close_owner()

        monkeypatch.setattr(owner, "_close_owner", blocked_close)
        removal = asyncio.create_task(client.delete("/api/v1/sessions/" + owner.id))
        try:
            async with asyncio.timeout(4):
                await entered.wait()
                assert owner.id not in runtime.sessions
                assert profile._listings_owned()
                assert (await refresh(client)).status_code == 409
                assert markets.populations == [DISPLAY_VENUES]
        finally:
            release.set()
            await removal
        assert (await refresh(client)).status_code == 200


@pytest.mark.asyncio
async def test_expired_authority_cannot_refresh_or_extend_its_deadline(monkeypatch):
    async with display() as (markets, profile, runtime, client):
        now = [100.0]
        monkeypatch.setattr(profile.transport, "_clock", lambda: now[0])
        assert (await refresh(client)).status_code == 200
        deadline = profile.transport._deadline
        elapsed_cooldown(profile)
        now[0] = deadline
        before = len(markets.populations)
        response = await refresh(client)
        assert response.status_code == 503
        assert response.json() == {"detail": "display listings authority unavailable"}
        assert len(markets.populations) == before
        assert profile.transport._deadline == deadline
        assert profile.transport.status()["state"] == "expired"
        assert profile.transport.status()["http_requests"] == 0
        assert runtime.source("live")["status"] == "unavailable"
        with pytest.raises(ValueError):
            profile.resolve((PRIMARY,))


@pytest.mark.asyncio
async def test_coinbase_distinct_usdc_pairs_require_verified_nonalias_native_metadata():
    markets = ListingsMarkets()
    products = [
        {
            "product_id": symbol,
            "product_type": "SPOT",
            "base_currency_id": symbol.split("-")[0],
            "quote_currency_id": "USDC",
            "price_increment": "0.0001",
            "base_increment": "0.001",
            "base_min_size": "0.001",
            "base_max_size": "1000000",
            "quote_min_size": "1",
            "quote_max_size": "1000000000",
            "status": "online",
            **({"alias": "BTC-USD"} if symbol == "BTC-USDC" else {}),
        }
        for symbol in ("USDT-USDC", "EURC-USDC", "BTC-USDC")
    ]
    adapter = markets._adapters["coinbase"]

    def snapshot(stamp):
        raw = json.dumps(
            {
                "products": products,
                "pagination": {"has_next": False},
            }
        ).encode()
        parsed = []
        adapter._metadata_page(raw, set(), parsed, 4096, 8 * 1024 * 1024)
        digest = sha256()
        digest.update(len(raw).to_bytes(8, "big"))
        digest.update(raw)
        return adapter._metadata_snapshot(digest.hexdigest(), parsed, stamp, True)

    markets.overrides["coinbase"] = snapshot(1_700_000_000_000_000_001)
    primary = "coinbase:advanced-trade:spot:USDT-USDC"
    async with display(markets, primary=primary) as (
        _markets,
        profile,
        runtime,
        client,
    ):
        for symbol in ("USDT-USDC", "EURC-USDC"):
            (instrument,) = profile.resolve((f"coinbase:advanced-trade:spot:{symbol}",))
            assert instrument.native_asset_id == symbol
            assert instrument.base.native_token_id == symbol.split("-")[0]
            assert instrument.quote.native_token_id == "USDC"
        with pytest.raises(ValueError):
            profile.resolve(("coinbase:advanced-trade:spot:BTC-USDC",))
        products[0]["alias"] = "USDT-USD"
        markets.overrides["coinbase"] = snapshot(1_700_000_000_000_000_002)
        response = await refresh(client, "coinbase")
        assert response.status_code == 200, response.text
        assert response.json()["active"] == 1
        with pytest.raises(ValueError):
            profile.resolve((primary,))
        assert profile.resolve(("coinbase:advanced-trade:spot:EURC-USDC",))
        assert runtime.source("live")["directory_state"] == "unavailable"
        assert profile.transport.status()["http_requests"] == 0


@pytest.mark.asyncio
async def test_authored_retry_after_is_retained_without_provider_fallback():
    async with display() as (markets, profile, _runtime, client):
        markets.failure = PublicTransportError("network_error", retry_after=120)
        started = time.monotonic()
        assert (await refresh(client)).status_code == 503
        assert profile.registry.catalog._discovery_next["kraken"] >= started + 120
        before = len(markets.populations)
        assert (await refresh(client)).status_code == 429
        assert len(markets.populations) == before
        assert profile.transport.status()["http_requests"] == 0


@pytest.mark.asyncio
async def test_public_refresh_uses_same_scoped_authority_without_probes_and_is_atomic(
    monkeypatch, tmp_path
):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []
    plan = {"wait": False, "status": 200, "symbols": ("BTC",)}
    profile = DisplayProfile(("kraken",), PRIMARY)
    profile.registry._lock_path = tmp_path / "collector.lock"
    runtime = TerminalRuntime(display=profile)
    app = create_app(runtime)

    async def respond(request):
        calls.append(request)
        assert str(request.url) == "https://api.kraken.com/0/public/AssetPairs"
        assert request.method == "GET"
        assert "authorization" not in request.headers
        if plan["wait"]:
            entered.set()
            await release.wait()
        return httpx.Response(plan["status"], content=kraken_payload(plan["symbols"]))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), trust_env=False
    ) as public:

        async def scoped_fetch(request, **kwargs):
            assert _DISPLAY_POLICY.get() is profile.transport
            assert _EXPLICIT_METADATA_REQUEST.get()
            return await fetch_public(request, client=public, **kwargs)

        monkeypatch.setattr(kraken_module, "fetch_public", scoped_fetch)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8026"
            ) as client:
                assert len(calls) == profile.transport.status()["http_requests"] == 1
                before, before_rows = await catalog(client)
                deadline = profile.transport._deadline
                elapsed_cooldown(profile)
                plan.update(wait=True, symbols=("BTC", "ETH"))
                pending = asyncio.create_task(refresh(client))
                try:
                    async with asyncio.timeout(4):
                        await entered.wait()
                        assert (await refresh(client)).status_code == 409
                        create = await client.post(
                            "/api/v1/sessions", json={"mode": "live"}
                        )
                        assert create.status_code == 409
                        during, during_rows = await catalog(client)
                        assert during_rows == before_rows
                        assert during.headers["etag"] == before.headers["etag"]
                finally:
                    release.set()
                response = await pending
                assert response.status_code == 200, response.text
                assert response.json() == {"venue": "kraken", "active": 2, "total": 2}
                assert profile.transport._deadline == deadline
                assert profile.transport.status()["attempts"] == 0
                assert len(calls) == profile.transport.status()["http_requests"] == 2
                assert set(profile.starter_ids) == {PRIMARY, ETH}
                elapsed_cooldown(profile)
                plan.update(wait=False, status=503)
                failed = await refresh(client)
                assert failed.status_code == 503
                assert len(calls) == profile.transport.status()["http_requests"] == 3
                with pytest.raises(ValueError):
                    profile.resolve((PRIMARY,))
                assert runtime.source("live")["status"] == "unavailable"
                assert not runtime.sessions
                elapsed_cooldown(profile)
                plan["status"] = 451
                denied = await refresh(client)
                assert denied.status_code == 503
                assert denied.json() == {
                    "detail": "display listings authority unavailable"
                }
                assert len(calls) == profile.transport.status()["http_requests"] == 4
                assert "kraken" in profile.transport.status()["blocked"]
                elapsed_cooldown(profile)
                plan["status"] = 200
                assert (await refresh(client)).status_code == 503
                assert len(calls) == profile.transport.status()["http_requests"] == 4
                assert profile.transport._deadline == deadline
