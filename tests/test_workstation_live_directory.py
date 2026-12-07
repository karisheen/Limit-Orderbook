"""Offline authored discovery boundaries: browsing never acquires providers."""

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from src.workstation import adapter_catalog, transport
from src.workstation.adapter_catalog import AdapterCatalog, REFERENCE_INSTRUMENT_ID
from src.workstation.adapters import hyperliquid, kraken
from src.workstation.adapters.base import TransportRequest
from src.workstation.adapters.bybit import BybitAdapter
from src.workstation.instruments import (
    InstrumentId,
    MetadataSnapshot,
    synthetic_instrument,
)
from src.workstation.live_directory import install_live_directory
from src.workstation.transport import PublicTransportError


@pytest.fixture(autouse=True)
def forbid_outbound_http(monkeypatch):
    async def forbidden(*args, **kwargs):
        pytest.fail("directory fixture attempted outbound HTTP")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)


def directory(catalog, *, owned=True, enabled=True):
    publications = []
    runtime = SimpleNamespace(
        registry=SimpleNamespace(catalog=catalog),
        owns_registry=owned,
        enable_live=enabled,
        closed=False,
        sources={"live": {"directory_state": "unavailable"}},
        _publish_live_catalog=lambda: publications.append(True),
    )
    app = FastAPI()
    install_live_directory(app, runtime)
    return app, runtime, publications


@pytest.mark.parametrize(
    "owned,enabled", [(False, True), (True, False), (False, False)]
)
def test_injected_or_offline_directory_cannot_contact_provider(
    monkeypatch, owned, enabled
):
    def forbidden(venue):
        pytest.fail("offline directory attempted provider acquisition")

    monkeypatch.setattr(adapter_catalog, "create_adapter", forbidden)
    app, runtime, publications = directory(
        AdapterCatalog(), owned=owned, enabled=enabled
    )
    with TestClient(app) as client:
        response = client.get("/api/v1/discovery")
        assert response.status_code == 200
        assert response.json()["enabled"] is False
        assert response.headers["cache-control"] == "private, no-store"
        assert all(row["state"] == "unknown" for row in response.json()["venues"])
        response = client.post("/api/v1/discovery", json={"venue": "kraken"})
        assert response.status_code == 403
        assert response.json()["reason"] == "provider_discovery_disabled"
    assert not publications
    assert not runtime.registry.catalog.adapters


def test_explicit_exact_venue_only_and_strict_body(monkeypatch):
    calls = []
    instrument = synthetic_instrument(venue="coinbase")

    class Official:
        async def discover(self):
            calls.append("coinbase")
            return MetadataSnapshot("official-fixture", 1, "fixture", (instrument,))

    def adapter(venue):
        assert venue == "coinbase"
        return Official()

    monkeypatch.setattr(adapter_catalog, "create_adapter", adapter)
    catalog = AdapterCatalog()
    app, runtime, publications = directory(catalog)
    with TestClient(app) as client:
        assert client.get("/api/v1/discovery").status_code == 200
        for body in (
            {"venue": "COINBASE"},
            {"venue": "coinbase "},
            {"venue": "binance-us"},
            {"venue": "coinbase", "probe": True},
            {"venue": ["coinbase"]},
            {"venue": 1},
        ):
            assert client.post("/api/v1/discovery", json=body).status_code == 422
        assert calls == []
        response = client.post("/api/v1/discovery", json={"venue": "coinbase"})
        assert response.status_code == 200
        receipt = next(
            row for row in response.json()["venues"] if row["venue"] == "coinbase"
        )
        assert receipt["state"] == "available"
        assert receipt["kind"] == "venue"
        assert int(receipt["settled_wall_ns"]) >= int(receipt["started_wall_ns"])
        assert catalog.instruments.list() == (instrument,)
        assert calls == ["coinbase"]
        response = client.post("/api/v1/discovery", json={"venue": "coinbase"})
        assert response.status_code == 429
        assert int(response.headers["retry-after"]) > 0
        assert calls == ["coinbase"]
        assert client.get("/api/v1/discovery").status_code == 200
        assert calls == ["coinbase"]
    assert publications


