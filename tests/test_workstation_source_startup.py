"""Operator startup preferences must not turn an offline server into a collector."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time

from fastapi.testclient import TestClient
import httpx
import pytest

from src.workstation import adapter_catalog, transport
from src.workstation.adapter_catalog import AdapterCatalog
from src.workstation.api import MarketDataRequest, create_app
from src.workstation.demo import DemoSource, demo_source
from src.workstation.events import SubscriptionKey
from src.workstation.ingestion import FeedSupervisor
from src.workstation.runtime import TerminalRuntime
from src.workstation.subscriptions import SubscriptionRegistry


@pytest.fixture(autouse=True)
def forbid_outbound_http(monkeypatch):
    async def forbidden(*args, **kwargs):
        pytest.fail("startup fixture attempted outbound HTTP")

    monkeypatch.setattr(httpx.AsyncClient, "send", forbidden)


def test_offline_catalog_declares_demo_and_rejects_requested_live(tmp_path):
    runtime = TerminalRuntime(state_dir=tmp_path)
    with TestClient(create_app(runtime), base_url="http://127.0.0.1") as client:
        catalog = client.get("/api/v1/instruments").json()
        assert catalog["preferred_source_id"] == runtime.demo_id
        assert not any(source["mode"] == "live" for source in catalog["sources"])
        response = client.post(
            "/api/v1/sessions", json={"mode": "live", "source_id": "live"}
        )
        assert response.status_code >= 400
        assert client.get("/api/v1/sessions").json()["sessions"] == []
        assert runtime.registry is None


def test_catalog_refresh_preserves_source_metadata_and_changed_readiness(tmp_path):
    from dataclasses import replace
    from decimal import Decimal

    runtime = TerminalRuntime(state_dir=tmp_path)
    with TestClient(create_app(runtime), base_url="http://127.0.0.1") as client:

        async def catalog_ready():
            await runtime.demo_task

        client.portal.call(catalog_ready)
        source_id = runtime.demo_id
        original = next(
            item
            for item in runtime.source_instruments[source_id]
            if item.tick_size is not None
        )
        instrument_id = str(original.instrument_id)
        first = client.get(
            "/api/v1/instruments", params={"source_id": source_id}
        ).json()
        assert (
            next(
                item
                for item in first["instruments"]
                if item["instrument_id"] == instrument_id
            )["metadata_version"]
            == original.metadata_version
        )
        changed = replace(
            original,
            metadata_version=original.metadata_version + ":updated",
            tick_size=Decimal("0.005"),
        )
        runtime.source_instruments[source_id] = tuple(
            changed if item.instrument_id == original.instrument_id else item
            for item in runtime.source_instruments[source_id]
        )
        refreshed = client.get(
            "/api/v1/instruments", params={"source_id": source_id}
        ).json()
        selected = next(
            item
            for item in refreshed["instruments"]
            if item["instrument_id"] == instrument_id
        )
        assert selected["metadata_version"] == changed.metadata_version
        assert selected["tick_size"] == "0.005"
        runtime.sources[source_id]["status"] = "unavailable"
        runtime.sources[source_id]["reasons"].append("catalog_source_changed")
        unavailable = client.get(
            "/api/v1/instruments", params={"source_id": source_id}
        ).json()
        state = next(item for item in unavailable["sources"] if item["id"] == source_id)
        assert state["status"] == "unavailable"
        assert state["reasons"] == ["catalog_source_changed"]
        union = client.get("/api/v1/instruments").json()
        assert (
            next(
                item
                for item in union["instruments"]
                if item["instrument_id"] == instrument_id
            )["metadata_version"]
            == original.metadata_version
        )


class BybitStartupSupervisor(FeedSupervisor):
    """Native decoder/reducer evidence without external sockets."""

    async def run(self):
        self._running = True
        self._start_epoch(False)
        try:
            if self.key.venue == "bybit":
                symbol = self.instrument.native_symbol
                stamp = time.time_ns() // 1_000_000
                message = (
                    {
                        "topic": f"orderbook.{self.key.depth}.{symbol}",
                        "type": "snapshot",
                        "ts": stamp,
                        "data": {
                            "s": symbol,
                            "u": 2,
                            "seq": 10,
                            "b": [["60000.12345", "0.12345678"]],
                            "a": [["60001.12345", "0.23456789"]],
                        },
                    }
                    if self.key.channel == "book"
                    else {
                        "topic": f"publicTrade.{symbol}",
                        "type": "snapshot",
                        "data": [
                            {
                                "s": symbol,
                                "i": "startup-trade",
                                "S": "Buy",
                                "p": "60001.12345",
                                "v": "0.12345678",
                                "T": stamp,
                            }
                        ],
                    }
                )
                self._receive(
                    json.dumps(message).encode(),
                    "ws",
                    self.adapter.ws_endpoint(self.instrument, self.key),
                    self.epoch,
                )
                frame = self.queue.get_nowait()
                self.queued_bytes -= len(frame.payload)
                await self._process(frame)
            await asyncio.Event().wait()
        finally:
            await self._shutdown()


def test_live_starts_before_metadata_and_enrichment_does_not_relabel_shared_streams(
    tmp_path, monkeypatch
):
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()
        calls = []
        catalog = AdapterCatalog()
        registry = SubscriptionRegistry(
            catalog,
            supervisor_factory=BybitStartupSupervisor,
            lock_path=tmp_path / "collector",
        )

        async def fetch_reference(request, *, attempts):
            assert request.method == "GET"
            assert request.endpoint_id == adapter_catalog.REFERENCE_METADATA_URL
            assert attempts == 1
            calls.append(request.endpoint_id)
            entered.set()
            await release.wait()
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

        async def fetch_venue(request):
            spot = "https://api.bytick.com/v5/market/instruments-info?category=spot"
            linear = (
                "https://api.bytick.com/v5/market/instruments-info"
                "?category=linear&limit=1000"
            )
            assert request.method == "GET"
            assert request.endpoint_id in (spot, linear)
            calls.append(request.endpoint_id)
            return json.dumps(
                {
                    "retCode": 0,
                    "result": {
                        "category": "spot" if request.endpoint_id == spot else "linear",
                        "nextPageCursor": "",
                        "list": [
                            {
                                "symbol": candidate.native_symbol,
                                "baseCoin": "BTC",
                                "quoteCoin": "USDT",
                                "status": "Trading",
                                "priceFilter": {"tickSize": "0.00001"},
                                "lotSizeFilter": {
                                    "basePrecision": "0.00000001",
                                    "minOrderAmt": "0",
                                },
                            }
                        ]
                        if request.endpoint_id == spot
                        else [],
                    },
                }
            ).encode()

        monkeypatch.setattr(adapter_catalog, "fetch_public", fetch_reference)
        monkeypatch.setattr(transport, "fetch_public", fetch_venue)
        monkeypatch.setattr(
            "src.workstation.runtime.SubscriptionRegistry", lambda: registry
        )
        runtime = TerminalRuntime(state_dir=tmp_path, enable_live=True)
        try:
            await runtime.start()
            await asyncio.wait_for(entered.wait(), 5)
            candidate = next(
                item
                for item in runtime.source_instruments["live"]
                if item.venue == "bybit"
                and item.market_type == "spot"
                and item.base.ticker == "BTC"
            )
            instrument_id = str(candidate.instrument_id)
            assert runtime.source("live")["status"] == "ready"
            assert candidate.tick_size is None and candidate.lot_size is None
            session = await runtime.create("live", "live", instrument_id)

            async def populated_frame(owner):
                async with asyncio.timeout(5):
                    while True:
                        frame = await owner.frame()
                        if frame["book"] and frame["book"]["bids"]:
                            return frame
                        await asyncio.sleep(0.001)

            initial = await populated_frame(session)
            assert not release.is_set()
            assert initial["book"]["bids"][0]["price"] == "60000.12345"
            assert initial["selection"]["metadata_status"] == "streaming_only"
            assert (
                initial["selection"]["metadata_version"] == candidate.metadata_version
            )
            release.set()
            await runtime.metadata_task
            assert calls == [adapter_catalog.REFERENCE_METADATA_URL]
            assert runtime.source("live")["directory_state"] == "ready"
            assert catalog.instruments.get(instrument_id) == candidate
            assert (await session.frame())["selection"] == initial["selection"]
            # Startup verifies only Kraken. A deliberate named request enriches
            # Bybit without relabeling the already admitted streaming descriptor.
            await catalog.discover_venue("bybit")
            runtime._publish_live_catalog()
            assert len(calls) == 3
            assert catalog.instruments.get(instrument_id).metadata_status == "verified"
            assert (await session.frame())["selection"] == initial["selection"]

            # A recorder/other consumer can keep old trade metadata pinned while
            # the last old book owner leaves and a verified book starts.
            lease = await registry.acquire(
                "old-trade-owner",
                SubscriptionKey.for_instrument(candidate, channel="trades"),
            )
            await runtime.remove(session.id)
            upgraded = await runtime.create("live", "live", instrument_id)
            frame = await populated_frame(upgraded)
            assert frame["selection"]["metadata_status"] == "verified"
            assert (
                registry.describe(lease).instrument.metadata_status == "streaming_only"
            )
            market = await runtime.market_data(
                MarketDataRequest(
                    session_id=upgraded.id, generation=str(upgraded.generation)
                )
            )
            selected = next(
                item
                for item in market["instruments"]
                if item["instrument_id"] == instrument_id
            )
            book = next(
                item
                for item in market["books"]
                if item["key"]["instrument_id"] == instrument_id
            )
            assert selected["metadata_status"] == "verified"
            assert book["metadata_version"] == selected["metadata_version"]
            assert book["eligibility"]["eligible"] is True
        finally:
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("close_during_preparation", [False, True])
def test_live_catalog_and_frame_do_not_wait_for_synthetic_preparation(
    tmp_path, monkeypatch, close_during_preparation
):
    entered = threading.Event()
    release, finished = threading.Event(), threading.Event()
    original_inputs = DemoSource.inputs

    def held_inputs(source):
        # Pause inside the real full-scenario preparation, not a substitute
        # dataset or catalog method. Startup metadata remains available.
        entered.set()
        if not release.wait(15):
            raise RuntimeError("synthetic preparation was not released")
        try:
            yield from original_inputs(source)
        finally:
            finished.set()

    monkeypatch.setattr(DemoSource, "inputs", held_inputs)
    catalog = AdapterCatalog()
    catalog.seed_streaming()
    registry = SubscriptionRegistry(
        catalog,
        supervisor_factory=BybitStartupSupervisor,
        lock_path=tmp_path / "collector",
    )
    runtime = TerminalRuntime(state_dir=tmp_path, registry=registry)
    with (
        TestClient(create_app(runtime), base_url="http://127.0.0.1") as client,
        ThreadPoolExecutor(max_workers=1) as requests,
    ):
        try:
            assert entered.wait(5)
            assert runtime.source(runtime.demo_id)["status"] == "loading"
            assert not runtime.demo_ready.is_set()
            candidate = next(
                item
                for item in runtime.source_instruments["live"]
                if item.venue == "bybit"
                and item.market_type == "spot"
                and item.base.ticker == "BTC"
            )
            session = client.portal.call(
                runtime.create, "live", "live", str(candidate.instrument_id)
            )
            # Bound only the caller's wait: on regression, finally releases the
            # owned worker before waiting for HTTP or runtime cleanup to join.
            response = requests.submit(
                client.get, "/api/v1/instruments", params={"source_id": "live"}
            ).result(timeout=5)
            assert response.status_code == 200
            scoped = response.json()
            assert scoped["preferred_source_id"] == "live"
            assert {item["instrument_id"] for item in scoped["instruments"]} == {
                str(item.instrument_id) for item in runtime.source_instruments["live"]
            }
            assert (
                next(
                    item for item in scoped["sources"] if item["id"] == runtime.demo_id
                )["status"]
                == "loading"
            )
            response = requests.submit(
                client.get, f"/api/v1/sessions/{session.id}"
            ).result(timeout=5)
            assert response.status_code == 200
            assert response.json()["book"]["bids"][0]["price"] == "60000.12345"
            assert not release.is_set() and not finished.is_set()

            if close_during_preparation:
                closing = client.portal.start_task_soon(runtime.close)

                async def cancellation_requested():
                    async with asyncio.timeout(5):
                        while not runtime.demo_task.cancelling():
                            await asyncio.sleep(0)

                client.portal.call(cancellation_requested)
                assert not runtime.demo_task.done()
                assert not closing.done()
                assert not finished.is_set()
                release.set()
                closing.result(timeout=15)
                assert finished.is_set()
                assert runtime.demo_task.done()
            else:
                release.set()

                async def replay_ready():
                    await runtime.demo_task
                    assert finished.is_set()
                    assert runtime.source(runtime.demo_id)["status"] == "ready"
                    metadata = demo_source()
                    assert runtime.demo.descriptor.source_id == metadata.session_id
                    assert runtime.demo.descriptor.streams == metadata.streams
                    assert runtime.demo.duration_ns == 180_000_000_000
                    replay = await runtime.create("demo", runtime.demo_id)
                    initial = await replay.frame()
                    assert initial["book"]["bids"]
                    assert initial["replay"]["total_deliveries"] == str(
                        runtime.demo.total_deliveries
                    )
                    cursor = await replay.work(
                        lambda: replay.replay.cursor.delivery_index
                    )
                    await replay.work(replay.replay.seek_delivery, cursor)
                    restored = await replay.frame()
                    assert restored["book"] == initial["book"]
                    assert restored["replay"] == initial["replay"]

                client.portal.call(replay_ready)
        finally:
            release.set()
            client.portal.call(runtime.close)
            client.portal.call(registry.close)


def test_shutdown_joins_pending_metadata_enrichment(tmp_path, monkeypatch):
    async def scenario():
        entered, cancelling = asyncio.Event(), asyncio.Event()
        release, joined = asyncio.Event(), asyncio.Event()
        calls = []

        async def fetch(request, *, attempts):
            assert request.endpoint_id == adapter_catalog.REFERENCE_METADATA_URL
            assert request.method == "GET" and attempts == 1
            calls.append(request.endpoint_id)
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelling.set()
                await release.wait()
                joined.set()

        monkeypatch.setattr(adapter_catalog, "fetch_public", fetch)
        runtime = TerminalRuntime(state_dir=tmp_path, enable_live=True)
        try:
            await runtime.start()
            await asyncio.wait_for(entered.wait(), 5)
            assert runtime.source("live")["status"] == "ready"
            closing = asyncio.create_task(runtime.close())
            await asyncio.wait_for(cancelling.wait(), 5)
            assert not joined.is_set()
            assert not runtime.metadata_task.done()
            assert not closing.done()
            release.set()
            await asyncio.wait_for(closing, 5)
            assert joined.is_set()
            assert runtime.metadata_task.done()
            receipt = runtime.registry.catalog.discovery_receipts["kraken"]
            assert receipt.detail == "metadata_cancelled"
            assert receipt.settled_wall_ns is not None
            assert calls == [adapter_catalog.REFERENCE_METADATA_URL]
        finally:
            release.set()
            await runtime.close()

    asyncio.run(scenario())