def test_denial_is_retained_and_cannot_be_retried(monkeypatch):
    calls = []

    class Declined:
        async def discover(self):
            calls.append("kraken")
            raise PublicTransportError("blocked", status=451)

    monkeypatch.setattr(adapter_catalog, "create_adapter", lambda venue: Declined())
    app, _, _ = directory(AdapterCatalog())
    with TestClient(app) as client:
        response = client.post("/api/v1/discovery", json={"venue": "kraken"})
        row = next(row for row in response.json()["venues"] if row["venue"] == "kraken")
        assert row["state"] == "blocked"
        assert row["denial_status"] == 451
        assert "HTTP 451" in row["detail"]
        assert (
            client.post("/api/v1/discovery", json={"venue": "kraken"}).status_code
            == 403
        )
        assert calls == ["kraken"]


def test_later_family_denial_is_retained_when_first_family_fails(monkeypatch):
    catalog = AdapterCatalog()
    adapter = catalog.adapter("bybit")
    families = adapter.metadata_families
    attempted = []

    async def discover_family(family):
        attempted.append(family)
        if family == families[0]:
            raise PublicTransportError("server_error", status=503)
        raise PublicTransportError("blocked", status=451)

    monkeypatch.setattr(adapter, "discover_family", discover_family)
    app, _, _ = directory(catalog)
    with TestClient(app) as client:
        response = client.post("/api/v1/discovery", json={"venue": "bybit"})
        row = next(
            item for item in response.json()["venues"] if item["venue"] == "bybit"
        )
        assert row["state"] == "blocked"
        assert row["denial_status"] == 451
        assert row["dependencies"] == {
            "metadata": "blocked",
            f"metadata:{families[0]}": "unavailable",
            f"metadata:{families[1]}": "blocked",
        }
        assert "HTTP 503" in row["detail"] and "HTTP 451" in row["detail"]
        catalog._discovery_next["bybit"] = 0
        assert (
            client.post("/api/v1/discovery", json={"venue": "bybit"}).status_code == 403
        )
    assert sorted(attempted) == sorted(families)


@pytest.mark.parametrize("denial", [403, 451])
@pytest.mark.parametrize("cancelled", [False, True], ids=["deadline", "owner-cancel"])
def test_settled_family_denial_survives_unfinished_sibling(
    monkeypatch, denial, cancelled
):
    async def scenario():
        catalog = AdapterCatalog()
        adapter = catalog.adapter("bybit")
        refused, pending = adapter.metadata_families
        started, joined = asyncio.Event(), asyncio.Event()
        attempted = []
        existing = synthetic_instrument(venue="bybit", api_family=refused)
        catalog.instruments.apply_metadata(
            MetadataSnapshot("retained-fixture", 1, "retained", (existing,))
        )
        deadline = asyncio.timeout(None)
        monkeypatch.setattr(
            adapter_catalog,
            "asyncio",
            SimpleNamespace(
                timeout=lambda seconds: deadline, CancelledError=asyncio.CancelledError
            ),
        )

        async def discover_family(family):
            attempted.append(family)
            if family == refused:
                raise PublicTransportError("blocked", status=denial)
            assert family == pending
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                joined.set()

        monkeypatch.setattr(adapter, "discover_family", discover_family)
        discovery = asyncio.create_task(catalog.discover_venue("bybit"))
        try:
            await asyncio.wait_for(started.wait(), 5)
            assert adapter.discovery_evidence[0][:2] == (refused, "blocked")
            if cancelled:
                discovery.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await discovery
            else:
                deadline.reschedule(asyncio.get_running_loop().time())
                assert (await discovery).state == "blocked"
            assert joined.is_set()
            receipt = catalog.discovery_receipts["bybit"]
            assert receipt.state == "blocked"
            assert receipt.denial_status == denial
            assert receipt.settled_wall_ns is not None
            assert f"HTTP {denial}" in receipt.detail
            assert (
                "metadata_cancelled" if cancelled else "metadata_timeout"
            ) in receipt.detail
            assert dict(catalog.statuses["bybit"].dependencies) == {
                "metadata": "blocked",
                f"metadata:{refused}": "blocked",
            }
            assert catalog.instruments.list() == (existing,)
            assert not catalog._discovery_active
            catalog._discovery_next["bybit"] = 0
            with pytest.raises(PublicTransportError, match="blocked"):
                await catalog.discover_venue("bybit")
            assert attempted == [refused, pending]
        finally:
            if not discovery.done():
                discovery.cancel()
            await asyncio.gather(discovery, return_exceptions=True)

    asyncio.run(scenario())


@pytest.mark.parametrize("http_status", [429, 503, 403, 451])
def test_reference_failure_allows_only_transient_named_recovery(
    monkeypatch, http_status
):
    async def scenario():
        calls = []
        now = [100.0]
        held = http_status in (403, 451)
        reason = (
            "blocked"
            if held
            else "rate_limited"
            if http_status == 429
            else "server_error"
        )
        monkeypatch.setattr(
            adapter_catalog,
            "time",
            SimpleNamespace(monotonic=lambda: now[0], time_ns=time.time_ns),
        )

        async def fetch(request, *, attempts=None):
            calls.append(request.endpoint_id)
            if len(calls) == 1:
                assert request.endpoint_id == adapter_catalog.REFERENCE_METADATA_URL
                assert attempts == 1
                raise PublicTransportError(reason, status=http_status, retry_after=45)
            assert request.endpoint_id == "https://api.kraken.com/0/public/AssetPairs"
            return json.dumps(
                {
                    "error": [],
                    "result": {
                        "XXBTZUSD": {
                            "wsname": "XBT/USD",
                            "base": "XXBT",
                            "quote": "ZUSD",
                            "lot_decimals": 8,
                            "pair_decimals": 1,
                            "status": "online",
                        }
                    },
                }
            ).encode()

        monkeypatch.setattr(adapter_catalog, "fetch_public", fetch)
        monkeypatch.setattr(kraken, "fetch_public", fetch)
        catalog = AdapterCatalog()
        await catalog.discover_reference()
        app, runtime, _ = directory(catalog)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test"
        ) as client:
            response = await client.get("/api/v1/discovery")
            row = next(
                row for row in response.json()["venues"] if row["venue"] == "kraken"
            )
            assert row["denial_status"] == (http_status if held else None)
            assert row["state"] == ("blocked" if held else "unavailable")
            assert f"HTTP {http_status}" in row["detail"]
            assert len(calls) == 1
            response = await client.post("/api/v1/discovery", json={"venue": "kraken"})
            assert response.status_code == (403 if held else 429)
            assert len(calls) == 1
            now[0] += 46
            response = await client.post("/api/v1/discovery", json={"venue": "kraken"})
            assert response.status_code == (403 if held else 200)
            if held:
                assert len(calls) == 1
                assert catalog.discovery_receipts["kraken"].denial_status == http_status
            else:
                assert len(calls) == 2
                receipt = catalog.discovery_receipts["kraken"]
                assert receipt.kind == "venue" and receipt.state == "available"
                assert receipt.denial_status is None
                assert runtime.sources["live"]["directory_state"] == "ready"
                assert (
                    catalog.instruments.get(REFERENCE_INSTRUMENT_ID).metadata_status
                    == "verified"
                )

    asyncio.run(scenario())


def test_partial_family_denial_preserves_independent_metadata_without_repoll(
    monkeypatch,
):
    catalog = AdapterCatalog()
    available = synthetic_instrument(venue="bybit", api_family="v5-spot")
    snapshot = MetadataSnapshot("official-fixture", 1, "fixture", (available,))

    class Partial:
        discovery_evidence = (
            ("v5-spot", "available", "official-fixture"),
            (
                "v5-linear",
                "blocked",
                "PublicTransportError: blocked; HTTP 451 (HTTP 451)",
            ),
        )
        discovery_snapshots = (snapshot,)
        calls = 0

        async def discover_metadata(self, *, timeout):
            self.calls += 1
            return snapshot

    adapter = Partial()
    monkeypatch.setattr(adapter_catalog, "create_adapter", lambda venue: adapter)
    app, _, _ = directory(catalog)
    with TestClient(app) as client:
        response = client.post("/api/v1/discovery", json={"venue": "bybit"})
        row = next(
            item for item in response.json()["venues"] if item["venue"] == "bybit"
        )
        assert row["state"] == "degraded"
        assert row["denial_status"] == 451
        assert catalog.instruments.list() == (available,)
        catalog._discovery_next["bybit"] = 0
        assert (
            client.post("/api/v1/discovery", json={"venue": "bybit"}).status_code == 403
        )
        assert adapter.calls == 1


def test_named_discovery_does_not_retry_failed_catalog_request(monkeypatch):
    async def scenario():
        calls = []

        def respond(request):
            calls.append(request.url.path)
            return httpx.Response(503 if len(calls) == 1 else 200, content=b"ok")

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:

            class CatalogAdapter:
                async def discover(self):
                    await transport.fetch_public(
                        TransportRequest(
                            "GET", "https://api.kraken.com/0/public/AssetPairs"
                        ),
                        client=client,
                    )
                    return MetadataSnapshot("fixture", 1, "fixture", ())

            monkeypatch.setattr(
                adapter_catalog, "create_adapter", lambda venue: CatalogAdapter()
            )
            catalog = AdapterCatalog()
            status = await catalog.discover_venue("kraken")
            assert status.state == "unavailable"
            assert "server_error" in status.detail
            assert calls == ["/0/public/AssetPairs"]
            # The policy belongs only to the named operation, not to subsequent
            # direct collector/CLI requests in the same task.
            assert (
                await transport.fetch_public(
                    TransportRequest(
                        "GET", "https://api.kraken.com/0/public/AssetPairs"
                    ),
                    client=client,
                    attempts=1,
                )
                == b"ok"
            )
            assert len(calls) == 2

    asyncio.run(scenario())


def test_named_bybit_discovery_does_not_switch_host_after_service_failure(monkeypatch):
    adapter = BybitAdapter()
    hosts = []

    async def fail_first(family, host):
        hosts.append(host)
        if host == adapter.metadata_hosts[0]:
            raise PublicTransportError("server_error", status=503)
        return MetadataSnapshot("fixture", 1, "fixture", ())

    monkeypatch.setattr(adapter, "_discover_family_at_host", fail_first)
    catalog = AdapterCatalog()
    monkeypatch.setattr(catalog, "adapter", lambda venue: adapter)
    asyncio.run(catalog.discover_venue("bybit"))
    assert hosts == [adapter.metadata_hosts[0]] * len(adapter.metadata_families)
    # The historical adapter's documented official peer remains available to
    # ordinary callers outside explicit named metadata acquisition.
    asyncio.run(adapter.discover_family(adapter.metadata_families[0]))
    assert hosts[-2:] == list(adapter.metadata_hosts)


def test_named_hyperliquid_missing_collateral_never_downloads_context(monkeypatch):
    calls = []

    async def authored(request):
        kind = json.loads(request.body)["type"]
        calls.append(kind)
        if kind == "spotMeta":
            return b'{"tokens":[],"universe":[]}'
        if kind == "meta":
            return b'{"universe":[]}'
        if kind == "metaAndAssetCtxs" and len(calls) > 2:
            return b'[{"collateralToken":0,"universe":[]},{}]'
        pytest.fail("metadata-only request acquired asset contexts")

    monkeypatch.setattr(hyperliquid, "fetch_public", authored)
    catalog = AdapterCatalog()
    status = asyncio.run(catalog.discover_venue("hyperliquid"))
    assert calls == ["spotMeta", "meta"]
    assert status.state == "unavailable"
    assert "collateralToken missing from metadata-only response" in status.detail
    assert catalog.discovery_receipts["hyperliquid"].state == "unavailable"
    assert catalog.instruments.list() == ()
    # Ordinary historical collection retains the existing collateral lookup.
    monkeypatch.setattr(
        hyperliquid.HyperliquidAdapter,
        "parse_metadata",
        lambda self, meta, spot, **kwargs: MetadataSnapshot(
            "fixture", 1, "fixture", ()
        ),
    )
    asyncio.run(hyperliquid.HyperliquidAdapter().discover())
    assert calls[-3:] == ["spotMeta", "meta", "metaAndAssetCtxs"]


def test_discovery_single_flight_rejects_parallel_venue_without_fanout(monkeypatch):
    async def scenario():
        started, release = asyncio.Event(), asyncio.Event()
        calls = []

        class Pending:
            async def discover(self):
                calls.append("kraken")
                started.set()
                await release.wait()
                return MetadataSnapshot("official-fixture", 1, "fixture", ())

        def adapter(venue):
            assert venue == "kraken"
            return Pending()

        monkeypatch.setattr(adapter_catalog, "create_adapter", adapter)
        app, _, _ = directory(AdapterCatalog())
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test"
        ) as client:
            first = asyncio.create_task(
                client.post("/api/v1/discovery", json={"venue": "kraken"})
            )
            await started.wait()
            try:
                status = (await client.get("/api/v1/discovery")).json()
                assert (
                    next(row for row in status["venues"] if row["venue"] == "kraken")[
                        "state"
                    ]
                    == "loading"
                )
                second = await client.post(
                    "/api/v1/discovery", json={"venue": "coinbase"}
                )
                assert second.status_code == 409
                assert calls == ["kraken"]
            finally:
                release.set()
                assert (await first).status_code == 200

    asyncio.run(scenario())


def test_scoped_deadline_cancels_provider_work_and_keeps_existing_metadata(monkeypatch):
    async def scenario():
        cancelled = asyncio.Event()
        catalog = AdapterCatalog()
        existing = synthetic_instrument(venue="kraken")
        catalog.instruments.apply_metadata(
            MetadataSnapshot("retained-fixture", 1, "retained", (existing,))
        )

        class Slow:
            async def discover(self):
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()

        monkeypatch.setattr(adapter_catalog, "create_adapter", lambda venue: Slow())
        status = await catalog.discover_venue("kraken", metadata_timeout=0.01)
        assert cancelled.is_set()
        assert status.state == "unavailable"
        assert status.detail == "metadata_timeout"
        assert catalog.instruments.list() == (existing,)
        assert catalog.discovery_receipts["kraken"].settled_wall_ns is not None
        assert catalog._discovery_active is False
        with pytest.raises(PublicTransportError, match="rate_limited"):
            await catalog.discover_venue("kraken")

    asyncio.run(scenario())


def test_explicit_reference_metadata_restores_directory(monkeypatch):
    instrument = replace(
        synthetic_instrument(venue="kraken", api_family="spot-v2"),
        instrument_id=InstrumentId(REFERENCE_INSTRUMENT_ID),
        metadata_status="verified",
    )

    class Official:
        async def discover(self):
            return MetadataSnapshot("official-fixture", 1, "fixture", (instrument,))

    monkeypatch.setattr(adapter_catalog, "create_adapter", lambda venue: Official())
    app, runtime, _ = directory(AdapterCatalog())
    with TestClient(app) as client:
        response = client.post("/api/v1/discovery", json={"venue": "kraken"})
        assert response.status_code == 200
        assert runtime.sources["live"]["directory_state"] == "ready"
        assert (
            runtime.registry.catalog.instruments.get(REFERENCE_INSTRUMENT_ID)
            == instrument
        )
