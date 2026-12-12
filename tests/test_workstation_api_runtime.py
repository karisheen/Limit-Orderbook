"""Real-source regressions for owner bootstrap, private creation and capture pins."""

import asyncio
import json
import threading
import time

import pytest

from src.workstation.adapter_catalog import AdapterCatalog
from src.workstation.adapters.base import wrap_decoded
from src.workstation.adapters.hyperliquid import HyperliquidAdapter
from src.workstation.demo import create_demo, demo_source
from src.workstation.demo_memory import MemoryReplaySource
from src.workstation.events import RawFrame, SegmentId
from src.workstation.ingestion import FeedSupervisor
from src.workstation.instruments import MetadataSnapshot
from src.workstation.runtime import ClientSession, RuntimeFailure, TerminalRuntime
from src.workstation.subscriptions import SubscriptionRegistry


class GenericSource:
    """Protocol consumer fixture deliberately has no concrete .batches member."""

    def __init__(self, source, entered=None, release=None):
        self.source = source
        self.descriptor = source.descriptor
        self.total_deliveries = source.total_deliveries
        self.entered, self.release = entered, release

    def iter_batches(self, **options):
        if self.entered is not None:
            self.entered.set()
            if not self.release.wait(10):
                raise RuntimeError("test owner was not released")
        return self.source.iter_batches(**options)

    def raw_frame(self, *args):
        return self.source.raw_frame(*args)

    def resolve_delivery(self, *args):
        return self.source.resolve_delivery(*args)

    def iter_checkpoints(self, **options):
        return self.source.iter_checkpoints(**options)


def offline_runtime(source, **options):
    runtime = TerminalRuntime(**options)
    runtime.demo = source
    runtime.demo_id = source.descriptor.source_id
    runtime.demo_ready.set()
    runtime.sources[runtime.demo_id] = {
        "id": runtime.demo_id,
        "mode": "demo",
        "label": "complete synthetic source",
        "status": "ready",
        "synthetic": True,
        "recording": False,
        "duration_ns": "180000000000",
        "streams": 24,
        "reasons": [],
    }
    return runtime


def test_catalog_worker_cache_bounds_scope_count_bytes_and_oversized_responses(
    memory_source, monkeypatch
):
    from dataclasses import replace

    async def scenario():
        runtime = offline_runtime(memory_source)
        instruments = tuple(
            {
                str(spec.instrument.instrument_id): spec.instrument
                for spec in memory_source.descriptor.streams
            }.values()
        )
        sources = tuple(runtime.sources.values())

        async def catalog(scope, selected):
            return await runtime._catalog_work(
                runtime._catalog_response, selected, sources, runtime.demo_id, scope
            )

        try:
            original, _etag = await catalog(None, instruments[:1])
            monkeypatch.setattr("src.workstation.runtime.CATALOG_CACHE_SCOPES", 2)
            monkeypatch.setattr(
                "src.workstation.runtime.CATALOG_CACHE_BYTES", 2 * len(original)
            )
            await catalog("a", instruments[:1])
            await catalog("b", instruments[:1])
            assert list(runtime._catalog_cache) == ["a", "b"]
            assert runtime._catalog_cache_bytes == 2 * len(original)
            changed = replace(
                instruments[0],
                metadata_version=instruments[0].metadata_version + "-new",
            )
            replacement, _etag = await catalog("a", (changed,))
            assert len(replacement) > len(original)
            # Two entries would fit the count limit but not the encoded byte cap.
            assert list(runtime._catalog_cache) == ["a"]
            assert runtime._catalog_cache_bytes == len(replacement)
            oversized, _etag = await catalog("large", instruments)
            assert len(oversized) > 2 * len(original)
            assert json.loads(oversized)["instruments"]
            assert "large" not in runtime._catalog_cache
            assert runtime._catalog_cache_bytes == len(replacement)
        finally:
            await runtime.close()

    asyncio.run(scenario())


class InitialSourceSupervisor(FeedSupervisor):
    """Production decoder/reducer, one immediate real-schema message, then quiet."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fixture_ready = asyncio.Event()

    async def run(self):
        self._running = True
        self._start_epoch(False)
        try:
            if self.key.channel == "book":
                message = {
                    "channel": "l2Book",
                    "data": {
                        "coin": self.instrument.native_symbol,
                        "time": 1700000000000,
                        "levels": [
                            [{"px": "60000", "sz": "1", "n": 1}],
                            [{"px": "60001", "sz": "2", "n": 1}],
                        ],
                    },
                }
            elif self.key.channel == "reference":
                message = {
                    "channel": "allMids",
                    "data": {"mids": {self.instrument.native_symbol: "60000.5"}},
                }
            elif self.key.channel == "context":
                spot = self.instrument.market_type == "spot"
                message = {
                    "channel": "activeSpotAssetCtx" if spot else "activeAssetCtx",
                    "data": {
                        "coin": self.instrument.native_symbol,
                        "ctx": (
                            {"markPx": "60000.5"}
                            if spot
                            else {
                                "markPx": "60000.5",
                                "oraclePx": "60000",
                                "funding": "0.0001",
                                "openInterest": "100",
                                "dayNtlVlm": "1000000",
                                "prevDayPx": "59000",
                                "premium": "0.00001",
                            }
                        ),
                    },
                }
            else:
                message = {
                    "channel": "trades",
                    "data": [
                        {
                            "coin": self.instrument.native_symbol,
                            "side": "B",
                            "px": "60001",
                            "sz": "0.1",
                            "time": 1700000000000,
                            "hash": "synthetic-runtime",
                            "tid": 1,
                        }
                    ],
                }
            self._receive(
                json.dumps(message).encode(),
                "ws",
                "wss://api.hyperliquid.xyz/ws",
                self.epoch,
            )
            frame = self.queue.get_nowait()
            self.queued_bytes -= len(frame.payload)
            await self._process(frame)
            self.fixture_ready.set()
            await asyncio.Event().wait()
        finally:
            await self._shutdown()


def live_runtime(tmp_path, *, instruments=None):
    if instruments is None:
        instruments = (
            next(
                spec.instrument
                for spec in demo_source().streams
                if spec.instrument.venue == "hyperliquid"
                and spec.instrument.base.ticker == "BTC"
            ),
        )
    instrument = instruments[0]
    catalog = AdapterCatalog()
    catalog.adapters["hyperliquid"] = HyperliquidAdapter()
    catalog.instruments.apply_metadata(
        MetadataSnapshot("runtime-fixture", 1, "synthetic", instruments)
    )
    registry = SubscriptionRegistry(
        catalog,
        supervisor_factory=InitialSourceSupervisor,
        lock_path=tmp_path / "collector",
    )
    runtime = TerminalRuntime(registry=registry)
    runtime.sources["live"] = {
        "id": "live",
        "mode": "live",
        "label": "native public source fixture",
        "status": "ready",
        "synthetic": False,
        "recording": False,
        "duration_ns": None,
        "streams": 2,
        "reasons": [],
    }
    return runtime, registry, instrument


@pytest.mark.parametrize("cancel_read", (False, True))
def test_frozen_live_market_projection_does_not_block_or_leak_owner_changes(
    tmp_path, monkeypatch, cancel_read
):
    from src.workstation import market_presentation as presentation
    from src.workstation.api import MarketDataRequest

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        entered, release = threading.Event(), threading.Event()
        captured = {}
        query = selection = None
        original_query = presentation.LiveMarketView.query

        def held_query(view, request):
            captured["expected"] = original_query(view, request)
            captured["view"] = view
            captured["thread"] = threading.current_thread().name
            entered.set()
            if not release.wait(10):
                raise RuntimeError("market projection was not released")
            return original_query(view, request)

        monkeypatch.setattr(presentation.LiveMarketView, "query", held_query)
        try:
            session = await runtime.create(
                "live", "live", str(instrument.instrument_id)
            )
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0.001)
            generation = str(session.generation)
            request = MarketDataRequest(session_id=session.id, generation=generation)
            query = asyncio.create_task(runtime.market_data(request))
            assert await asyncio.to_thread(entered.wait, 5)
            assert captured["thread"].startswith("terminal-catalog")
            assert captured["expected"]["trades"]
            assert session.actions.locked()
            assert not session.lock.locked()
            before = session.delivery
            feed = next(
                entry.supervisor
                for key, entry in registry._entries.items()
                if key.instrument_id == instrument.instrument_id
                and key.channel == "book"
            )
            for index in range(16):
                feed._receive(
                    json.dumps(
                        {
                            "channel": "l2Book",
                            "data": {
                                "coin": instrument.native_symbol,
                                "time": 1700000000001 + index,
                                "levels": [
                                    [{"px": "60000", "sz": str(index + 2), "n": 1}],
                                    [{"px": "60001", "sz": "2", "n": 1}],
                                ],
                            },
                        }
                    ).encode(),
                    "ws",
                    "wss://api.hyperliquid.xyz/ws",
                    feed.epoch,
                )
                raw = feed.queue.get_nowait()
                feed.queued_bytes -= len(raw.payload)
                await feed._process(raw)
            async with asyncio.timeout(5):
                while session.delivery < before + 16 or session.live_bytes:
                    await asyncio.sleep(0.001)
            await session.work(session.trade_history.prune_through, session.delivery, 0)
            assert not session.trade_history.admitted
            assert captured["view"].trade_history.admitted
            assert (await session.frame())["book"]["bids"][0]["quantity"] == "17"
            assert session.telemetry["overflows"] == 0
            assert not query.done()

            async def select():
                async with session.actions:
                    return await runtime.select(
                        session, generation, str(instrument.instrument_id)
                    )

            selection = asyncio.create_task(select())
            await asyncio.sleep(0)
            assert not selection.done()
            assert str(session.generation) == generation
            if cancel_read:
                query.cancel()
                await asyncio.sleep(0)
                assert not query.done()
                assert session.actions.locked()
            release.set()
            if cancel_read:
                results = await asyncio.gather(query, return_exceptions=True)
                assert isinstance(results[0], asyncio.CancelledError)
            else:
                result = await query
                assert result == captured["expected"]
                assert result["highwater"] == str(captured["view"].highwater)
                assert result["generation"] == generation
                assert result["books"][0]["bids"][0]["quantity"] == "1"
            await selection
            assert str(session.generation) != generation
            with pytest.raises(RuntimeFailure) as stale:
                await runtime.market_data(request)
            assert stale.value.status == 409
        finally:
            release.set()
            await asyncio.gather(
                *(task for task in (query, selection) if task is not None),
                return_exceptions=True,
            )
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("route", ("frame", "market"))
def test_native_http_encoding_is_off_loop_and_preserves_completed_snapshot(
    tmp_path, monkeypatch, route
):
    from copy import deepcopy

    import httpx

    import src.workstation.api as api

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        entered, release = threading.Event(), threading.Event()
        captured = {}
        response_task = None
        original_response = api.JSONResponse
        try:
            session = await runtime.create(
                "live", "live", str(instrument.instrument_id)
            )
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0.001)
            generation = str(session.generation)

            class HeldResponse(original_response):
                def __init__(self, content, *args, **kwargs):
                    if content.get("session_id") == session.id:
                        captured["body"] = deepcopy(content)
                        captured["thread"] = threading.current_thread().name
                        entered.set()
                        if not release.wait(10):
                            raise RuntimeError("response encoder was not released")
                    super().__init__(content, *args, **kwargs)

            monkeypatch.setattr(api, "JSONResponse", HeldResponse)
            transport = httpx.ASGITransport(app=api.create_app(runtime))
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                response_task = asyncio.create_task(
                    client.get("/api/v1/sessions/" + session.id)
                    if route == "frame"
                    else client.post(
                        "/api/v1/market-data",
                        json={"session_id": session.id, "generation": generation},
                    )
                )
                assert await asyncio.to_thread(entered.wait, 5)
                assert captured["thread"].startswith("terminal-catalog")
                assert not session.lock.locked()
                async with asyncio.timeout(5):
                    health = await client.get("/health/live")
                assert health.status_code == 200
                assert health.json() == {"live": True}
                before = session.delivery
                feed = next(
                    entry.supervisor
                    for key, entry in registry._entries.items()
                    if key.instrument_id == instrument.instrument_id
                    and key.channel == "book"
                )
                for index in range(16):
                    feed._receive(
                        json.dumps(
                            {
                                "channel": "l2Book",
                                "data": {
                                    "coin": instrument.native_symbol,
                                    "time": 1700000000001 + index,
                                    "levels": [
                                        [{"px": "60000", "sz": str(index + 2), "n": 1}],
                                        [{"px": "60001", "sz": "2", "n": 1}],
                                    ],
                                },
                            }
                        ).encode(),
                        "ws",
                        "wss://api.hyperliquid.xyz/ws",
                        feed.epoch,
                    )
                    raw = feed.queue.get_nowait()
                    feed.queued_bytes -= len(raw.payload)
                    await feed._process(raw)
                async with asyncio.timeout(5):
                    while session.delivery < before + 16 or session.live_bytes:
                        await asyncio.sleep(0.001)
                fresh = await session.frame()
                assert isinstance(fresh, dict)
                assert fresh["book"]["bids"][0]["quantity"] == "17"
                assert session.telemetry["overflows"] == 0
                assert not response_task.done()
                # The already captured response belongs to its original
                # generation, even if selection/source evidence changes before
                # its independent encoder runs.
                async with session.actions:
                    await runtime.select(
                        session, generation, str(instrument.instrument_id)
                    )
                runtime.sources["live"]["reasons"].append("later-source-evidence")
                assert str(session.generation) != generation
                release.set()
                response = await response_task
                assert response.status_code == 200
                assert response.headers["content-type"] == "application/json"
                assert response.json() == captured["body"]
                assert response.json()["generation"] == generation
                if route == "frame":
                    assert (
                        "later-source-evidence"
                        not in response.json()["source"]["reasons"]
                    )
                direct = await runtime.market_data(
                    api.MarketDataRequest(
                        session_id=session.id, generation=str(session.generation)
                    )
                )
                assert isinstance(direct, dict)
        finally:
            release.set()
            if response_task is not None:
                await asyncio.gather(response_task, return_exceptions=True)
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("cutover", ("select", "close"))
@pytest.mark.parametrize("cancel_read", (False, True))
def test_cold_paper_history_does_not_block_native_owner_and_fences_lifecycle(
    tmp_path, monkeypatch, cutover, cancel_read
):
    from src.workstation.api import PaperRunsRequest

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        entered, release = threading.Event(), threading.Event()
        history = change = None
        reader_threads = []
        closed_threads = []
        original = runtime._paper_run_history

        def held_history(limit):
            reader_threads.append(threading.get_ident())
            entered.set()
            if not release.wait(10):
                raise RuntimeError("historical reader was not released")
            return original(limit)

        monkeypatch.setattr(runtime, "_paper_run_history", held_history)
        try:
            session = await runtime.create(
                "live", "live", str(instrument.instrument_id)
            )
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0.001)
            generation = str(session.generation)
            owner_thread = await session.work(threading.get_ident)
            request = PaperRunsRequest(session_id=session.id, generation=generation)
            history = asyncio.create_task(runtime.paper_runs(request))
            assert await asyncio.to_thread(entered.wait, 5)
            assert owner_thread != reader_threads[0]
            assert session.actions.locked()
            assert not session.lock.locked()
            before = session.delivery
            feed = next(
                entry.supervisor
                for key, entry in registry._entries.items()
                if key.instrument_id == instrument.instrument_id
                and key.channel == "book"
            )
            for index in range(64):
                feed._receive(
                    json.dumps(
                        {
                            "channel": "l2Book",
                            "data": {
                                "coin": instrument.native_symbol,
                                "time": 1700000000001 + index,
                                "levels": [
                                    [{"px": "60000", "sz": str(index + 2), "n": 1}],
                                    [{"px": "60001", "sz": "2", "n": 1}],
                                ],
                            },
                        }
                    ).encode(),
                    "ws",
                    "wss://api.hyperliquid.xyz/ws",
                    feed.epoch,
                )
                raw = feed.queue.get_nowait()
                feed.queued_bytes -= len(raw.payload)
                await feed._process(raw)
            async with asyncio.timeout(5):
                while session.delivery < before + 64 or session.live_bytes:
                    await asyncio.sleep(0.001)
            frame = await session.frame()
            assert frame["book"]["bids"][0]["quantity"] == "65"
            assert session.telemetry["overflows"] == 0
            assert session.status == "live"
            assert not history.done()

            async def select():
                async with session.actions:
                    return await runtime.select(
                        session, generation, str(instrument.instrument_id)
                    )

            change = asyncio.create_task(
                select() if cutover == "select" else runtime.remove(session.id)
            )
            await asyncio.sleep(0)
            assert not change.done()
            assert str(session.generation) == generation
            assert not session.closed
            if cancel_read:
                history.cancel()
                await asyncio.sleep(0)
                assert not history.done()
                assert session.actions.locked()
            release.set()
            if cancel_read:
                result = await asyncio.gather(history, return_exceptions=True)
                assert isinstance(result[0], asyncio.CancelledError)
            else:
                result = await history
                assert result["session_id"] == session.id
                assert result["generation"] == generation
                assert int(result["delivery_index"]) >= before + 64
                assert result["runs"] == []
            await change
            if cutover == "select":
                assert str(session.generation) != generation
                with pytest.raises(RuntimeFailure) as stale:
                    await runtime.paper_runs(request)
                assert stale.value.status == 409
            else:
                assert session.closed
                assert session.id not in runtime.sessions

            reader = runtime._paper_history_store
            assert reader is not None
            original_close = reader.close

            def close_reader():
                closed_threads.append(threading.get_ident())
                original_close()

            monkeypatch.setattr(reader, "close", close_reader)
        finally:
            release.set()
            await asyncio.gather(
                *(task for task in (history, change) if task is not None),
                return_exceptions=True,
            )
            await runtime.close()
            await registry.close()
        assert closed_threads == reader_threads
        assert runtime._paper_history_store is None

    asyncio.run(scenario())


def test_live_initial_deliveries_and_quiet_join_preserve_truthful_history(tmp_path):
    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        try:
            first = await runtime.create("live", "live", str(instrument.instrument_id))
            # Acquisition need not wait for a quiet trade channel. Wait for both
            # actual fixture transactions to finish the asynchronous observer.
            async with asyncio.timeout(5):
                while first.delivery < 4:
                    await asyncio.sleep(0.001)
            initial = await first.frame()
            assert initial["health"]["ready"] is True
            assert initial["book"]["bids"][0]["price"] == "60000"
            assert len(initial["analytics"]["tape"]) == 1
            assert first.delivery >= 4  # Both source changes and actual data messages.
            second = await runtime.create("live", "live", str(instrument.instrument_id))
            joined = await second.frame()
            assert joined["health"]["ready"] is True
            assert joined["book"]["asof"] == initial["book"]["asof"]
            assert (
                joined["analytics"]["tape"] == []
            )  # No invented historical trade delivery.
            assert second.delivery == 0
            assert any(
                metric["value"] is not None for metric in joined["analytics"]["metrics"]
            )
            assert all(status.reference_count == 2 for status in registry.snapshot())
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("boundary", ("count", "bytes"))
def test_live_history_retention_evicts_oldest_and_presents_latest_without_future_events(
    tmp_path, boundary
):
    import httpx

    from src.workstation.api import create_app

    count_limit, byte_limit = 4096, 8 * 1024 * 1024
    events_per_delivery = 1 if boundary == "count" else 512

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        try:
            first = await runtime.create("live", "live", str(instrument.instrument_id))
            async with asyncio.timeout(5):
                while first.delivery < 4:
                    await asyncio.sleep(0.001)
            # A quiet join starts with real book state but no invented history.
            session = await runtime.create(
                "live", "live", str(instrument.instrument_id)
            )
            assert session.delivery == 0
            spec = next(
                spec for spec in session.streams if spec.key.channel == "trades"
            )
            adapter = HyperliquidAdapter()
            clock = session.live_clock.reading
            assert clock is not None

            def batch(delivery):
                # Fake only received wire data; retain the native decoder,
                # envelopes, live observer, analytics and API serialization.
                raw = RawFrame(
                    "history-retention",
                    spec.stream_id,
                    "history-trades",
                    1,
                    clock.clock_id,
                    delivery,
                    1700000000000000000 + delivery,
                    clock.mono_ns + delivery,
                    "ws",
                    adapter.ws_endpoint(instrument, spec.key),
                    json.dumps(
                        {
                            "channel": "trades",
                            "data": [
                                {
                                    "coin": instrument.native_symbol,
                                    "side": "B",
                                    "px": "60001",
                                    "sz": "0.1",
                                    "time": 1700000000000 + delivery,
                                    "tid": delivery * 1000 + index,
                                    "hash": f"history-{delivery}-{index}",
                                }
                                for index in range(events_per_delivery)
                            ],
                        }
                    ).encode(),
                )
                decoded = adapter.decode(raw, instrument, spec.key)
                assert decoded.error is None, decoded.error
                events = wrap_decoded(
                    raw,
                    instrument,
                    spec.key,
                    decoded,
                    SegmentId("history-retention"),
                    "ws_snapshot",
                )
                assert len(events) == events_per_delivery
                return events

            def fill_history():
                sizes = []

                def apply(events):
                    sizes.append(len(repr(events)))
                    session._apply_live(events, session.live_books, sizes[-1])
                    assert len(session.history) <= count_limit
                    assert session.history_bytes <= byte_limit
                    assert session.history[-1].delivery_index == session.delivery
                    assert session.history[-1].events == events

                while True:
                    events = batch(session.delivery + 1)
                    size = len(repr(events))
                    assert size < byte_limit
                    if boundary == "count":
                        # Ensure this really exercises the delivery-count bound,
                        # not an earlier byte eviction.
                        assert session.history_bytes + size < byte_limit
                        at_boundary = session.delivery == count_limit
                    else:
                        assert session.delivery < count_limit
                        at_boundary = session.history_bytes + size > byte_limit
                    if at_boundary:
                        break
                    apply(events)

                assert session.history_floor == 1
                assert session.history[0].delivery_index == 1
                assert len(session.history) == session.delivery
                assert session.history_bytes == sum(sizes)
                if boundary == "count":
                    assert len(session.history) == count_limit
                else:
                    assert session.history_bytes <= byte_limit
                    assert session.history_bytes + size > byte_limit

                apply(events)
                assert session.history_floor > 1
                # Continue after overflow: retaining latest is an ongoing
                # guarantee, not just a one-time eviction.
                apply(batch(session.delivery + 1))
                apply(batch(session.delivery + 1))
                retained_bytes = sum(sizes)
                evicted = 0
                while len(sizes) - evicted > count_limit or retained_bytes > byte_limit:
                    retained_bytes -= sizes[evicted]
                    evicted += 1
                assert session.history_floor == evicted + 1
                assert [entry.delivery_index for entry in session.history] == list(
                    range(evicted + 1, session.delivery + 1)
                )
                assert list(session.history_sizes) == sizes[evicted:]
                assert session.history_bytes == retained_bytes
                if boundary == "count":
                    assert evicted == 3
                    assert len(session.history) == count_limit
                else:
                    assert len(session.history) < count_limit
                for entry in session.history:
                    assert all(
                        event.ingest_ordinal == entry.delivery_index
                        for event in entry.events
                    )

            async with session.lock:
                await session.work(fill_history)

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app(runtime)),
                base_url="http://127.0.0.1",
            ) as client:

                async def history(start, end):
                    response = await client.get(
                        "/api/v1/history",
                        params={
                            "session_id": session.id,
                            "generation": str(session.generation),
                            "start_delivery": start,
                            "end_delivery": end,
                            "limit": 1000,
                        },
                    )
                    assert response.status_code == 200
                    result = response.json()
                    assert result["generation"] == str(session.generation)
                    assert result["cursor"] == str(session.delivery)
                    return result

                def assert_delivery(result, delivery):
                    events = result["events"]
                    assert len(events) == events_per_delivery
                    assert [event["payload"]["trade_id"] for event in events] == [
                        str(delivery * 1000 + index)
                        for index in range(events_per_delivery)
                    ]
                    assert all(
                        event["ingest_ordinal"] == str(delivery)
                        and event["key"]["instrument_id"]
                        == str(instrument.instrument_id)
                        and event["payload"]["price"] == "60001"
                        and event["payload"]["quantity"] == "0.1"
                        for event in events
                    )

                floor = session.history_floor
                assert 1 < floor < session.delivery
                lost_prefix = await history(1, floor)
                assert_delivery(lost_prefix, floor)
                assert lost_prefix["truncated"] is True
                evicted_only = await history(1, floor - 1)
                assert evicted_only["events"] == []
                assert evicted_only["truncated"] is True

                # Later retained batches must not leak into a bounded query.
                bounded = await history(floor, floor)
                assert_delivery(bounded, floor)
                assert bounded["truncated"] is False
                assert bounded["events"] == lost_prefix["events"]

                latest = await history(session.delivery, 10**18)
                assert_delivery(latest, session.delivery)
                assert latest["truncated"] is False
                future = await history(session.delivery + 1, 10**18)
                assert future["events"] == []
                assert future["truncated"] is False
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_live_failed_initialization_releases_temporary_sink_and_owners(
    tmp_path, monkeypatch
):
    def fail(self, *args):
        raise ValueError("deliberate observer configuration rejection")

    monkeypatch.setattr(ClientSession, "_initialize_live", fail)

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        try:
            with pytest.raises(ValueError):
                await runtime.create("live", "live", str(instrument.instrument_id))
            assert runtime.sessions == {}
            assert runtime.reservations == 0
            assert registry.snapshot() == ()
            assert registry._processed_sinks == []
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_creation_is_private_capacity_reserved_and_generic_source_supported(
    memory_source,
):
    async def scenario():
        entered, release = threading.Event(), threading.Event()
        runtime = offline_runtime(
            GenericSource(memory_source, entered, release), max_sessions=1
        )
        creator = asyncio.create_task(runtime.create())
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            assert runtime.sessions == {}
            assert runtime.reservations == 1
            with pytest.raises(RuntimeFailure) as failure:
                await runtime.create()
            assert failure.value.status == 503
            await runtime.remove("unpublished-id")
            release.set()
            session = await creator
            frame = await session.frame()
            assert frame["book"] is not None
            assert frame["replay"]["total_deliveries"] == str(
                memory_source.total_deliveries
            )
            assert runtime.reservations == 0
        finally:
            release.set()
            await asyncio.gather(creator, return_exceptions=True)
            await runtime.close()

    asyncio.run(scenario())


def test_shutdown_joins_private_initializer_before_executor_disposal(memory_source):
    async def scenario():
        entered, release = threading.Event(), threading.Event()
        runtime = offline_runtime(GenericSource(memory_source, entered, release))
        creator = asyncio.create_task(runtime.create())
        assert await asyncio.to_thread(entered.wait, 5)
        closing = asyncio.create_task(runtime.close())
        await asyncio.sleep(0)
        assert not closing.done()
        release.set()
        await closing
        outcome = await asyncio.gather(creator, return_exceptions=True)
        assert isinstance(outcome[0], asyncio.CancelledError)
        assert runtime.sessions == {} and runtime.reservations == 0
        assert not runtime.initializers

    asyncio.run(scenario())


def test_reaper_preserves_active_owner_and_refreshes_completed_access(memory_source):
    async def scenario():
        runtime = offline_runtime(memory_source, orphan_seconds=1)
        try:
            session = await runtime.create()
            cutoff = time.monotonic()
            async with session.activity(), session.lock:
                session.last_access = cutoff - 10
                await runtime.remove(session.id, idle_before=cutoff)
                assert session.id in runtime.sessions
            await runtime.remove(session.id, idle_before=cutoff)
            assert session.id in runtime.sessions
            session.last_access = cutoff - 10
            await runtime.remove(session.id, idle_before=cutoff)
            assert session.id not in runtime.sessions
        finally:
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "replacement,active", [(False, False), (True, False), (False, True), (True, True)]
)
def test_catalog_capture_identity_never_substitutes_removed_or_replaced_capture(
    tmp_path, replacement, active
):
    async def scenario():
        with await create_demo(tmp_path / "original", duration_seconds=1) as capture:
            path = capture.reader.path
        with await create_demo(tmp_path / "replacement", duration_seconds=2) as capture:
            replacement_path = capture.reader.path
        runtime = TerminalRuntime(captures=(path,))
        try:
            await runtime.start()
            await runtime.demo_task
            source_id = next(
                key
                for key, value in runtime.sources.items()
                if value["mode"] == "replay"
            )
            session = await runtime.create("replay", source_id) if active else None
            path.rename(path.with_name("moved-original"))
            if replacement:
                replacement_path.rename(path)
            with pytest.raises(RuntimeFailure) as failure:
                if active:
                    await session.frame()
                else:
                    await runtime.create("replay", source_id)
            assert failure.value.status == 503
            assert runtime.sources[source_id]["status"] == "unavailable"
            assert runtime.reservations == 0
            if active:
                unavailable = await session.frame()
                assert unavailable["status"] == "unavailable"
                assert unavailable["book"] is None and unavailable["analytics"] is None
            else:
                assert runtime.sessions == {}
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_failed_websocket_handshake_releases_session_and_live_owners(tmp_path):
    from src.workstation.api import create_app

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        try:
            session = await runtime.create(
                "live", "live", str(instrument.instrument_id)
            )
            app = create_app(runtime)

            async def receive():
                return {"type": "websocket.connect"}

            async def disconnected_send(message):
                assert message["type"] == "websocket.accept"
                raise OSError("peer disconnected during handshake")

            scope = {
                "type": "websocket",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "scheme": "ws",
                "path": "/api/v1/stream",
                "root_path": "",
                "query_string": f"session_id={session.id}".encode(),
                "headers": [
                    (b"host", b"127.0.0.1"),
                    (b"origin", b"http://127.0.0.1:8000"),
                ],
                "server": ("127.0.0.1", 8000),
                "client": ("127.0.0.1", 23456),
                "subprotocols": [],
                "state": {},
            }
            with pytest.raises(OSError):
                await app(scope, receive, disconnected_send)
            assert runtime.sessions == {}
            assert registry.snapshot() == ()
            assert registry._processed_sinks == []
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_level_cancelled_websocket_joins_workers_and_preserves_other_live_owner(
    tmp_path,
):
    import anyio

    from src.workstation.api import create_app

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        release_worker = threading.Event()
        worker_started = threading.Event()
        worker_finished = threading.Event()
        owner_task = None
        try:
            session = await runtime.create(
                "live", "live", str(instrument.instrument_id)
            )
            key = next(
                spec.key for spec in session.streams if spec.key.channel == "book"
            )
            independent = await registry.acquire("independent-headless-owner", key)
            frame_sent = anyio.Event()
            receives = asyncio.Queue()
            receives.put_nowait({"type": "websocket.connect"})

            def bounded_history_operation():
                result = session._history(0, 10**18, 100)
                worker_started.set()
                try:
                    if not release_worker.wait(10):
                        raise RuntimeError("history worker was not released")
                    return result
                finally:
                    worker_finished.set()

            async def run_owned_history():
                async with session.activity(), session.lock:
                    await session.work(bounded_history_operation)

            owner_task = asyncio.create_task(run_owned_history())
            assert await asyncio.to_thread(worker_started.wait, 5)

            async def receive():
                return await receives.get()

            async def send(message):
                if message["type"] == "websocket.send":
                    frame_sent.set()
                    await asyncio.Event().wait()

            scope = {
                "type": "websocket",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "scheme": "ws",
                "path": "/api/v1/stream",
                "root_path": "",
                "query_string": f"session_id={session.id}".encode(),
                "headers": [
                    (b"host", b"127.0.0.1"),
                    (b"origin", b"http://127.0.0.1:8000"),
                ],
                "server": ("127.0.0.1", 8000),
                "client": ("127.0.0.1", 23456),
                "subprotocols": [],
                "state": {},
            }
            app = create_app(runtime)
            async with anyio.create_task_group() as group:
                group.start_soon(app, scope, receive, send)
                await frame_sent.wait()
                group.cancel_scope.cancel()
                release_worker.set()
            await owner_task
            assert worker_finished.is_set()
            assert runtime.sessions == {}
            assert session.closed and session.active_work == 0
            assert session.live_task is not None and session.live_task.done()
            assert registry._processed_sinks == []
            retained = registry.snapshot()
            assert len(retained) == 1
            assert retained[0].key == independent.key
            assert retained[0].reference_count == 1
            await registry.release(independent.lease_id)
            assert registry.snapshot() == ()
        finally:
            release_worker.set()
            if owner_task is not None:
                await asyncio.gather(owner_task, return_exceptions=True)
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_busy_presentation_keeps_completed_evidence_but_fences_generation(
    memory_source,
):
    async def scenario():
        runtime = offline_runtime(memory_source)
        try:
            session = await runtime.create("demo")
            first = await session.frame()
            assert first["book"] is not None and first["replay"] is not None
            async with session.lock:
                busy = await session.frame()
                assert busy["book"] == first["book"]
                assert busy["analytics"] == first["analytics"]
                assert busy["replay"] == first["replay"]
                assert busy["status"] == "paused"
                assert not busy["health"]["ready"]
                assert "last_completed_presentation" in busy["health"]["reasons"]
                identity = session.source_identity
                session.source_identity += ":replacement"
                replaced = await session.frame()
                assert replaced["book"] is None
                assert replaced["analytics"] is None
                assert not replaced["health"]["ready"]
                session.source_identity = identity
                for status in ("seeking", "unavailable", "error"):
                    session.status = status
                    invalid = await session.frame()
                    assert invalid["book"] is None
                    assert invalid["analytics"] is None
                    assert invalid["replay"] is None
                session.status = "paused"
                session.generation += 1
                changed = await session.frame()
                assert changed["book"] is None
                assert changed["analytics"] is None
                assert changed["replay"] is None
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_bounded_frames_preserve_native_depth_costs_and_complete_metrics():
    from src.workstation.api import CostRequest
    from src.workstation.projection import RecordingProjection
    from src.workstation.recording import RecordedBatch
    from src.workstation.replay import ReplaySourceDescriptor

    spec = next(
        item
        for item in demo_source().streams
        if item.instrument.venue == "coinbase"
        and item.instrument.base.ticker == "BTC"
        and item.key.channel == "book"
    )
    projection = RecordingProjection((spec,))
    batches, frames = [], {}
    for ordinal in (1, 2):
        updates = (
            [
                {
                    "side": side,
                    "price_level": str(price),
                    "new_quantity": "1",
                    "event_time": "2025-01-01T00:00:00Z",
                }
                for side, prices in (
                    ("bid", range(60000, 59750, -1)),
                    ("offer", range(60001, 60251)),
                )
                for price in prices
            ]
            if ordinal == 1
            else [
                {
                    "side": "bid",
                    "price_level": str(price),
                    "new_quantity": "2",
                    "event_time": "2025-01-01T00:01:00Z",
                }
                for price in range(60000, 59900, -1)
            ]
        )
        frame = RawFrame(
            "presentation-fixture",
            spec.stream_id,
            "connection",
            1,
            "presentation-clock",
            ordinal,
            1735689600000000000 + (ordinal - 1) * 60_000_000_000,
            1_000_000_000 + (ordinal - 1) * 60_000_000_000,
            "ws",
            "wss://advanced-trade-ws.coinbase.com",
            json.dumps(
                {
                    "channel": "l2_data",
                    "sequence_num": ordinal - 1,
                    "events": [
                        {
                            "type": "snapshot" if ordinal == 1 else "update",
                            "product_id": spec.instrument.native_symbol,
                            "updates": updates,
                        }
                    ],
                }
            ).encode(),
        )
        events = projection.process_raw(
            frame, segment_id=SegmentId("ws-1"), source_mode="ws_delta"
        )
        batches.append(RecordedBatch(ordinal, events))
        frames[(str(spec.stream_id), ordinal)] = frame
    source = MemoryReplaySource(
        ReplaySourceDescriptor(
            "presentation-fixture",
            (spec,),
            synthetic=True,
            provenance="synthetic full-depth presentation regression",
        ),
        tuple(batches),
        frames,
        {
            (event.ingest_ordinal, event.event_index): batch.delivery_index
            for batch in batches
            for event in batch.events
        },
        60_000_000_000,
    )

    async def scenario():
        runtime = offline_runtime(source)
        try:
            session = await runtime.create(
                instrument_id=str(spec.instrument.instrument_id)
            )
            frame = await session.frame()
            assert len(frame["book"]["bids"]) == len(frame["book"]["asks"]) == 100
            assert frame["book"]["asks"][-1]["price"] == "60100"
            assert frame["book"]["presentation"] == {
                "depth_limit": 100,
                "bids_omitted": 150,
                "asks_omitted": 150,
            }
            assert frame["book"]["quality"]["coverage"]["retained_ask_levels"] == "250"
            assert len(frame["analytics"]["display_evidence"]) == 100
            assert frame["analytics"]["presentation"]["evidence_omitted"] == 200
            metric = next(
                item
                for item in frame["analytics"]["metrics"]
                if item["name"] == "displayed_replenishment"
            )
            assert metric["value"] == "100"
            request = CostRequest(
                session_id=session.id,
                generation=str(session.generation),
                side="buy",
                base_quantity="150",
                fee_bps="0",
                fee_provenance="Explicit regression assumption",
                fee_date="2025-01-01",
            )
            result = await session.work(session._costs, request)
            assert result["estimate"]["filled_base_quantity"] == "150"
            assert result["estimate"]["unfilled_base_quantity"] == "0"
            assert result["estimate"]["notional_quote"] == "9011325"
            assert result["estimate"]["partial"] is False
            assert result["estimate"]["consumed_levels"][-1]["price"] == "60150"
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_live_suspended_peer_does_not_reject_active_selection(tmp_path):
    from dataclasses import replace

    async def scenario():
        active = next(
            spec.instrument
            for spec in demo_source().streams
            if spec.instrument.venue == "hyperliquid"
            and spec.instrument.base.ticker == "BTC"
        )
        suspended = replace(
            next(
                spec.instrument
                for spec in demo_source().streams
                if spec.instrument.venue == "binance-global"
                and spec.instrument.base.ticker == "BTC"
            ),
            status="suspended",
        )
        runtime, registry, _ = live_runtime(tmp_path, instruments=(active, suspended))
        try:
            session = await runtime.create("live", "live", str(active.instrument_id))
            assert session.instrument_id == active.instrument_id
            assert suspended.instrument_id not in {
                status.key.instrument_id for status in registry.snapshot()
            }
            with pytest.raises(ValueError, match="product_suspended"):
                await runtime.create("live", "live", str(suspended.instrument_id))
            assert tuple(runtime.sessions) == (session.id,)
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_native_primary_is_exact_kraken_pair_without_implicit_context(tmp_path):
    from src.workstation.adapters.kraken import KrakenAdapter

    class QuietSupervisor(FeedSupervisor):
        async def run(self):
            self._running = True
            self._start_epoch(False)
            try:
                await asyncio.Event().wait()
            finally:
                await self._shutdown()

    async def scenario():
        metadata = KrakenAdapter().parse_metadata(
            json.dumps(
                {
                    "error": [],
                    "result": {
                        "BTCUSD": {
                            "wsname": "BTC/USD",
                            "base": "BTC",
                            "quote": "USD",
                            "lot_decimals": 8,
                            "pair_decimals": 2,
                            "tick_size": "0.01",
                            "status": "online",
                        }
                    },
                }
            ).encode(),
            fetch_wall_ns=1_700_000_000_000_000_000,
        )
        (reference,) = metadata.instruments
        assert reference.instrument_id == "kraken:spot-v2:spot:BTC/USD"
        unrelated = next(
            spec.instrument
            for spec in demo_source().streams
            if spec.instrument.venue == "hyperliquid"
        )
        runtime, registry, _ = live_runtime(
            tmp_path, instruments=(reference, unrelated)
        )
        registry._factory = QuietSupervisor
        try:
            session = await runtime.create("live", "live", reference.instrument_id)
            frame = await session.frame()
            assert frame["selection"] == {
                "instrument_id": reference.instrument_id,
                "metadata_status": reference.metadata_status,
                "metadata_version": reference.metadata_version,
                "comparison_ids": [],
                "context_ids": [],
            }
            assert {status.key for status in registry.snapshot()} == runtime._live_keys(
                reference.instrument_id
            )
            assert {spec.key.channel for spec in session.streams} == {"book", "trades"}
            assert len(frame["market_readiness"]) == 1
            row = frame["market_readiness"][0]
            assert row["instrument_id"] == reference.instrument_id
            assert not row["book"]["eligible"] and not row["trades"]["eligible"]
            before = (session.generation, session.streams, session.source_identity)
            with pytest.raises(ValueError):
                await runtime.compare(
                    session,
                    str(session.generation),
                    reference.instrument_id,
                    True,
                    "context",
                )
            assert (
                session.generation,
                session.streams,
                session.source_identity,
            ) == before
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("refusal", ("blocked", "suspended", "unsupported"))
def test_rejected_primary_and_peer_leave_owned_primary_unchanged(tmp_path, refusal):
    from dataclasses import replace

    async def scenario():
        primary = next(
            spec.instrument
            for spec in demo_source().streams
            if spec.instrument.venue == "hyperliquid"
            and spec.instrument.base.ticker == "BTC"
        )
        peer = replace(
            primary,
            instrument_id="hyperliquid:perp:perpetual:REFUSED",
            native_symbol="REFUSED",
            **(
                {"status": refusal}
                if refusal == "suspended"
                else {"data_access": refusal}
            ),
        )
        runtime, registry, _ = live_runtime(tmp_path, instruments=(primary, peer))
        try:
            session = await runtime.create("live", "live", primary.instrument_id)
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0.001)
            before = (
                session.generation,
                session.source_identity,
                session.engine,
                session.paper,
                tuple(session.history),
                session.streams,
            )
            for operation in (
                runtime.select(session, str(session.generation), peer.instrument_id),
                runtime.compare(
                    session, str(session.generation), peer.instrument_id, True
                ),
            ):
                with pytest.raises(ValueError, match=refusal):
                    await operation
                assert (
                    session.generation,
                    session.source_identity,
                    session.engine,
                    session.paper,
                    tuple(session.history),
                    session.streams,
                ) == before
                assert session.status == "live"
                assert all(
                    status.key.instrument_id == primary.instrument_id
                    for status in registry.snapshot()
                )
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_explicit_peer_and_context_preserve_primary_and_expose_owned_analytics(
    tmp_path,
):
    from src.workstation.api import (
        ContextRequest,
        PaperConfigureRequest,
        PaperOrderInput,
    )

    async def scenario():
        instruments = tuple(
            next(
                spec.instrument
                for spec in demo_source().streams
                if spec.instrument.venue == "hyperliquid"
                and spec.instrument.base.ticker == ticker
            )
            for ticker in ("BTC", "ETH")
        )
        runtime, registry, primary = live_runtime(tmp_path, instruments=instruments)
        try:
            session = await runtime.create("live", "live", primary.instrument_id)
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0.001)
            generation, source, engine, paper = (
                session.generation,
                session.source_identity,
                session.engine,
                session.paper,
            )
            prefix = tuple(session.history)
            primary_streams = session.streams
            identity = {"session_id": session.id, "generation": str(generation)}
            await session.work(
                session._paper_configure,
                PaperConfigureRequest(
                    **identity, **_perpetual_api_configuration(primary)
                ),
            )
            opened = await session.work(
                session._paper_order,
                PaperOrderInput(**identity, side="buy", quantity="0.1"),
            )
            assert opened["snapshot"]["fills"]
            current = await session.work(lambda: session.paper.snapshot(None))
            from src.workstation.runtime import dto

            accounting = {
                field: dto(getattr(current, field))
                for field in ("run", "orders", "fills")
            }
            peer = instruments[1]
            await runtime.compare(session, str(generation), peer.instrument_id, True)
            await runtime.compare(
                session, str(generation), primary.instrument_id, True, "context"
            )
            async with asyncio.timeout(5):
                while (
                    session.delivery < 12
                    or session.live_inflight
                    or session.live_queue.qsize()
                ):
                    await asyncio.sleep(0.001)
            frame = await session.frame()
            assert frame["selection"]["comparison_ids"] == [peer.instrument_id]
            assert frame["selection"]["context_ids"] == [primary.instrument_id]
            assert all(row["book"]["eligible"] for row in frame["market_readiness"])
            assert all(row["trades"]["eligible"] for row in frame["market_readiness"])
            assert session.engine is engine and session.paper is paper
            assert (session.generation, session.source_identity) == (generation, source)
            assert tuple(session.history)[: len(prefix)] == prefix
            assert session.streams[:2] == primary_streams
            current = await session.work(lambda: session.paper.snapshot(None))
            assert {
                field: dto(getattr(current, field)) for field in accounting
            } == accounting
            peer_snapshot = await session.work(
                session.engine.snapshot, peer.instrument_id, session.live_clock.reading
            )
            assert peer_snapshot.tape
            context = await session.work(
                session._context_query,
                ContextRequest(session_id=session.id, generation=str(generation)),
            )
            observation = context["snapshot"]["contexts"][0]
            assert observation["instrument"]["instrument_id"] == primary.instrument_id
            assert observation["value"]["mark"] == "60000.5"
            assert observation["value"]["open_interest"] == "100"
            assert observation["eligibility"]["eligible"]
            await runtime.compare(session, str(generation), peer.instrument_id, False)
            await runtime.compare(
                session, str(generation), primary.instrument_id, False, "context"
            )
            assert session.streams == primary_streams
            assert (session.generation, session.source_identity) == (generation, source)
            current = await session.work(lambda: session.paper.snapshot(None))
            assert {
                field: dto(getattr(current, field)) for field in accounting
            } == accounting
            assert session.paper.frozen_reason is None
            assert tuple(session.history)[: len(prefix)] == prefix
            assert {
                status.key for status in registry.snapshot()
            } == session.primary_keys
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("boundary", ("count", "bytes", "inflight"))
def test_optional_peer_flood_fences_only_peer_and_reserves_primary_admission(
    tmp_path, monkeypatch, boundary
):
    from dataclasses import replace
    from src.workstation.runtime import PEER_QUEUE_COUNT
    from src.workstation import runtime as runtime_module

    async def scenario():
        instruments = tuple(
            next(
                spec.instrument
                for spec in demo_source().streams
                if spec.instrument.venue == "hyperliquid"
                and spec.instrument.base.ticker == ticker
            )
            for ticker in ("BTC", "ETH")
        )
        runtime, registry, primary = live_runtime(tmp_path, instruments=instruments)
        try:
            session = await runtime.create("live", "live", primary.instrument_id)
            await runtime.compare(
                session, str(session.generation), instruments[1].instrument_id, True
            )
            async with asyncio.timeout(5):
                while (
                    session.delivery < 8
                    or session.live_inflight
                    or session.live_queue.qsize()
                ):
                    await asyncio.sleep(0.001)
            peer_spec = next(
                spec
                for spec in session.streams
                if spec.key.channel == "trades" and spec.instrument == instruments[1]
            )
            primary_prefix = tuple(
                batch
                for batch in session.history
                if batch.events[0].key in session.primary_keys
            )
            generation = session.generation
            async with session.lock:
                base = session.live_clock.reading.mono_ns + 1
                admitted = 2 if boundary == "bytes" else PEER_QUEUE_COUNT
                for index in range(admitted + 2):
                    events = tuple(
                        replace(
                            event,
                            stream_id=peer_spec.stream_id,
                            key=peer_spec.key,
                            instrument_metadata_version=peer_spec.instrument.metadata_version,
                        )
                        for event in live_trade_events(
                            session, primary, 100 + index, base + index
                        )
                    )
                    if boundary == "bytes" and index == 0:
                        monkeypatch.setattr(
                            runtime_module, "PEER_QUEUE_BYTES", 2 * len(repr(events))
                        )
                    session.offer(events, session.live_books)
                    if boundary == "inflight" and index == admitted - 1:
                        async with asyncio.timeout(5):
                            while not session.live_inflight:
                                await asyncio.sleep(0)
                assert peer_spec.key in session.peer_failures
                assert session.status == "live" and session.generation == generation
                assert session.peer_count == admitted
                event = live_trade_events(session, primary, 1000, base + 1000)
                session.offer(event, session.live_books)
                assert (
                    session.live_queue.qsize() + session.live_inflight == admitted + 1
                )
                assert (
                    session.telemetry["queue_highwater_bytes"] >= session.live_bytes > 0
                )
            async with asyncio.timeout(5):
                while session.live_queue.qsize() or session.live_inflight:
                    await asyncio.sleep(0.001)
            frame = await session.frame()
            assert frame["health"]["ready"]
            rows = {row["instrument_id"]: row for row in frame["market_readiness"]}
            assert rows[primary.instrument_id]["trades"]["eligible"]
            assert rows[instruments[1].instrument_id]["trades"]["state"] == "incomplete"
            assert session.paper.frozen_reason is None
            assert (
                tuple(
                    batch
                    for batch in session.history
                    if batch.events[0].key in session.primary_keys
                )[: len(primary_prefix)]
                == primary_prefix
            )
            assert session.peer_count == session.peer_bytes == 0
            assert session.generation == generation
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_partial_peer_acquisition_failure_joins_only_new_owners(tmp_path):
    async def scenario():
        instruments = tuple(
            next(
                spec.instrument
                for spec in demo_source().streams
                if spec.instrument.venue == "hyperliquid"
                and spec.instrument.base.ticker == ticker
            )
            for ticker in ("BTC", "ETH")
        )
        runtime, registry, primary = live_runtime(tmp_path, instruments=instruments)
        try:
            session = await runtime.create("live", "live", primary.instrument_id)
            async with asyncio.timeout(5):
                while (
                    session.delivery < 4
                    or session.live_inflight
                    or session.live_queue.qsize()
                ):
                    await asyncio.sleep(0.001)
            owned = {
                (status.key, status.stream_id, status.connection_epoch)
                for status in registry.snapshot()
            }
            prefix = tuple(session.history)
            generation, fence = session.generation, session.source_identity
            original_factory = registry._factory
            attempts = 0

            def refuse_second(*args, **kwargs):
                nonlocal attempts
                attempts += 1
                if attempts == 2:
                    raise ValueError("peer admission refused")
                return original_factory(*args, **kwargs)

            registry._factory = refuse_second
            with pytest.raises(ValueError, match="peer admission refused"):
                await runtime.compare(
                    session, str(generation), instruments[1].instrument_id, True
                )
            assert attempts == 2
            assert session.status == "live"
            assert (session.generation, session.source_identity) == (generation, fence)
            assert tuple(session.history) == prefix
            assert not session.peers
            assert {
                (status.key, status.stream_id, status.connection_epoch)
                for status in registry.snapshot()
            } == owned
            frame = await session.frame()
            assert frame["health"]["ready"]
            assert frame["selection"]["comparison_ids"] == []
            assert len(frame["market_readiness"]) == 1
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_cohort_recording_contains_explicit_owned_keys_not_foreign_owners(tmp_path):
    async def scenario():
        instruments = tuple(
            next(
                spec.instrument
                for spec in demo_source().streams
                if spec.instrument.venue == "hyperliquid"
                and spec.instrument.base.ticker == ticker
            )
            for ticker in ("BTC", "ETH")
        )
        runtime, registry, primary = live_runtime(tmp_path, instruments=instruments)
        try:
            session = await runtime.create("live", "live", primary.instrument_id)
            foreign = await runtime.create("live", "live", instruments[1].instrument_id)
            frame = await session.frame()
            assert {
                row["key"]["instrument_id"] for row in frame["telemetry"]["ingestion"]
            } == {primary.instrument_id}
            first = await runtime.captures.start(session, "cohort")
            first_id = first["recording_id"]
            assert {
                lease.key for lease in runtime.captures.active[first_id].binding.leases
            } == session.primary_keys
            await runtime.captures.stop(session, first_id)
            await runtime.compare(
                session, str(session.generation), instruments[1].instrument_id, True
            )
            await runtime.compare(
                session, str(session.generation), primary.instrument_id, True, "context"
            )
            confirmed = session.live_keys
            second = await runtime.captures.start(session, "cohort")
            second_id = second["recording_id"]
            assert {
                lease.key for lease in runtime.captures.active[second_id].binding.leases
            } == confirmed
            await runtime.compare(
                session, str(session.generation), instruments[1].instrument_id, False
            )
            assert {
                lease.key for lease in runtime.captures.active[second_id].binding.leases
            } == confirmed
            assert foreign.status == "live"
            await runtime.captures.stop(session, second_id)
            assert second_id not in runtime.captures.active
            assert all(
                status.reference_count == 1
                for status in registry.snapshot()
                if status.key.instrument_id == instruments[1].instrument_id
            )
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("departed", (True, False))
@pytest.mark.parametrize("loss", ("quiet", "backlog", "overflow", "drained_overflow"))
def test_pending_paper_arrival_during_live_owner_replacement(
    tmp_path, monkeypatch, departed, loss
):
    from dataclasses import replace

    from src.workstation.api import PaperConfigureRequest, PaperOrderInput, PaperQuery

    clock = [time.monotonic_ns(), time.time_ns()]
    monkeypatch.setattr(time, "monotonic_ns", lambda: clock[0])
    monkeypatch.setattr(time, "time_ns", lambda: clock[1])

    async def scenario():
        original = next(
            spec.instrument
            for spec in demo_source().streams
            if spec.instrument.venue == "hyperliquid"
            and spec.instrument.market_type == "spot"
        )
        other = replace(
            original,
            instrument_id="hyperliquid:info:spot:@999999",
            native_symbol="@999999",
            native_asset_id="999999",
            base=replace(original.base, asset_id="regression:OTHER", ticker="OTHER"),
        )
        runtime, registry, _ = live_runtime(tmp_path, instruments=(original, other))
        try:
            session = await runtime.create("live", "live", str(original.instrument_id))
            for _ in range(100):
                frame = await session.frame()
                if frame["health"]["ready"]:
                    break
                await asyncio.sleep(0.01)
            assert frame["health"]["ready"]
            identity = {"session_id": session.id, "generation": str(session.generation)}
            configured = await session.work(
                session._paper_configure,
                PaperConfigureRequest(
                    **identity,
                    balances=[
                        {
                            "venue": original.venue,
                            "asset_id": original.quote.asset_id,
                            "available": "100000",
                        }
                    ],
                    fees=[
                        {
                            "instrument_id": original.instrument_id,
                            "fee_bps": "5",
                            "fee_provenance": "explicit regression assumption",
                            "fee_date": "2025-01-01",
                            "fee_asset_id": original.quote.asset_id,
                        }
                    ],
                    order_latency_ns="1000000000",
                ),
            )
            submitted = await session.work(
                session._paper_order,
                PaperOrderInput(
                    **identity,
                    instrument_id=original.instrument_id,
                    side="buy",
                    quantity="1",
                ),
            )
            assert submitted["snapshot"]["orders"][0]["status"] == "pending"
            if loss != "quiet":
                session.live_task.cancel()
                await asyncio.gather(session.live_task, return_exceptions=True)
                assert session.live_queue.empty()
                if "overflow" in loss:
                    session.live_queue = asyncio.Queue(maxsize=1)
                start_delivery = session.delivery
                event = live_trade_events(
                    session, original, 50, session.live_clock.reading.mono_ns + 1
                )
                session.offer(event, ())
                if "overflow" in loss:
                    session.offer(event, ())
                    assert session.status == "unavailable"
                if loss == "drained_overflow":
                    session.live_task = asyncio.create_task(session.consume_live())
                    async with asyncio.timeout(5):
                        while session.live_queue.qsize() or session.live_inflight:
                            await asyncio.sleep(0)
                    assert session.delivery == start_delivery + 1
                    assert session.paper.frozen_reason.startswith("observation_gap:")
                    assert session.status == "unavailable"
            actual_replace = registry.replace

            async def delayed_replace(client_id, keys, generation, **options):
                # Advance the quiet source frontier while ownership replacement
                # is suspended, without feed events or a wall-time-dependent test.
                await asyncio.sleep(0)
                clock[0] += 1_050_000_000
                clock[1] += 1_050_000_000
                return await actual_replace(client_id, keys, generation, **options)

            monkeypatch.setattr(registry, "replace", delayed_replace)
            selected = other if departed else original
            await runtime.select(
                session, str(session.generation), selected.instrument_id
            )
            result = await session.work(
                session._paper_query,
                PaperQuery(session_id=session.id, generation=str(session.generation)),
            )
            snapshot = result["snapshot"]
            assert snapshot["run"]["run_id"] == configured["snapshot"]["run"]["run_id"]
            order = snapshot["orders"][0]
            if departed or loss != "quiet":
                assert snapshot["balances"] == submitted["snapshot"]["balances"]
                assert snapshot["fills"] == []
                assert order["status"] == "pending"
                assert session.paper.frozen_reason.startswith("observation_gap:")
                reason = json.loads(session.paper.frozen_reason.split(":", 1)[1])
                expected = (
                    "analytical_queue_overflow"
                    if "overflow" in loss
                    else "analytical_reselection_gap"
                    if loss == "backlog"
                    else "observation_departure"
                )
                assert reason["reason"] == expected
                assert "observation_gap" in snapshot["reasons"]
            else:
                assert order["status"] == "filled"
                assert len(snapshot["fills"]) == 1
        finally:
            await runtime.close()

    asyncio.run(scenario())


def live_trade_events(session, instrument, ordinal, mono_ns):
    spec = next(spec for spec in session.streams if spec.key.channel == "trades")
    adapter = HyperliquidAdapter()
    raw = RawFrame(
        "batch-ownership",
        spec.stream_id,
        "batch-trades",
        1,
        session.live_clock.reading.clock_id,
        ordinal,
        1700000000000000000 + ordinal,
        mono_ns,
        "ws",
        adapter.ws_endpoint(instrument, spec.key),
        json.dumps(
            {
                "channel": "trades",
                "data": [
                    {
                        "coin": instrument.native_symbol,
                        "side": "B",
                        "px": "60001",
                        "sz": "0.1",
                        "time": 1700000000000 + ordinal,
                        "tid": ordinal,
                        "hash": f"batch-{ordinal}",
                    }
                ],
            }
        ).encode(),
    )
    decoded = adapter.decode(raw, instrument, spec.key)
    assert decoded.error is None
    return wrap_decoded(
        raw,
        instrument,
        spec.key,
        decoded,
        SegmentId("batch-ownership"),
        "ws_snapshot",
    )


@pytest.mark.parametrize("boundary", ("count", "bytes"))
def test_live_inflight_ownership_remains_charged_until_cancelled_worker_joins(
    tmp_path, monkeypatch, boundary
):
    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        entered, release = threading.Event(), threading.Event()
        try:
            first = await runtime.create("live", "live", str(instrument.instrument_id))
            async with asyncio.timeout(5):
                while first.delivery < 4:
                    await asyncio.sleep(0.001)
            session = await runtime.create(
                "live", "live", str(instrument.instrument_id)
            )
            session.live_task.cancel()
            await asyncio.gather(session.live_task, return_exceptions=True)
            events = live_trade_events(
                session, instrument, 10, session.live_clock.reading.mono_ns + 1
            )
            charge = len(repr(events))
            if boundary == "count":
                session.live_queue = asyncio.Queue(maxsize=1)
            else:
                monkeypatch.setattr("src.workstation.runtime.LIVE_QUEUE_BYTES", charge)
            original = session._apply_live_batch

            def stalled(batch, bootstrap=False):
                entered.set()
                if not release.wait(10):
                    raise RuntimeError("owner was not released")
                original(batch, bootstrap)

            monkeypatch.setattr(session, "_apply_live_batch", stalled)
            session.offer(events, ())
            session.live_task = asyncio.create_task(session.consume_live())
            assert await asyncio.to_thread(entered.wait, 5)
            session.offer(events, ())
            frame = await session.frame()
            assert frame["status"] == "unavailable"
            assert frame["health"]["ready"] is False
            assert "analytical_queue_overflow" in session.error
            session.live_task.cancel()
            await asyncio.sleep(0)
            session.live_task.cancel()
            await asyncio.sleep(0)
            assert not session.live_task.done()
            assert session.live_bytes == charge
            assert session.live_inflight == 1
            release.set()
            await asyncio.gather(session.live_task, return_exceptions=True)
            assert session.live_bytes == 0
            assert session.live_inflight == 0
        finally:
            release.set()
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_live_drain_reuses_dispatch_owner_and_yields_between_bounded_batches(
    tmp_path, monkeypatch
):
    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        try:
            session = await runtime.create(
                "live", "live", str(instrument.instrument_id)
            )
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0.001)
            session.live_task.cancel()
            await asyncio.gather(session.live_task, return_exceptions=True)
            before = session.delivery
            start = session.live_clock.reading.mono_ns
            dispatch_owners, batch_owners, sizes, competing_turns = [], [], [], []
            take = session._take_live_batch
            consume = session._consume_live_batch

            def take_batch(first, limit=128):
                dispatch_owners.append(asyncio.current_task())
                asyncio.get_running_loop().call_soon(
                    competing_turns.append, len(dispatch_owners)
                )
                return take(first, limit)

            async def consume_batch(batch, bootstrap):
                batch_owners.append(asyncio.current_task())
                sizes.append(len(batch))
                await consume(batch, bootstrap)
                assert len(competing_turns) == len(batch_owners)

            monkeypatch.setattr(session, "_take_live_batch", take_batch)
            monkeypatch.setattr(session, "_consume_live_batch", consume_batch)
            deliveries = [
                live_trade_events(session, instrument, ordinal, start + ordinal)
                for ordinal in range(1, 130)
            ]
            for events in deliveries:
                session.offer(events, ())
            session.live_task = asyncio.create_task(session.consume_live())
            async with asyncio.timeout(5):
                while session.live_queue.qsize() or session.live_inflight:
                    await asyncio.sleep(0.001)
            assert session.status == "live"
            assert session.delivery == before + 129
            assert sizes == [128, 1]
            assert [
                batch.events
                for batch in session.history
                if batch.delivery_index > before
            ] == deliveries
            assert dispatch_owners == batch_owners
            assert len(set(batch_owners)) == 1
            assert competing_turns == [1, 2]
            # An idle drain must also terminate without a sentinel delivery.
            session.live_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await session.live_task
            assert session.live_bytes == session.live_inflight == 0
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("overflow", (False, True))
def test_live_drain_repeated_stop_joins_detached_lock_wait_and_loss_boundary(
    tmp_path, monkeypatch, overflow
):
    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        try:
            session = await runtime.create(
                "live", "live", str(instrument.instrument_id)
            )
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0.001)
            session.live_task.cancel()
            await asyncio.gather(session.live_task, return_exceptions=True)
            before = session.delivery
            events = live_trade_events(
                session, instrument, 10, session.live_clock.reading.mono_ns + 1
            )
            frozen_prefixes = []
            freeze = session._freeze_live_loss

            def freeze_loss(loss):
                frozen_prefixes.append((session.delivery, loss[0]))
                freeze(loss)

            monkeypatch.setattr(session, "_freeze_live_loss", freeze_loss)
            if overflow:
                session.live_queue = asyncio.Queue(maxsize=1)
            async with session.lock:
                session.offer(events, ())
                charge = session.live_bytes
                session.live_task = asyncio.create_task(session.consume_live())
                async with asyncio.timeout(5):
                    while not session.live_inflight:
                        await asyncio.sleep(0)
                if overflow:
                    session.offer(events, ())
                    assert session.status == "unavailable"
                for _ in range(3):
                    session.live_task.cancel()
                    await asyncio.sleep(0)
                    assert not session.live_task.done()
                    assert session.live_inflight == 1
                    assert session.live_bytes == charge
                    assert session.delivery == before
                    assert not frozen_prefixes
            with pytest.raises(asyncio.CancelledError):
                async with asyncio.timeout(5):
                    await session.live_task
            assert session.delivery == before + 1
            assert session.live_bytes == session.live_inflight == 0
            assert session.live_loss is None
            assert frozen_prefixes == (
                [(before + 1, "analytical_queue_overflow")] if overflow else []
            )
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_live_batched_owner_preserves_order_and_complete_observer_state(tmp_path):
    from types import SimpleNamespace

    from src.workstation.precision import DERIVED_DECIMAL_POLICY
    from src.workstation.visuals import CheckpointState, digest
    from src.workstation.wire import loads

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        try:
            first = await runtime.create("live", "live", str(instrument.instrument_id))
            async with asyncio.timeout(5):
                while first.delivery < 4:
                    await asyncio.sleep(0.001)
            owners = [
                await runtime.create("live", "live", str(instrument.instrument_id))
                for _ in range(2)
            ]
            for owner in owners:
                owner.live_task.cancel()
                await asyncio.gather(owner.live_task, return_exceptions=True)
            batched, serial = owners
            start = max(owner.live_clock.reading.mono_ns for owner in owners)
            deliveries = [
                live_trade_events(batched, instrument, i, start + i)
                for i in range(1, 66)
            ]
            for events in deliveries:
                batched.offer(events, ())
                await serial.work(serial._apply_live, events, (), len(repr(events)))
            batched.live_task = asyncio.create_task(batched.consume_live())
            async with asyncio.timeout(5):
                while batched.delivery < len(deliveries) or batched.live_bytes:
                    await asyncio.sleep(0.001)

            def checkpoint(owner):
                return tuple(observer.checkpoint() for observer in owner._observers())

            batched_state = await batched.work(checkpoint, batched)
            serial_state = await serial.work(checkpoint, serial)
            # Independent live clients deliberately have different source fences.
            # Keep exact context, alert and financial state equality; only the
            # visual source/scope IDs and their derived segment IDs may differ.
            assert batched_state[1:] == serial_state[1:]

            def restore_trade_history(owner):
                saved = owner.trade_history.checkpoint()
                owner.trade_history.reset()
                owner.trade_history.restore(saved)
                return owner.trade_history.checkpoint()

            assert await batched.work(
                restore_trade_history, batched
            ) == await serial.work(restore_trade_history, serial)
            assert batched.source_identity != serial.source_identity
            axes = []
            market_states = []
            for owner, state in zip(owners, (batched_state, serial_state), strict=True):
                visual = loads(
                    state[0], CheckpointState, decimal_policy=DERIVED_DECIMAL_POLICY
                )
                *market, axis = visual
                market_states.append(market)
                axes.append(axis)
                assert axis[2] == owner.source_identity == owner.visuals.source_identity
                assert axis[4] == owner.visuals.clock_scope
                assert axis[10]
                assert axis[4] == digest(
                    (
                        axis[0],
                        axis[2],
                        owner.live_clock.reading.clock_id,
                        axis[3],
                        axis[10][0][2],
                    )
                )
                for segment_id, stamp, reference, _cause, _change in axis[10]:
                    assert segment_id == digest((axis[4], stamp, reference))
            assert market_states[0] == market_states[1]
            left, right = axes
            assert left[4] != right[4]
            assert {segment[0] for segment in left[10]}.isdisjoint(
                segment[0] for segment in right[10]
            )
            # Preserve projection policy, epoch, clock key, retained bounds,
            # truncation/change flags, every receive pair and unapplied evidence.
            assert left[:2] == right[:2]
            assert left[3] == right[3]
            assert left[5:10] == right[5:10]
            assert [segment[1:] for segment in left[10]] == [
                segment[1:] for segment in right[10]
            ]
            assert left[11:] == right[11:]

            request = SimpleNamespace(
                start_ns=str(start),
                end_ns=str(start + len(deliveries)),
                price_step="1",
                price_min=None,
                price_offset_rows=0,
                recenter=False,
                bucket_ns="1000000000",
                rows=32,
                max_columns=180,
                after_column=None,
            )
            views = []
            for owner, axis, state in zip(
                owners, axes, (batched_state, serial_state), strict=True
            ):
                snapshot = await owner.work(owner.visuals.query_snapshot)
                view = await owner.work(snapshot.query, request, 0)
                projected = view["time_axis"]
                assert projected.pop("source_identity") == owner.source_identity
                assert projected.pop("scope_id") == axis[4]
                assert projected["segments"]
                assert [segment.pop("id") for segment in projected["segments"]] == [
                    segment[0] for segment in axis[10]
                ]
                views.append(view)
                other = serial if owner is batched else batched
                assert not await other.work(other.visuals.accept_query, snapshot)
                with pytest.raises(
                    ValueError, match="incompatible visualization clock"
                ):
                    await other.work(other.visuals.restore, state[0])
            assert views[0] == views[1]
            for owner in owners:
                assert owner.delivery == len(deliveries)
                assert [batch.events for batch in owner.history] == deliveries
                assert [batch.delivery_index for batch in owner.history] == list(
                    range(1, len(deliveries) + 1)
                )
                assert owner.status == "live"
                assert owner.live_queue.empty()
                assert owner.live_bytes == 0
                assert owner.live_inflight == 0
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def deep_live_deliveries(owner, count=32, *, independent=False, start_ns=None):
    """Native-sized immutable books: sparse deltas share all untouched Levels."""
    from dataclasses import replace
    from decimal import Decimal

    from src.workstation.book import Level
    from src.workstation.events import BookUpdate, LevelChange

    original = next(book for book in owner.live_books if book.key == owner.key)
    spec = next(spec for spec in owner.streams if spec.key == owner.key)
    template = live_trade_events(
        owner,
        spec.instrument,
        100,
        owner.live_clock.reading.mono_ns + 1 if start_ns is None else start_ns,
    )[0]
    bids = tuple(Level(Decimal(60000 - index), Decimal(1)) for index in range(5000))
    asks = tuple(Level(Decimal(60001 + index), Decimal(1)) for index in range(5000))
    for index in range(count):
        quantity = Decimal(index + 2)
        if independent:
            bids = tuple(Level(level.price, quantity) for level in bids)
            asks = tuple(Level(level.price, quantity) for level in asks)
        else:
            bids = (Level(bids[0].price, quantity), *bids[1:])
        event = replace(
            template,
            stream_id=spec.stream_id,
            key=spec.key,
            ingest_ordinal=100 + index,
            receive_mono_ns=template.receive_mono_ns + index,
            receive_wall_ns=template.receive_wall_ns + index,
            raw_ref=None,
            payload=BookUpdate(
                "snapshot" if independent or index == 0 else "delta",
                tuple(
                    LevelChange(side, level.price, level.quantity)
                    for side, levels in (("bid", bids), ("ask", asks))
                    for level in levels
                )
                if independent or index == 0
                else (LevelChange("bid", bids[0].price, quantity),),
            ),
        )
        book = replace(
            original,
            revision=original.revision + index + 1,
            asof=event.ref(),
            bids=bids,
            asks=asks,
        )
        yield (event,), (book,)


def assert_live_book_budget(budget, deliveries):
    """Independent identity oracle, including unreclaimed tracker table slots."""
    from collections import Counter
    from sys import getsizeof

    books, sides, levels = {}, {}, {}
    object_bytes = 0
    for delivery in deliveries:
        for book in delivery:
            identity = id(book)
            books[identity] = books.get(identity, 0) + 1
            if books[identity] != 1:
                continue
            object_bytes += 4096
            for side in (book.bids, book.asks):
                identity = id(side)
                sides[identity] = sides.get(identity, 0) + 1
                if sides[identity] != 1:
                    continue
                object_bytes += 256 + 8 * len(side)
                for level in side:
                    identity = id(level)
                    levels[identity] = levels.get(identity, 0) + 1
                    if levels[identity] == 1:
                        object_bytes += 640
    assert budget.books == books
    assert budget.sides == sides
    assert dict(budget.levels) == levels
    assert isinstance(budget.levels, Counter)
    table_bytes = (
        getsizeof(budget.books)
        + getsizeof(budget.sides)
        + getsizeof(budget.levels)
        - 2 * getsizeof({})
        - getsizeof(Counter())
    )
    assert budget.bytes == object_bytes + table_bytes


def test_live_book_budget_exact_mixed_ownership_and_compact_rollback(
    tmp_path, monkeypatch
):
    from dataclasses import replace

    from src.workstation.runtime import _LiveBookBudget

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        try:
            session = await runtime.create(
                "live", "live", str(instrument.instrument_id)
            )
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0.001)
            session.live_task.cancel()
            await asyncio.gather(session.live_task, return_exceptions=True)
            events, books = next(deep_live_deliveries(session, count=1))
            base = replace(books[0], bids=books[0].bids[:2], asks=books[0].asks[:2])
            shared = replace(
                base,
                bids=(base.bids[0], replace(base.bids[1], quantity="2")),
            )
            # Equal values are not shared identities and must be fully charged.
            unique = replace(
                base,
                bids=tuple(replace(level) for level in base.bids),
                asks=tuple(replace(level) for level in base.asks),
            )
            deliveries = [(base, base), (shared,), (base,), (unique,)]
            pending = []
            for delivery in deliveries:
                session.offer(events, delivery)
                pending.append(delivery)
                assert_live_book_budget(session.live_book_budget, pending)
                assert session.live_bytes == (
                    session.live_book_budget.bytes + len(pending) * len(repr(events))
                )
                assert session.live_queue.qsize() == len(pending)
            assert session.status == "live"

            def unexpected_release(*args, **kwargs):
                raise AssertionError("fully drained batch walked native book depth")

            while pending:
                batch = session._take_live_batch(session.live_queue.get_nowait(), 1)
                # Moving to the consumer never relinquishes immutable ownership.
                assert batch[0][1] is not None
                assert all(
                    actual is expected
                    for actual, expected in zip(batch[0][1], pending[0], strict=True)
                )
                assert_live_book_budget(session.live_book_budget, pending)
                if len(pending) == 1:
                    # With no queued reservations the joined final batch owns
                    # the whole budget: release must not revisit every Level.
                    monkeypatch.setattr(
                        session.live_book_budget, "release", unexpected_release
                    )
                session._release_live_batch(batch)
                pending.pop(0)
                assert not batch
                assert_live_book_budget(session.live_book_budget, pending)
                assert session.live_bytes == (
                    session.live_book_budget.bytes + len(pending) * len(repr(events))
                )
            assert session.live_bytes == session.live_book_budget.bytes == 0
            assert session.live_inflight == 0
            assert session.live_queue.empty()

            # Exercise a compact rollback with surviving shared identities, then
            # retain again through the same Counter rather than a fresh owner.
            budget = _LiveBookBudget()
            charged = budget.retain((base, base))
            rejected = (base, shared, unique)
            charged += budget.retain(rejected)
            charged -= budget.release(rejected, compact=True)
            assert charged == budget.bytes
            assert_live_book_budget(budget, [(base, base)])
            charged += budget.retain((shared, unique))
            assert charged == budget.bytes
            assert_live_book_budget(budget, [(base, base), (shared, unique)])
            charged -= budget.release((base,), compact=True)
            assert charged == budget.bytes
            assert_live_book_budget(budget, [(base,), (shared, unique)])
            charged -= budget.release((shared, unique, base), compact=True)
            assert charged == budget.bytes == 0
            assert_live_book_budget(budget, [])
            assert budget.retain(()) == budget.release((), compact=True) == 0
            with pytest.raises(KeyError):
                budget.release((base,))
            assert_live_book_budget(budget, [])
            for invalid in (None, 0, -1):
                broken = _LiveBookBudget()
                broken.retain((base,))
                identity = id(base.bids[0])
                if invalid is None:
                    del broken.levels[identity]
                else:
                    broken.levels[identity] = invalid
                with pytest.raises(KeyError):
                    broken.release((base,))
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_live_shared_deep_books_preserve_complete_ordered_delivery(tmp_path):
    from src.workstation.runtime import LIVE_QUEUE_BYTES

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        try:
            first = await runtime.create("live", "live", str(instrument.instrument_id))
            async with asyncio.timeout(5):
                while first.delivery < 4:
                    await asyncio.sleep(0.001)
            owners = [
                await runtime.create("live", "live", str(instrument.instrument_id))
                for _ in range(2)
            ]
            for owner in owners:
                owner.live_task.cancel()
                await asyncio.gather(owner.live_task, return_exceptions=True)
            batched, serial = owners
            start = max(owner.live_clock.reading.mono_ns for owner in owners) + 1
            deliveries = list(deep_live_deliveries(batched, start_ns=start))
            # The previous per-delivery full-depth charge rejected this burst.
            assert (
                sum(
                    len(repr(events))
                    + 4096
                    + 512 * (len(books[0].bids) + len(books[0].asks))
                    for events, books in deliveries
                )
                > LIVE_QUEUE_BYTES
            )
            for events, books in deliveries:
                batched.offer(events, books)
                await serial.work(serial._apply_live, events, books, len(repr(events)))
            assert batched.status == "live"
            assert batched.live_queue.qsize() == len(deliveries)
            assert batched.live_bytes < LIVE_QUEUE_BYTES
            assert len(batched.live_book_budget.levels) == 10000 + len(deliveries) - 1
            batched.live_task = asyncio.create_task(batched.consume_live())
            async with asyncio.timeout(5):
                while batched.delivery < len(deliveries) or batched.live_bytes:
                    await asyncio.sleep(0.001)
            assert [batch.events for batch in batched.history] == [
                events for events, _books in deliveries
            ]
            assert [batch.delivery_index for batch in batched.history] == list(
                range(1, len(deliveries) + 1)
            )
            assert batched.live_books[0] is deliveries[-1][1][0]
            assert len(batched.live_books[0].bids) == 5000
            assert len(batched.live_books[0].asks) == 5000
            assert await batched.work(batched.engine.checkpoint) == await serial.work(
                serial.engine.checkpoint
            )
            for left, right in zip(
                batched._observers()[1:], serial._observers()[1:], strict=True
            ):
                assert await batched.work(left.checkpoint) == await serial.work(
                    right.checkpoint
                )
            assert batched.telemetry["overflows"] == 0
            assert batched.live_book_budget.bytes == batched.live_bytes == 0
            assert not batched.live_book_budget.books
            assert not batched.live_book_budget.sides
            assert not batched.live_book_budget.levels
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_live_unique_deep_books_overflow_rolls_back_and_clears_on_close(tmp_path):
    from src.workstation.runtime import LIVE_QUEUE_BYTES

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        try:
            session = await runtime.create(
                "live", "live", str(instrument.instrument_id)
            )
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0.001)
            session.live_task.cancel()
            await asyncio.gather(session.live_task, return_exceptions=True)
            for events, books in deep_live_deliveries(session, independent=True):
                before = session.live_queue.qsize()
                counts = (
                    dict(session.live_book_budget.books),
                    dict(session.live_book_budget.sides),
                    dict(session.live_book_budget.levels),
                )
                session.offer(events, books)
                if session.status == "unavailable":
                    assert session.live_queue.qsize() == before
                    assert counts == (
                        session.live_book_budget.books,
                        session.live_book_budget.sides,
                        session.live_book_budget.levels,
                    )
                    assert_live_book_budget(
                        session.live_book_budget,
                        [delivery[1] for delivery in session.live_queue._queue],
                    )
                    break
            assert session.status == "unavailable"
            assert "analytical_queue_overflow" in session.error
            assert session.telemetry["overflows"] == 1
            assert session.live_queue.qsize() < session.live_queue.maxsize
            assert session.live_bytes <= LIVE_QUEUE_BYTES
            assert session.live_bytes > session.live_book_budget.bytes
            await runtime.remove(session.id)
            assert session.live_queue.empty()
            assert session.live_bytes == session.live_book_budget.bytes == 0
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_live_shared_book_charge_survives_partial_release_and_cancellation(
    tmp_path, monkeypatch
):
    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        entered, release = threading.Event(), threading.Event()
        try:
            session = await runtime.create(
                "live", "live", str(instrument.instrument_id)
            )
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0.001)
            session.live_task.cancel()
            await asyncio.gather(session.live_task, return_exceptions=True)
            events, books = next(deep_live_deliveries(session, count=1))
            session.offer(events, books)
            first = session._take_live_batch(session.live_queue.get_nowait(), 1)
            session.offer(events, books)
            charge = session.live_book_budget.bytes
            session._release_live_batch(first)
            assert not first
            assert session.live_book_budget.bytes == charge
            assert session.live_bytes == charge + len(repr(events))
            original = session._apply_live_batch

            def stalled(batch, bootstrap=False):
                entered.set()
                if not release.wait(10):
                    raise RuntimeError("owner was not released")
                original(batch, bootstrap)

            monkeypatch.setattr(session, "_apply_live_batch", stalled)
            session.live_task = asyncio.create_task(session.consume_live())
            assert await asyncio.to_thread(entered.wait, 5)
            session.live_task.cancel()
            await asyncio.sleep(0)
            assert session.live_bytes == charge + len(repr(events))
            assert session.live_inflight == 1
            with pytest.raises(RuntimeError, match="in-flight"):
                session._clear_live_queue()
            release.set()
            await asyncio.gather(session.live_task, return_exceptions=True)
            assert session.live_bytes == session.live_book_budget.bytes == 0
            assert_live_book_budget(session.live_book_budget, [])
            # Selection's joined reset also discards queued ownership cleanly.
            session.offer(events, books)
            assert session.live_bytes
            session._clear_live_queue()
            assert session.live_queue.empty()
            assert session.live_bytes == session.live_book_budget.bytes == 0
            assert_live_book_budget(session.live_book_budget, [])
        finally:
            release.set()
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("cancel_cutover", (False, True))
def test_live_selection_drains_new_source_while_departed_collectors_close(
    tmp_path, monkeypatch, cancel_cutover
):
    async def scenario():
        instruments = {
            spec.instrument.base.ticker: spec.instrument
            for spec in demo_source().streams
            if spec.instrument.venue == "hyperliquid"
            and spec.instrument.base.ticker in ("BTC", "SOL")
        }
        original, selected = instruments["BTC"], instruments["SOL"]
        runtime, registry, _ = live_runtime(tmp_path, instruments=(original, selected))
        entered, release = asyncio.Event(), asyncio.Event()
        finish = registry._finish_entry
        selection = None

        async def held_close(key, entry):
            if key.instrument_id == original.instrument_id:
                entered.set()
                await release.wait()
            await finish(key, entry)

        try:
            session = await runtime.create("live", None, original.instrument_id)
            monkeypatch.setattr(registry, "_finish_entry", held_close)
            selection = asyncio.create_task(
                runtime.select(session, str(session.generation), selected.instrument_id)
            )
            await asyncio.wait_for(entered.wait(), 5)
            feed = next(
                entry.supervisor
                for key, entry in registry._entries.items()
                if key.instrument_id == selected.instrument_id and key.channel == "book"
            )
            # The fixture owns its initial epoch/snapshot. Do not inject a
            # second decoder transaction until that owner has completed it.
            async with asyncio.timeout(5):
                while not feed.processed_frames:
                    await asyncio.sleep(0.001)
            for index in range(300):
                message = {
                    "channel": "l2Book",
                    "data": {
                        "coin": selected.native_symbol,
                        "time": 1700000000001 + index,
                        "levels": [
                            [{"px": "60000", "sz": str(index + 2), "n": 1}],
                            [{"px": "60001", "sz": "2", "n": 1}],
                        ],
                    },
                }
                feed._receive(
                    json.dumps(message).encode(),
                    "ws",
                    "wss://api.hyperliquid.xyz/ws",
                    feed.epoch,
                )
                raw = feed.queue.get_nowait()
                feed.queued_bytes -= len(raw.payload)
                await feed._process(raw)
            assert session.status == "loading"
            assert session.telemetry["overflows"] == 0
            async with asyncio.timeout(5):
                while session.live_queue.qsize() or session.live_inflight:
                    await asyncio.sleep(0.001)
            assert not selection.done()
            if cancel_cutover:
                selection.cancel()
                await asyncio.sleep(0)
                selection.cancel()
                await asyncio.sleep(0)
                assert not selection.done()
            release.set()
            if cancel_cutover:
                with pytest.raises(asyncio.CancelledError):
                    await selection
                assert not registry.snapshot()
            else:
                frame = await selection
                assert frame["selection"]["instrument_id"] == selected.instrument_id
                assert frame["book"]["bids"][0]["quantity"] == "301"
            assert session.live_bytes == 0
            assert not any(
                status.key.instrument_id == original.instrument_id
                and status.key.channel in ("book", "trades")
                for status in registry.snapshot()
            )
        finally:
            release.set()
            if selection is not None:
                await asyncio.gather(selection, return_exceptions=True)
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("cancel_query", (False, True))
def test_visual_query_snapshot_does_not_block_live_ingestion_or_outlive_close(
    tmp_path, monkeypatch, cancel_query
):
    import httpx

    from src.workstation.api import create_app
    from src.workstation.visuals import VisualHistory

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        entered, release = threading.Event(), threading.Event()
        original_query = VisualHistory.query
        captured = {}
        request = None
        removal = None

        def held_query(history, options, generation):
            captured["now"] = history.clock.mono_ns
            entered.set()
            if not release.wait(15):
                raise RuntimeError("test visualization was not released")
            return original_query(history, options, generation)

        try:
            session = await runtime.create("live", "live", instrument.instrument_id)
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0.001)
            monkeypatch.setattr(VisualHistory, "query", held_query)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app(runtime)),
                base_url="http://127.0.0.1",
            ) as client:
                request = asyncio.create_task(
                    client.post(
                        "/api/v1/visualization",
                        json={
                            "session_id": session.id,
                            "generation": str(session.generation),
                        },
                    )
                )
                assert await asyncio.to_thread(entered.wait, 5)
                feed = next(
                    entry.supervisor
                    for key, entry in registry._entries.items()
                    if key.instrument_id == instrument.instrument_id
                    and key.channel == "book"
                )
                for index in range(300):
                    message = {
                        "channel": "l2Book",
                        "data": {
                            "coin": instrument.native_symbol,
                            "time": 1700000000001 + index,
                            "levels": [
                                [{"px": "60000", "sz": str(index + 2), "n": 1}],
                                [{"px": "60001", "sz": "2", "n": 1}],
                            ],
                        },
                    }
                    feed._receive(
                        json.dumps(message).encode(),
                        "ws",
                        "wss://api.hyperliquid.xyz/ws",
                        feed.epoch,
                    )
                    raw = feed.queue.get_nowait()
                    feed.queued_bytes -= len(raw.payload)
                    await feed._process(raw)
                assert session.status == "live"
                assert session.telemetry["overflows"] == 0
                async with asyncio.timeout(5):
                    while session.live_queue.qsize() or session.live_inflight:
                        await asyncio.sleep(0.001)
                frame = await session.frame()
                assert frame["book"]["bids"][0]["quantity"] == "301"
                assert not request.done()
                if cancel_query:
                    request.cancel()
                    removal = asyncio.create_task(runtime.remove(session.id))
                    await asyncio.sleep(0)
                    assert not request.done()
                    assert not removal.done()
                release.set()
                if cancel_query:
                    with pytest.raises(asyncio.CancelledError):
                        await request
                    await removal
                    assert session.closed
                    assert not registry.snapshot()
                else:
                    response = await request
                    assert response.status_code == 200
                    assert response.json()["now_ns"] == str(captured["now"])
                    assert session.visuals.clock.mono_ns > captured["now"]
                assert session.live_bytes == 0
        finally:
            release.set()
            if request is not None:
                await asyncio.gather(request, return_exceptions=True)
            if removal is not None:
                await asyncio.gather(removal, return_exceptions=True)
            await runtime.close()

    asyncio.run(scenario())


def test_catalog_serialization_cannot_stall_live_ingestion(tmp_path, monkeypatch):
    import httpx

    from src.workstation import api as api_module, runtime as runtime_module

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        runtime.source_instruments["live"] = (instrument,)
        entered, release, progressed = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )
        before_release = []
        original_dto = runtime_module.dto
        request = None

        def held_catalog(value):
            if isinstance(value, tuple) and value == (instrument,):
                entered.set()
                if not release.wait(15):
                    raise RuntimeError("test catalog was not released")
            return original_dto(value)

        def release_guard():
            if entered.wait(10):
                before_release.append(progressed.wait(5))
            release.set()

        guard = threading.Thread(target=release_guard)
        guard.start()
        try:
            session = await runtime.create("live", "live", instrument.instrument_id)
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0.001)
            monkeypatch.setattr(runtime_module, "dto", held_catalog)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=api_module.create_app(runtime)),
                base_url="http://127.0.0.1",
            ) as client:
                request = asyncio.create_task(
                    client.get("/api/v1/instruments", params={"source_id": "live"})
                )
                assert await asyncio.to_thread(entered.wait, 10)
                feed = next(
                    entry.supervisor
                    for key, entry in registry._entries.items()
                    if key.instrument_id == instrument.instrument_id
                    and key.channel == "book"
                )
                feed._receive(
                    json.dumps(
                        {
                            "channel": "l2Book",
                            "data": {
                                "coin": instrument.native_symbol,
                                "time": 1700000000001,
                                "levels": [
                                    [{"px": "60000", "sz": "7", "n": 1}],
                                    [{"px": "60001", "sz": "2", "n": 1}],
                                ],
                            },
                        }
                    ).encode(),
                    "ws",
                    "wss://api.hyperliquid.xyz/ws",
                    feed.epoch,
                )
                raw = feed.queue.get_nowait()
                feed.queued_bytes -= len(raw.payload)
                await feed._process(raw)
                async with asyncio.timeout(5):
                    while session.live_queue.qsize() or session.live_inflight:
                        await asyncio.sleep(0.001)
                frame = await session.frame()
                assert frame["book"]["bids"][0]["quantity"] == "7"
                progressed.set()
                response = await request
                assert response.status_code == 200
                assert response.json()["instruments"][0]["instrument_id"] == str(
                    instrument.instrument_id
                )
                await asyncio.to_thread(guard.join, 10)
                assert before_release == [True]
                assert session.telemetry["overflows"] == 0
        finally:
            progressed.set()
            release.set()
            await asyncio.to_thread(guard.join, 10)
            if request is not None:
                await asyncio.gather(request, return_exceptions=True)
            await runtime.close()

    asyncio.run(scenario())


def test_native_candle_query_releases_owner_and_rejects_obsolete_generation(
    tmp_path, monkeypatch
):
    from src.workstation.api import CandleRequest
    import src.workstation.candles as candles

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        entered, release = asyncio.Event(), asyncio.Event()

        async def fetch(request, **kwargs):
            entered.set()
            await release.wait()
            return b"[]"

        monkeypatch.setattr(candles, "fetch_public", fetch)
        query = None
        try:
            session = await runtime.create("live", "live", instrument.instrument_id)
            request = CandleRequest(
                session_id=session.id,
                generation=str(session.generation),
                interval="1h",
                limit=300,
                source="venue_ohlcv",
                instrument_ids=[],
            )
            query = asyncio.create_task(runtime.candles(request))
            await asyncio.wait_for(entered.wait(), 5)
            assert not session.lock.locked() and not session.actions.locked()
            # Completed observer work remains available while HTTP is stalled.
            async with session.lock:
                assert await session.work(lambda: session.visuals is not None)
            async with session.actions, session.lock:
                session.generation += 1
            release.set()
            with pytest.raises(RuntimeFailure, match="obsolete"):
                await query
            assert runtime.candle_service.active == 0
            assert session.active_requests == 0
        finally:
            release.set()
            if query is not None:
                await asyncio.gather(query, return_exceptions=True)
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_cancelled_native_candle_query_releases_capacity_without_cache(
    tmp_path, monkeypatch
):
    from src.workstation.api import CandleRequest
    import src.workstation.candles as candles

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        entered = asyncio.Event()

        async def fetch(request, **kwargs):
            entered.set()
            await asyncio.Event().wait()

        monkeypatch.setattr(candles, "fetch_public", fetch)
        query = None
        try:
            session = await runtime.create("live", "live", instrument.instrument_id)
            query = asyncio.create_task(
                runtime.candles(
                    CandleRequest(
                        session_id=session.id,
                        generation=str(session.generation),
                        interval="1h",
                        limit=300,
                        source="venue_ohlcv",
                        instrument_ids=[],
                    )
                )
            )
            await asyncio.wait_for(entered.wait(), 5)
            query.cancel()
            with pytest.raises(asyncio.CancelledError):
                await query
            assert runtime.candle_service.active == 0
            assert not runtime.candle_service.cache
            assert session.active_requests == 0
            assert not session.lock.locked() and not session.actions.locked()
        finally:
            if query is not None:
                query.cancel()
                await asyncio.gather(query, return_exceptions=True)
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("stage", ("start", "finalize", "catalog"))
@pytest.mark.parametrize("cancel_capture", (False, True))
def test_capture_disk_work_keeps_live_delivery_and_lifecycle_fence(
    tmp_path, monkeypatch, cancel_capture, stage
):
    from types import SimpleNamespace
    import httpx
    from src.workstation.api import create_app

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        entered, release = threading.Event(), threading.Event()
        capture = selection = None
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(runtime)),
            base_url="http://127.0.0.1",
        )

        def held_disk(*args):
            entered.set()
            if not release.wait(15):
                raise RuntimeError("capture disk worker was not released")
            return disk_work(*args)

        async def drain(session):
            async with asyncio.timeout(5):
                while session.live_queue.qsize() or session.live_inflight:
                    await asyncio.sleep(0.001)

        try:
            session = await runtime.create("live", "live", instrument.instrument_id)
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0.001)
            await drain(session)
            generation = str(session.generation)
            request = SimpleNamespace(
                session_id=session.id, generation=generation, scope="instrument"
            )
            restarted = ()
            if stage == "start":
                disk_owner, disk_method = runtime.captures, "_create"
            else:
                restarted = tuple(
                    entry.supervisor
                    for key, entry in registry._entries.items()
                    if key in session.live_keys
                    and str(key.instrument_id) == session.instrument_id
                )
                for supervisor in restarted:
                    supervisor.fixture_ready.clear()
                started = await runtime.recording_action(request)
                async with asyncio.timeout(5):
                    for supervisor in restarted:
                        await supervisor.fixture_ready.wait()
                request.id = started["recording_id"]
                active = runtime.captures.active[request.id]
                disk_owner, disk_method = (
                    (active.recorder, "_finish")
                    if stage == "finalize"
                    else (runtime, "_capture_descriptor")
                )
            # Exercise cached discovery, without warming recorder initialization
            # or descriptor verification before their actual held operation.
            discovery = {}
            for route in ("/api/v1/sources", "/api/v1/instruments?source_id=live"):
                response = await client.get(route)
                assert response.status_code == 200
                discovery[route] = response.headers["etag"]
            disk_work = getattr(disk_owner, disk_method)
            monkeypatch.setattr(disk_owner, disk_method, held_disk)
            for supervisor in restarted:
                supervisor.fixture_ready.clear()
            capture = asyncio.create_task(
                runtime.recording_action(request, stop=stage != "start")
            )
            assert await asyncio.to_thread(entered.wait, 5)
            async with asyncio.timeout(5):
                for supervisor in restarted:
                    await supervisor.fixture_ready.wait()
            await drain(session)
            before = session.delivery
            if cancel_capture:
                capture.cancel()
                await asyncio.sleep(0)
                assert not capture.done()

            async def select_after_capture():
                async with session.activity(), session.actions:
                    return await runtime.select(
                        session, generation, instrument.instrument_id
                    )

            selection = asyncio.create_task(select_after_capture())
            feed = next(
                entry.supervisor
                for key, entry in registry._entries.items()
                if key.instrument_id == instrument.instrument_id
                and key.channel == "book"
            )
            # More than the unchanged queue count bound, delivered through the
            # native decoder/reducer while real capture disk work is pending.
            # Drain in bounded chunks, not by releasing the capture operation.
            for index in range(300):
                feed._receive(
                    json.dumps(
                        {
                            "channel": "l2Book",
                            "data": {
                                "coin": instrument.native_symbol,
                                "time": 1700000000001 + index,
                                "levels": [
                                    [{"px": "60000", "sz": str(index + 2), "n": 1}],
                                    [{"px": "60001", "sz": "2", "n": 1}],
                                ],
                            },
                        }
                    ).encode(),
                    "ws",
                    "wss://api.hyperliquid.xyz/ws",
                    feed.epoch,
                )
                raw = feed.queue.get_nowait()
                feed.queued_bytes -= len(raw.payload)
                await feed._process(raw)
                if index % 16 == 15:
                    await drain(session)
                    boundary = await session.frame()
                    assert boundary["book"]["bids"][0]["quantity"] == str(index + 2)
            await drain(session)
            # Go through the real route, including catalog-worker JSONResponse
            # encoding, rather than stopping at the session's native snapshot.
            async with asyncio.timeout(5):
                response = await client.get("/api/v1/sessions/" + session.id)
                assert response.status_code == 200
                frame = response.json()
                for route, etag in discovery.items():
                    cached = await client.get(route, headers={"If-None-Match": etag})
                    assert cached.status_code == 304
                    assert cached.headers["etag"] == etag
            assert not release.is_set()
            assert frame["status"] == "live"
            assert frame["book"]["bids"][0]["quantity"] == "301"
            assert session.delivery == before + 300
            assert [
                batch.delivery_index
                for batch in session.history
                if batch.delivery_index > before
            ] == list(range(before + 1, before + 301))
            assert session.live_bytes == session.live_inflight == 0
            assert session.telemetry["overflows"] == 0
            assert not capture.done() and not selection.done()
            assert str(session.generation) == generation

            release.set()
            if cancel_capture:
                with pytest.raises(asyncio.CancelledError):
                    await capture
            else:
                result = await capture
                assert result["recording_id"] in runtime.captures.rows
            selected = await selection
            assert selected["generation"] == str(int(generation) + 1)
            # Cancellation joins attachment or final publication before selection
            # can change the frozen scope; it never abandons a recorder.
            if stage == "start":
                assert len(runtime.captures.active) == 1
                active = next(iter(runtime.captures.active.values()))
                assert active.owner == session.id
            else:
                assert not runtime.captures.active
                row = runtime.captures.rows[request.id]
                assert row["status"] == "complete"
                assert row["source_id"] in runtime.capture_map
                assert not active.recorder._thread.is_alive()
        finally:
            release.set()
            for task in (capture, selection):
                if task is not None:
                    await asyncio.gather(task, return_exceptions=True)
            await runtime.close()
            await registry.close()
            await client.aclose()

    asyncio.run(scenario())


def _perpetual_api_configuration(
    instrument, *, funding_clock=None, funding_interval_ns=1_000_000_000
):
    settlement = instrument.settlement.asset_id
    return {
        "balances": [
            {
                "venue": instrument.venue,
                "asset_id": settlement,
                "available": "100000",
                "provenance": "explicit regression collateral",
            }
        ],
        "fees": [
            {
                "instrument_id": instrument.instrument_id,
                "fee_bps": "0",
                "fee_provenance": "explicit regression zero trading fee",
                "fee_date": "2020-01-01",
                "fee_asset_id": settlement,
            }
        ],
        "risk_models": [
            {
                "instrument_id": instrument.instrument_id,
                "leverage": "2",
                "maintenance_margin_rate": "0.01",
                "liquidation_fee_rate": "0.001",
                "provenance": "explicit regression isolated risk",
                "asof_wall_ns": "0",
            }
        ],
        "funding_models": [
            {
                "instrument_id": instrument.instrument_id,
                "mode": "periodic" if funding_clock is not None else "none",
                "provenance": "explicit regression funding model",
                "asof_wall_ns": "0",
                **(
                    {
                        "rate": "0.0001",
                        "interval_ns": str(funding_interval_ns),
                        "first_wall_ns": str(
                            funding_clock.wall_ns + funding_interval_ns
                        ),
                    }
                    if funding_clock is not None
                    else {}
                ),
            }
        ],
    }


@pytest.mark.parametrize("boundary", ("observation", "query"))
def test_funding_freeze_isolates_live_charts_and_new_cohort_run(
    tmp_path, monkeypatch, boundary
):
    from dataclasses import replace
    from decimal import Decimal
    from src.workstation import paper
    from src.workstation.api import PaperConfigureRequest, PaperQuery, PaperOrderInput
    from src.workstation.paper import PaperOrderRequest
    from src.workstation.runtime import dto

    async def scenario():
        instruments = tuple(
            next(
                spec.instrument
                for spec in demo_source().streams
                if spec.instrument.venue == "hyperliquid"
                and spec.instrument.base.ticker == base
            )
            for base in ("BTC", "ETH")
        )
        runtime, registry, instrument = live_runtime(tmp_path, instruments=instruments)
        try:
            session = await runtime.create("live", "live", instrument.instrument_id)
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0.001)
            identity = {"session_id": session.id, "generation": str(session.generation)}

            def open_position():
                now = session._command_now()
                assert now.wall_ns is not None
                # Configure and submit at one genuine source-clock reading: the
                # 1 ns model must not accrue wall-clock setup time as funding.
                with monkeypatch.context() as clock_patch:
                    clock_patch.setattr(session, "_now", lambda: now)
                    session._paper_configure(
                        PaperConfigureRequest(
                            **identity,
                            **_perpetual_api_configuration(
                                instrument, funding_clock=now, funding_interval_ns=1
                            ),
                        )
                    )
                    session.paper.submit(
                        PaperOrderRequest(
                            instrument.instrument_id, "buy", Decimal("0.1")
                        ),
                        now=now,
                        delivery_index=session.delivery,
                    )
                    paid_at = replace(
                        now, mono_ns=now.mono_ns + 1, wall_ns=now.wall_ns + 1
                    )
                    session.paper.advance_time(paid_at)
                snapshot = session.paper.snapshot(None)
                position = snapshot.perpetual_positions[0]
                assert position.quantity == Decimal("0.1")
                assert len(snapshot.funding_payments) == 1
                assert snapshot.funding_payments[0].at == paid_at
                assert snapshot.funding_payments[0].amount == Decimal("0.6")
                assert position.funding_paid == Decimal("0.6")
                assert position.isolated_collateral == Decimal("2999.45")
                # Restore the real clock, then cap the valid paid prefix before
                # the worker yields. The next due payment must freeze, not mutate.
                monkeypatch.setattr(paper, "MAX_PERPETUAL_RECORDS", 1)
                return (
                    snapshot.run.run_id,
                    dto(session.paper_store.archived_snapshot(snapshot.run.run_id)),
                    tuple(session.paper._reservations.values()),
                )

            run_id, archive_before, reservations_before = await session.work(
                open_position
            )
            accounting_delivery = archive_before["delivery_index"]
            if boundary == "query":
                queried = await session.work(
                    session._paper_query, PaperQuery(**identity)
                )
                assert "paper_frozen" in queried["snapshot"]["reasons"]
            feed = next(
                entry.supervisor
                for key, entry in registry._entries.items()
                if key.instrument_id == instrument.instrument_id
                and key.channel == "book"
            )
            for quantity in ("3", "4"):
                before = session.delivery
                feed._receive(
                    json.dumps(
                        {
                            "channel": "l2Book",
                            "data": {
                                "coin": instrument.native_symbol,
                                "time": 1700000000001,
                                "levels": [
                                    [{"px": "60000", "sz": quantity, "n": 1}],
                                    [{"px": "60001", "sz": "2", "n": 1}],
                                ],
                            },
                        }
                    ).encode(),
                    "ws",
                    "wss://api.hyperliquid.xyz/ws",
                    feed.epoch,
                )
                raw = feed.queue.get_nowait()
                feed.queued_bytes -= len(raw.payload)
                await feed._process(raw)
                async with asyncio.timeout(5):
                    while session.delivery <= before or session.live_inflight:
                        await asyncio.sleep(0.001)
                frame = await session.frame()
                assert frame["status"] == "live"
                assert frame["book"]["bids"][0]["quantity"] == quantity
            queried = await session.work(session._paper_query, PaperQuery(**identity))
            assert queried["snapshot"]["delivery_index"] == accounting_delivery
            assert "funding_catchup_limit" in queried["snapshot"]["reasons"]
            archived_run = archive_before["run"]
            assert queried["snapshot"]["run"] == {
                **{
                    key: value
                    for key, value in archived_run.items()
                    if key != "instruments"
                },
                "instrument_metadata": [
                    {
                        "instrument_id": instrument["instrument_id"],
                        "metadata_version": instrument["metadata_version"],
                    }
                    for instrument in archived_run["instruments"]
                ],
            }
            for field in (
                "delivery_index",
                "assumptions",
                "at",
                "balances",
                "orders",
                "positions",
                "funding_payments",
                "liquidations",
            ):
                assert queried["snapshot"][field] == archive_before[field]
            # The query adds only its bounded-presentation count to archived fills.
            assert queried["snapshot"]["fills"] == [
                {**fill, "consumed_levels_omitted": 0}
                for fill in archive_before["fills"]
            ]
            for frozen, archived in zip(
                queried["snapshot"]["perpetual_positions"],
                archive_before["perpetual_positions"],
                strict=True,
            ):
                for field, value in archived.items():
                    if field in (
                        "mark_price",
                        "unrealized_pnl",
                        "equity",
                        "maintenance_margin",
                        "shortfall",
                    ):
                        assert frozen[field] is None
                    elif field == "reasons":
                        assert frozen[field] == list(
                            dict.fromkeys(
                                (
                                    *value,
                                    "funding_record_capacity_exhausted",
                                    "paper_frozen",
                                    "funding_catchup_limit",
                                )
                            )
                        )
                    else:
                        assert frozen[field] == value
            archive_after = await session.work(
                lambda: dto(session.paper_store.archived_snapshot(run_id))
            )
            assert queried["snapshot"]["reasons"] == [
                "paper_frozen",
                "funding_catchup_limit",
            ]
            # Freeze persists status and unavailable current valuations, not a
            # new accounting transition or a fabricated recovery of live marks.
            assert archive_after == {
                **archive_before,
                "reasons": [
                    "paper_frozen",
                    "funding_catchup_limit",
                    *archive_before["reasons"],
                ],
                "perpetual_positions": queried["snapshot"]["perpetual_positions"],
            }
            assert (
                await session.work(lambda: tuple(session.paper._reservations.values()))
                == reservations_before
            )
            with pytest.raises(paper.PaperError, match="funding_catchup_limit"):
                await session.work(
                    session._paper_order,
                    PaperOrderInput(
                        **identity, side="sell", quantity="0.1", reduce_only=True
                    ),
                )

            # Frozen paper cannot prevent native selection or retain stale financial
            # metadata/books when the user explicitly starts a new child simulation.
            replacement = instruments[1]
            selected = await runtime.select(
                session, str(session.generation), replacement.instrument_id
            )
            assert selected["selection"]["instrument_id"] == replacement.instrument_id
            identity["generation"] = str(session.generation)
            async with asyncio.timeout(5):
                while session.live_queue.qsize() or session.live_inflight:
                    await asyncio.sleep(0.001)
            fresh = await session.work(
                session._paper_configure,
                PaperConfigureRequest(
                    **identity, **_perpetual_api_configuration(replacement)
                ),
            )
            assert fresh["snapshot"]["run"]["parent_run_id"] == run_id
            assert fresh["snapshot"]["run"]["run_id"] != run_id
            assert "paper_frozen" not in fresh["snapshot"]["reasons"]
            assert fresh["capability"]["instrument_id"] == replacement.instrument_id
            opened = await session.work(
                session._paper_order,
                PaperOrderInput(**identity, side="buy", quantity="0.1"),
            )
            position = opened["snapshot"]["perpetual_positions"][0]
            assert position["instrument_id"] == replacement.instrument_id
            assert position["quantity"] == "0.1"
            assert position["entry_price"] == "60001"
            closed = await session.work(
                session._paper_order,
                PaperOrderInput(
                    **identity, side="sell", quantity="0.2", reduce_only=True
                ),
            )
            assert closed["snapshot"]["perpetual_positions"][0]["quantity"] == "0"
            assert closed["snapshot"]["orders"][-1]["request"]["reduce_only"] is True
            assert (
                await session.work(
                    lambda: dto(session.paper_store.archived_snapshot(run_id))
                )
                == archive_after
            )
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "reason", ("funding_catchup_limit", "unexpected_accounting_fault")
)
def test_paper_query_catches_only_funding_limit(tmp_path, monkeypatch, reason):
    from src.workstation.api import PaperQuery
    from src.workstation.paper import PaperError

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        try:
            session = await runtime.create("live", "live", instrument.instrument_id)
            calls = []

            def fail(now):
                calls.append(now)
                raise PaperError(reason)

            monkeypatch.setattr(session.paper, "advance_time", fail)
            request = PaperQuery(
                session_id=session.id, generation=str(session.generation)
            )
            if reason == "funding_catchup_limit":
                first = await session.work(session._paper_query, request)
                second = await session.work(session._paper_query, request)
                assert first["snapshot"] == second["snapshot"]
                assert "paper_frozen" in second["snapshot"]["reasons"]
                assert len(calls) == 1
            else:
                with pytest.raises(PaperError, match=reason):
                    await session.work(session._paper_query, request)
                assert session.paper.frozen_reason is None
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_frozen_replay_resume_is_atomic_and_archive_survives_restart(
    tmp_path, memory_source, monkeypatch
):
    from decimal import Decimal
    from src.workstation import paper
    from src.workstation.api import (
        PaperConfigureRequest,
        PaperOrderInput,
        PaperQuery,
        PaperRunRequest,
    )
    from src.workstation.runtime import dto

    async def scenario():
        instrument = next(
            spec.instrument
            for spec in memory_source.descriptor.streams
            if spec.instrument.venue == "hyperliquid"
            and spec.instrument.base.ticker == "BTC"
        )
        runtime = offline_runtime(memory_source, state_dir=tmp_path)
        try:
            session = await runtime.create(
                "demo", instrument_id=instrument.instrument_id
            )
            identity = {"session_id": session.id, "generation": str(session.generation)}
            now = await session.work(lambda: session.paper.snapshot(None).at)
            assert now.wall_ns is not None
            # Keep the same positive capacity during opening and reconstruction.
            # A one-second source interval admits one real payment before overflow.
            monkeypatch.setattr(paper, "MAX_PERPETUAL_RECORDS", 1)
            await session.work(
                session._paper_configure,
                PaperConfigureRequest(
                    **identity,
                    **_perpetual_api_configuration(instrument, funding_clock=now),
                ),
            )
            opened = await session.work(
                session._paper_order,
                PaperOrderInput(**identity, side="buy", quantity="0.1"),
            )
            assert opened["snapshot"]["perpetual_positions"][0]["quantity"] == "0.1"
            frozen_id = opened["snapshot"]["run"]["run_id"]

            def advance_until_frozen():
                for _ in range(
                    session.replay.cursor.delivery_index,
                    memory_source.total_deliveries,
                ):
                    session.replay.step()
                    if session.paper.frozen_reason is not None:
                        break
                assert session.paper.frozen_reason == "funding_catchup_limit"
                snapshot = session.paper.snapshot(None)
                assert len(snapshot.funding_payments) == 1
                payment = snapshot.funding_payments[0]
                assert payment.at.wall_ns == now.wall_ns + 1_000_000_000
                assert payment.quantity == Decimal("0.1")
                assert payment.rate == Decimal("0.0001")
                assert payment.amount == (
                    payment.quantity * payment.mark_price * payment.rate
                )
                position = snapshot.perpetual_positions[0]
                original_position = opened["snapshot"]["perpetual_positions"][0]
                assert position.quantity == Decimal(original_position["quantity"])
                assert position.initial_margin == Decimal(
                    original_position["initial_margin"]
                )
                assert position.funding_paid == payment.amount
                assert position.isolated_collateral == (
                    Decimal(original_position["isolated_collateral"]) - payment.amount
                )
                archive = dto(session.paper_store.archived_snapshot(frozen_id))
                assert archive["balances"] == opened["snapshot"]["balances"]
                assert archive["orders"] == opened["snapshot"]["orders"]
                assert opened["snapshot"]["fills"] == [
                    {**fill, "consumed_levels_omitted": 0} for fill in archive["fills"]
                ]
                assert archive["funding_payments"] == dto(snapshot.funding_payments)
                assert archive["liquidations"] == []
                frozen_delivery = snapshot.delivery_index
                session.replay.step(3)
                assert session.paper.snapshot(None).delivery_index == frozen_delivery
                assert session.replay.cursor.delivery_index > frozen_delivery
                assert dto(session.paper_store.archived_snapshot(frozen_id)) == archive
                return archive

            original_archive = await session.work(advance_until_frozen)
            fresh = await session.work(
                session._paper_configure,
                PaperConfigureRequest(
                    **identity, **_perpetual_api_configuration(instrument)
                ),
            )
            child_id = fresh["snapshot"]["run"]["run_id"]
            assert fresh["snapshot"]["run"]["parent_run_id"] == frozen_id
            child = await session.work(
                session._paper_order,
                PaperOrderInput(**identity, side="sell", quantity="0.1"),
            )
            assert child["snapshot"]["perpetual_positions"][0]["quantity"] == "-0.1"
            assert child["snapshot"]["funding_payments"] == []

            def fingerprint():
                return (
                    session.paper,
                    dto(session.paper.snapshot(None)),
                    session.replay.cursor,
                    session.replay.state_hash,
                    session.generation,
                    session.alerts.snapshot(),
                    session.trade_history.checkpoint(),
                )

            before = await session.work(fingerprint)
            with pytest.raises(RuntimeFailure, match="paper_resume_incomplete"):
                await session.work(
                    session._paper_candidate,
                    PaperRunRequest(**identity, run_id=frozen_id),
                )
            assert await session.work(fingerprint) == before
            assert (
                await session.work(
                    lambda: dto(session.paper_store.archived_snapshot(frozen_id))
                )
                == original_archive
            )
            target = session.replay.cursor.delivery_index
        finally:
            await runtime.close()

        restarted = offline_runtime(memory_source, state_dir=tmp_path)
        try:
            session = await restarted.create(
                "demo", instrument_id=instrument.instrument_id
            )
            identity = {"session_id": session.id, "generation": str(session.generation)}
            assert (
                await session.work(
                    lambda: dto(session.paper_store.archived_snapshot(frozen_id))
                )
                == original_archive
            )
            await session.work(session.replay.seek_delivery, 0)
            before = await session.work(fingerprint)
            with pytest.raises(RuntimeFailure, match="paper_resume_incomplete"):
                await session.work(
                    session._paper_candidate,
                    PaperRunRequest(**identity, run_id=child_id),
                )
            assert await session.work(fingerprint) == before
            await session.work(session.replay.seek_delivery, target)
            before = await session.work(fingerprint)
            with pytest.raises(RuntimeFailure, match="paper_resume_incomplete"):
                await session.work(
                    session._paper_candidate,
                    PaperRunRequest(**identity, run_id=frozen_id),
                )
            assert await session.work(fingerprint) == before
            candidate = await session.work(
                session._paper_candidate, PaperRunRequest(**identity, run_id=child_id)
            )
            await session.work(session._resume_paper, candidate)
            identity["generation"] = str(session.generation)
            resumed = await session.work(session._paper_query, PaperQuery(**identity))
            assert (
                resumed["snapshot"]["perpetual_positions"]
                == child["snapshot"]["perpetual_positions"]
            )
            assert resumed["snapshot"]["balances"] == child["snapshot"]["balances"]
            assert (
                resumed["snapshot"]["run"]["config"]
                == child["snapshot"]["run"]["config"]
            )
            assert (
                await session.work(
                    lambda: dto(session.paper_store.archived_snapshot(frozen_id))
                )
                == original_archive
            )
        finally:
            await restarted.close()

    asyncio.run(scenario())


def test_empty_creation_baseline_survives_runtime_resume_and_real_continuation(
    tmp_path, memory_source
):
    from decimal import Decimal

    from src.workstation.api import (
        PaperConfigureRequest,
        PaperOrderInput,
        PaperRunRequest,
    )
    from src.workstation.events import BookUpdate

    async def scenario():
        instrument = next(
            spec.instrument
            for spec in memory_source.descriptor.streams
            if spec.instrument.venue == "hyperliquid"
            and spec.instrument.base.ticker == "BTC"
        )
        runtime = offline_runtime(memory_source, state_dir=tmp_path)
        try:
            session = await runtime.create(
                "demo", instrument_id=instrument.instrument_id
            )
            identity = {"session_id": session.id, "generation": str(session.generation)}
            await session.work(
                session._paper_configure,
                PaperConfigureRequest(
                    **identity, **_perpetual_api_configuration(instrument)
                ),
            )
            # The runtime's explicit current books are genuinely executable.
            control = await session.work(
                session._paper_order,
                PaperOrderInput(**identity, side="buy", quantity="0.1"),
            )
            assert control["snapshot"]["perpetual_positions"][0]["quantity"] == "0.1"
            parent_id = control["snapshot"]["run"]["run_id"]

            def configure_empty():
                previous = session.paper.snapshot(None)
                retained = session.replay.books()
                assert any(
                    book.instrument_id == instrument.instrument_id for book in retained
                )
                assert session.replay.cursor.delivery_index > 0
                run_id = session.paper.configure(
                    previous.run.config,
                    now=session._command_now(),
                    delivery_index=session.replay.cursor.delivery_index,
                    books=(),
                    streams=session.streams,
                )
                assert session.replay.books() == retained
                return run_id

            run_id = await session.work(configure_empty)
            rejected = await session.work(
                session._paper_order,
                PaperOrderInput(**identity, side="buy", quantity="0.1"),
            )
            assert rejected["snapshot"]["fills"] == []
            assert rejected["snapshot"]["orders"][0]["status"] == "cancelled"
            assert (
                "instrument_not_observed"
                in rejected["snapshot"]["orders"][0]["reasons"]
            )
            original = await session.work(lambda: session.paper.snapshot(None))
            archived = await session.work(
                lambda: session.paper_store.archived_snapshot(run_id)
            )
            parent_archive = await session.work(
                lambda: session.paper_store.archived_snapshot(parent_id)
            )
            prefix = session.replay.cursor.delivery_index
        finally:
            await runtime.close()

        restarted = offline_runtime(memory_source, state_dir=tmp_path)
        try:
            session = await restarted.create(
                "demo", instrument_id=instrument.instrument_id
            )
            identity = {"session_id": session.id, "generation": str(session.generation)}
            await session.work(session.replay.seek_delivery, prefix)

            def fingerprint():
                return (
                    session.paper,
                    session.generation,
                    session.replay.cursor,
                    session.replay.state_hash,
                    session.engine.checkpoint(),
                    tuple(observer.checkpoint() for observer in session._observers()),
                    session.paper_store.archived_snapshot(run_id),
                    session.paper_store.archived_snapshot(parent_id),
                )

            before = await session.work(fingerprint)
            assert before[-2:] == (archived, parent_archive)
            candidate = await session.work(
                session._paper_candidate, PaperRunRequest(**identity, run_id=run_id)
            )
            assert await session.work(fingerprint) == before
            staged = await session.work(lambda: candidate.snapshot(None))
            for field in (
                "run",
                "delivery_index",
                "balances",
                "orders",
                "fills",
                "positions",
                "perpetual_positions",
                "funding_payments",
                "liquidations",
                "reasons",
            ):
                assert getattr(staged, field) == getattr(original, field)

            generation = session.generation
            await session.work(session._resume_paper, candidate)
            assert session.paper is candidate
            assert session.generation == generation + 1
            identity["generation"] = str(session.generation)
            rejected_again = await session.work(
                session._paper_order,
                PaperOrderInput(**identity, side="buy", quantity="0.1"),
            )
            assert rejected_again["snapshot"]["fills"] == []
            assert rejected_again["snapshot"]["orders"][-1]["status"] == "cancelled"
            assert (
                "instrument_not_observed"
                in rejected_again["snapshot"]["orders"][-1]["reasons"]
            )

            # Only a delivered book update, not retained projection state or
            # adoption itself, can supply execution evidence to this run.
            next_update = next(
                batch.delivery_index
                for batch in memory_source.iter_batches(start_delivery=prefix + 1)
                if any(
                    isinstance(event.payload, BookUpdate)
                    and event.key.instrument_id == instrument.instrument_id
                    for event in batch.events
                )
            )
            await session.work(session.replay.seek_delivery, next_update)
            continued = await session.work(
                session._paper_order,
                PaperOrderInput(**identity, side="buy", quantity="0.1"),
            )
            assert continued["snapshot"]["run"]["run_id"] == run_id
            assert continued["snapshot"]["perpetual_positions"][0]["quantity"] == "0.1"
            assert len(continued["snapshot"]["fills"]) == 1
            durable = await session.work(
                lambda: session.paper_store.archived_snapshot(run_id)
            )
            assert durable.perpetual_positions[0].quantity == Decimal("0.1")
            assert durable.fills[0].order_id == durable.orders[-1].order_id
            assert durable.orders[:1] == original.orders
            assert (
                await session.work(
                    lambda: session.paper_store.archived_snapshot(parent_id)
                )
                == parent_archive
            )
        finally:
            await restarted.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("refusal", ("legacy_baseline", "wrong_source"))
def test_durable_resume_refusal_preserves_owner_and_archives(
    tmp_path, memory_source, refusal
):
    from dataclasses import replace
    import sqlite3

    import httpx

    from src.workstation.api import (
        PaperConfigureRequest,
        PaperOrderInput,
        PaperRunRequest,
        create_app,
    )
    from src.workstation.paper import PaperError

    async def scenario():
        instrument = next(
            spec.instrument
            for spec in memory_source.descriptor.streams
            if spec.instrument.venue == "hyperliquid"
            and spec.instrument.base.ticker == "BTC"
        )
        runtime = offline_runtime(memory_source, state_dir=tmp_path)
        try:
            session = await runtime.create(
                "demo", instrument_id=instrument.instrument_id
            )
            identity = {"session_id": session.id, "generation": str(session.generation)}
            await session.work(
                session._paper_configure,
                PaperConfigureRequest(
                    **identity, **_perpetual_api_configuration(instrument)
                ),
            )
            opened = await session.work(
                session._paper_order,
                PaperOrderInput(**identity, side="buy", quantity="0.1"),
            )
            run_id = opened["snapshot"]["run"]["run_id"]
            archive = await session.work(
                lambda: session.paper_store.archived_snapshot(run_id)
            )
            assert archive.fills
        finally:
            await runtime.close()

        if refusal == "legacy_baseline":
            # A genuine v2 layout retains all commands and financial archives,
            # but has no proof of which creation books were accepted.
            with sqlite3.connect(tmp_path / "paper.sqlite3") as db:
                db.execute("DROP TABLE run_baselines")
                db.execute("PRAGMA user_version=2")
            source = memory_source
            reason = "paper_run_baseline_unavailable"
        else:
            source = replace(
                memory_source,
                descriptor=replace(
                    memory_source.descriptor,
                    source_id=memory_source.descriptor.source_id + "-different-source",
                ),
            )
            reason = "run_source_mismatch"

        restarted = offline_runtime(source, state_dir=tmp_path)
        try:
            session = await restarted.create(
                "demo", instrument_id=instrument.instrument_id
            )
            identity = {"session_id": session.id, "generation": str(session.generation)}
            await session.work(
                session._paper_configure,
                PaperConfigureRequest(
                    **identity, **_perpetual_api_configuration(instrument)
                ),
            )
            active = await session.work(
                session._paper_order,
                PaperOrderInput(**identity, side="sell", quantity="0.1"),
            )
            active_id = active["snapshot"]["run"]["run_id"]
            assert active["snapshot"]["perpetual_positions"][0]["quantity"] == "-0.1"

            def fingerprint():
                return (
                    session.paper,
                    session.generation,
                    session.status,
                    session.error,
                    session.replay.cursor,
                    session.replay.state_hash,
                    session.engine.checkpoint(),
                    tuple(observer.checkpoint() for observer in session._observers()),
                    session.paper_store.archived_snapshot(run_id),
                    session.paper_store.archived_snapshot(active_id),
                )

            before = await session.work(fingerprint)
            assert before[-2] == archive
            request = PaperRunRequest(**identity, run_id=run_id)
            with pytest.raises(PaperError, match=reason):
                await session.work(session._paper_candidate, request)
            assert await session.work(fingerprint) == before

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app(restarted)),
                base_url="http://127.0.0.1",
            ) as client:
                response = await client.post(
                    "/api/v1/paper/resume", json={**identity, "run_id": run_id}
                )
            assert response.status_code == 422
            assert response.json() == {"detail": reason}
            assert await session.work(fingerprint) == before
        finally:
            await restarted.close()

    asyncio.run(scenario())


def test_replay_observer_does_not_hide_other_paper_errors(memory_source, monkeypatch):
    from src.workstation.paper import PaperError

    async def scenario():
        runtime = offline_runtime(memory_source)
        try:
            session = await runtime.create("demo")

            def fail(*args):
                raise PaperError("unexpected_accounting_fault")

            monkeypatch.setattr(session.paper, "on_batch", fail)
            with pytest.raises(PaperError, match="unexpected_accounting_fault"):
                await session.work(session.replay.step)
            assert session.paper.frozen_reason is None
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_paper_capability_keeps_session_pinned_native_metadata(tmp_path):
    from dataclasses import replace
    from src.workstation.api import PaperQuery
    from src.workstation.instruments import native_order_constraints
    from src.workstation.runtime import dto

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        try:
            session = await runtime.create("live", "live", instrument.instrument_id)
            request = PaperQuery(
                session_id=session.id, generation=str(session.generation)
            )
            newest = replace(
                instrument,
                metadata_version=instrument.metadata_version + "-discovery",
                constraints=replace(instrument.constraints, min_base=None),
            )
            registry.catalog.instruments.apply_metadata(
                MetadataSnapshot("runtime-fixture", 2, "synthetic", (newest,))
            )
            assert registry.catalog.instruments.get(instrument.instrument_id) == newest
            result = await session.work(session._paper_query, request)
            assert (
                result["capability"]["metadata_version"] == instrument.metadata_version
            )
            assert result["capability"]["native_order_constraints"] == dto(
                native_order_constraints(instrument)
            )
            assert result["capability"]["supported"] is True
            assert (
                result["capability"]["settlement_asset_id"]
                == instrument.settlement.asset_id
            )
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_historical_paper_resume_replays_future_commands_with_mutation_fence(
    tmp_path, memory_source
):
    from src.workstation.api import (
        PaperConfigureRequest,
        PaperOrderInput,
        PaperQuery,
        PaperRunRequest,
    )
    from src.workstation.paper import PaperError

    async def scenario():
        instrument = next(
            spec.instrument
            for spec in memory_source.descriptor.streams
            if spec.instrument.venue == "hyperliquid"
            and spec.instrument.base.ticker == "BTC"
        )
        runtime = offline_runtime(memory_source, state_dir=tmp_path)
        try:
            session = await runtime.create(
                "demo", instrument_id=instrument.instrument_id
            )
            identity = {"session_id": session.id, "generation": str(session.generation)}
            await session.work(
                session._paper_configure,
                PaperConfigureRequest(
                    **identity, **_perpetual_api_configuration(instrument)
                ),
            )
            opened = await session.work(
                session._paper_order,
                PaperOrderInput(**identity, side="buy", quantity="0.1"),
            )
            run_id = opened["snapshot"]["run"]["run_id"]
            prefix = session.replay.cursor.delivery_index
            await session.work(session.replay.step)
            closed = await session.work(
                session._paper_order,
                PaperOrderInput(
                    **identity, side="sell", quantity="0.1", reduce_only=True
                ),
            )
            assert closed["snapshot"]["perpetual_positions"][0]["quantity"] == "0"
            target = session.replay.cursor.delivery_index
            assert target > prefix
        finally:
            await runtime.close()

        restarted = offline_runtime(memory_source, state_dir=tmp_path)
        try:
            session = await restarted.create(
                "demo", instrument_id=instrument.instrument_id
            )
            identity = {"session_id": session.id, "generation": str(session.generation)}
            request = PaperRunRequest(**identity, run_id=run_id)

            def fingerprint():
                return (
                    session.paper,
                    session.paper.checkpoint(),
                    session.replay.cursor,
                    session.replay.state_hash,
                    session.generation,
                    session.alerts.snapshot(),
                    session.trade_history.checkpoint(),
                    session.paper_store.archived_snapshot(run_id),
                )

            await session.work(session.replay.seek_delivery, 0)
            before = await session.work(fingerprint)
            with pytest.raises(RuntimeFailure, match="paper_resume_incomplete"):
                await session.work(session._paper_candidate, request)
            assert await session.work(fingerprint) == before

            await session.work(session.replay.seek_delivery, prefix)
            candidate = await session.work(session._paper_candidate, request)
            # A reconstructed candidate is not valid after its owner moves ahead.
            await session.work(session.replay.seek_delivery, target)
            before = await session.work(fingerprint)
            with pytest.raises(RuntimeFailure, match="paper_resume_incomplete"):
                await session.work(session._resume_paper, candidate)
            assert await session.work(fingerprint) == before

            await session.work(session.replay.seek_delivery, prefix)
            await session.work(session._resume_paper, candidate)
            identity["generation"] = str(session.generation)
            resumed = await session.work(session._paper_query, PaperQuery(**identity))
            assert "future_commands_fork_required" in resumed["snapshot"]["reasons"]
            assert resumed["snapshot"]["run"]["run_id"] == run_id
            for field in ("balances", "fills", "orders"):
                assert resumed["snapshot"][field] == opened["snapshot"][field]
            for historical, original in zip(
                resumed["snapshot"]["perpetual_positions"],
                opened["snapshot"]["perpetual_positions"],
                strict=True,
            ):
                for field, value in original.items():
                    if field in (
                        "mark_price",
                        "unrealized_pnl",
                        "equity",
                        "maintenance_margin",
                        "shortfall",
                    ):
                        assert historical[field] is None
                    elif field == "reasons":
                        assert "future_commands_fork_required" in historical[field]
                        assert set(value).issubset(historical[field])
                    else:
                        assert historical[field] == value
            before = await session.work(fingerprint)
            with pytest.raises(PaperError, match="future_commands_fork_required"):
                await session.work(
                    session._paper_order,
                    PaperOrderInput(**identity, side="sell", quantity="0.1"),
                )
            assert await session.work(fingerprint) == before

            # Explicitly forking remains available without rewriting future history.
            fork = await session.work(
                session._paper_configure,
                PaperConfigureRequest(
                    **identity, **_perpetual_api_configuration(instrument)
                ),
            )
            assert fork["snapshot"]["run"]["parent_run_id"] == run_id
            assert fork["snapshot"]["run"]["run_id"] != run_id
            assert not fork["snapshot"]["perpetual_positions"]
            candidate = await session.work(
                session._paper_candidate, PaperRunRequest(**identity, run_id=run_id)
            )
            await session.work(session._resume_paper, candidate)
            identity["generation"] = str(session.generation)
            await session.work(session.replay.seek_delivery, target)
            replayed = await session.work(session._paper_query, PaperQuery(**identity))
            assert (
                "future_commands_fork_required" not in replayed["snapshot"]["reasons"]
            )
            for field in (
                "balances",
                "perpetual_positions",
                "fills",
                "orders",
                "funding_payments",
                "liquidations",
            ):
                assert replayed["snapshot"][field] == closed["snapshot"][field]
            reopened = await session.work(
                session._paper_order,
                PaperOrderInput(**identity, side="buy", quantity="0.1"),
            )
            assert reopened["snapshot"]["perpetual_positions"][0]["quantity"] == "0.1"
            assert len(reopened["snapshot"]["fills"]) == 3
        finally:
            await restarted.close()

    asyncio.run(scenario())


def test_source_directory_and_metadata_projection_have_separate_validators(
    memory_source, monkeypatch
):
    import httpx
    from dataclasses import replace
    from src.workstation.api import create_app
    from src.workstation import runtime as runtime_module

    async def scenario():
        runtime = offline_runtime(memory_source)
        instrument = memory_source.descriptor.streams[0].instrument
        runtime.instruments[str(instrument.instrument_id)] = instrument
        runtime.source_instruments[runtime.demo_id] = (instrument,)
        original = runtime_module.dto
        serialized = []

        def observed(value):
            serialized.append(value)
            return original(value)

        monkeypatch.setattr(runtime_module, "dto", observed)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app(runtime)),
                base_url="http://127.0.0.1",
            ) as client:
                directory = await client.get("/api/v1/sources")
                assert directory.json()["instruments"] == []
                assert serialized == [()]
                url = "/api/v1/instruments"
                params = {"source_id": runtime.demo_id, "include_sources": "false"}
                metadata = await client.get(url, params=params)
                full = await client.get(url, params={"source_id": runtime.demo_id})
                assert metadata.json()["sources"] == []
                assert full.json()["sources"] == directory.json()["sources"]
                assert full.json()["instruments"] == metadata.json()["instruments"]
                assert (
                    len({r.headers["etag"] for r in (directory, metadata, full)}) == 3
                )
                runtime.sources[runtime.demo_id]["reasons"] = ["fresh source reason"]
                unchanged = await client.get(
                    url,
                    params=params,
                    headers={"If-None-Match": metadata.headers["etag"]},
                )
                assert unchanged.status_code == 304
                fresh = await client.get(
                    "/api/v1/sources",
                    headers={"If-None-Match": directory.headers["etag"]},
                )
                assert fresh.status_code == 200
                assert fresh.json()["sources"][0]["reasons"] == ["fresh source reason"]
                crossed = await client.get(
                    "/api/v1/sources",
                    headers={"If-None-Match": metadata.headers["etag"]},
                )
                assert crossed.status_code == 200
                runtime.source_instruments[runtime.demo_id] = (
                    replace(
                        instrument,
                        metadata_version=instrument.metadata_version + "-new",
                    ),
                )
                changed = await client.get(
                    url,
                    params=params,
                    headers={"If-None-Match": metadata.headers["etag"]},
                )
                assert changed.status_code == 200
                assert changed.headers["etag"] != metadata.headers["etag"]
                assert runtime._catalog_cache_bytes == sum(
                    len(value[1]) for value in runtime._catalog_cache.values()
                )
        finally:
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("boundary", ("overflow", "generation", "source"))
def test_frame_worker_completion_cannot_cache_obsolete_actionable_view(
    tmp_path, monkeypatch, boundary
):
    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        entered, release = threading.Event(), threading.Event()
        pending = None
        try:
            session = await runtime.create("live", "live", instrument.instrument_id)
            async with asyncio.timeout(5):
                while session.delivery < 4 or session.live_inflight:
                    await asyncio.sleep(0)
            original = session._view

            def held():
                result = original()
                assert result[0] is not None and result[3]["ready"]
                entered.set()
                assert release.wait(10)
                return result

            monkeypatch.setattr(session, "_view", held)
            pending = asyncio.create_task(session.frame())
            assert await asyncio.to_thread(entered.wait, 5)
            if boundary == "overflow":
                session.live_queue = asyncio.Queue(maxsize=1)
                event = live_trade_events(
                    session, instrument, 50, session.live_clock.reading.mono_ns + 1
                )
                session.offer(event, ())
                session.offer(event, ())
                assert session.status == "unavailable"
            elif boundary == "generation":
                session.generation += 1
            else:
                session.source_identity += ":replacement"
            release.set()
            frame = await pending
            assert frame["book"] is None
            assert frame["analytics"] is None
            assert frame["health"]["ready"] is False
            assert session.completed_view is None
            if boundary == "overflow":
                assert frame["status"] == "unavailable"
        finally:
            release.set()
            if pending is not None:
                await asyncio.gather(pending, return_exceptions=True)
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("operation", ("step", "select"))
@pytest.mark.parametrize("cancelled", (False, True))
def test_replay_mutation_failure_or_repeated_cancel_fences_partial_publication(
    memory_source, monkeypatch, operation, cancelled
):
    async def scenario():
        runtime = offline_runtime(memory_source)
        entered, release = threading.Event(), threading.Event()
        pending = None
        try:
            session = await runtime.create("demo")
            replay = session.replay
            original = session.paper.on_batch

            def late_observer(*args):
                original(*args)
                entered.set()
                assert release.wait(10)
                if not cancelled:
                    raise ValueError("late observer failed")

            monkeypatch.setattr(session.paper, "on_batch", late_observer)
            pending = asyncio.create_task(
                session.control(str(session.generation), "step")
                if operation == "step"
                else runtime.select(
                    session, str(session.generation), session.instrument_id
                )
            )
            assert await asyncio.to_thread(entered.wait, 5)
            if cancelled:
                for _ in range(2):
                    pending.cancel()
                    await asyncio.sleep(0)
                    assert not pending.done()
                    assert session.lock.locked()
                    assert session.active_work == 1
            release.set()
            with pytest.raises(asyncio.CancelledError if cancelled else ValueError):
                await pending
            assert session.status == "error"
            frame = await session.frame()
            assert frame["book"] is None and frame["analytics"] is None
            assert not frame["health"]["ready"]
            assert session.completed_view is None
            with pytest.raises(RuntimeFailure):
                await session.control(str(session.generation), "step")
            if not cancelled:
                assert replay.failed
            monkeypatch.setattr(session.paper, "on_batch", original)
            recovered = await session.control(str(session.generation), "reset")
            assert recovered["status"] == "paused"
            assert not replay.failed
            assert session.error is None
        finally:
            release.set()
            if pending is not None:
                await asyncio.gather(pending, return_exceptions=True)
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("boundary", ("overflow", "failed_bootstrap"))
def test_live_accounting_gap_preserves_open_perpetual_prefix_through_recovery(
    tmp_path, monkeypatch, boundary
):
    from src.workstation.api import PaperConfigureRequest, PaperOrderInput, PaperQuery
    from src.workstation.paper import PaperError

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        try:
            session = await runtime.create("live", "live", instrument.instrument_id)
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0)
            identity = {"session_id": session.id, "generation": str(session.generation)}
            await session.work(
                session._paper_configure,
                PaperConfigureRequest(
                    **identity, **_perpetual_api_configuration(instrument)
                ),
            )
            opened = await session.work(
                session._paper_order,
                PaperOrderInput(**identity, side="buy", quantity="0.1"),
            )
            before = opened["snapshot"]
            assert before["perpetual_positions"][0]["quantity"] == "0.1"
            if boundary == "overflow":
                # A first rejected delivery has no admitted consumer to wake it.
                # Its separate owned gap completion must still durably freeze.
                assert session.live_queue.empty() and session.live_inflight == 0
                with monkeypatch.context() as limit:
                    limit.setattr("src.workstation.runtime.LIVE_QUEUE_BYTES", 0)
                    session.offer(
                        live_trade_events(
                            session,
                            instrument,
                            80,
                            session.live_clock.reading.mono_ns + 1,
                        ),
                        (),
                    )
                    await session.live_loss_task
                assert session.status == "unavailable"
            else:
                original = session._initialize_live

                def fail(*args):
                    raise ValueError("bootstrap failed")

                monkeypatch.setattr(session, "_initialize_live", fail)
                with pytest.raises(ValueError, match="bootstrap failed"):
                    await runtime.select(
                        session, str(session.generation), instrument.instrument_id
                    )
                monkeypatch.setattr(session, "_initialize_live", original)
                assert session.status == "error"
            assert session.paper.frozen_reason.startswith("observation_gap:")
            frame = await runtime.select(
                session, str(session.generation), instrument.instrument_id
            )
            assert frame["status"] == "live"
            identity["generation"] = str(session.generation)
            recovered = await session.work(session._paper_query, PaperQuery(**identity))
            after = recovered["snapshot"]
            for key in (
                "balances",
                "fills",
                "funding_payments",
                "liquidations",
                "delivery_index",
                "orders",
            ):
                assert after[key] == before[key]
            assert after["run"]["run_id"] == before["run"]["run_id"]
            assert after["perpetual_positions"][0]["quantity"] == "0.1"
            assert "observation_gap" in after["reasons"]
            with pytest.raises(PaperError, match="observation_gap:"):
                await session.work(
                    session._paper_order,
                    PaperOrderInput(
                        **identity, side="sell", quantity="0.1", reduce_only=True
                    ),
                )
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("worker", ("_catalog_work", "_visual_work"))
def test_detached_projection_repeated_cancellation_retains_owner_until_completion(
    memory_source, worker
):
    async def scenario():
        runtime = offline_runtime(memory_source)
        entered, release = threading.Event(), threading.Event()
        completed = []
        pending = None

        def held():
            entered.set()
            assert release.wait(10)
            completed.append(True)
            return {"complete": True}

        try:
            pending = asyncio.create_task(getattr(runtime, worker)(held))
            assert await asyncio.to_thread(entered.wait, 5)
            for _ in range(2):
                pending.cancel()
                await asyncio.sleep(0)
                assert not pending.done()
                assert not completed
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await pending
            assert completed == [True]
        finally:
            release.set()
            if pending is not None:
                await asyncio.gather(pending, return_exceptions=True)
            await runtime.close()

    asyncio.run(scenario())


def test_level_cancelled_http_selection_keeps_lifecycle_until_worker_completes(
    memory_source, monkeypatch
):
    import anyio
    import httpx
    from src.workstation.api import create_app

    async def scenario():
        runtime = offline_runtime(memory_source)
        entered, release = threading.Event(), threading.Event()
        scopes, cancelled = [], []
        pending = None
        try:
            session = await runtime.create("demo")
            original = session.choose

            def held(instrument_id):
                entered.set()
                assert release.wait(10)
                return original(instrument_id)

            monkeypatch.setattr(session, "choose", held)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app(runtime)),
                base_url="http://127.0.0.1",
            ) as client:

                async def request():
                    with anyio.CancelScope() as scope:
                        scopes.append(scope)
                        try:
                            await client.post(
                                "/api/v1/subscriptions",
                                json={
                                    "session_id": session.id,
                                    "generation": str(session.generation),
                                    "instrument_id": session.instrument_id,
                                },
                            )
                            pytest.fail("cancelled selection reported success")
                        except asyncio.CancelledError:
                            cancelled.append(True)
                            raise

                pending = asyncio.create_task(request())
                assert await asyncio.to_thread(entered.wait, 5)
                scopes[0].cancel()
                for _ in range(3):
                    await asyncio.sleep(0)
                    assert not pending.done()
                    assert session.actions.locked() and session.lock.locked()
                    assert session.active_work == 1
                release.set()
                await pending
            assert cancelled == [True]
            assert session.status == "error"
            assert not session.actions.locked() and not session.lock.locked()
            frame = await session.frame()
            assert frame["book"] is None and not frame["health"]["ready"]
        finally:
            release.set()
            if pending is not None:
                await asyncio.gather(pending, return_exceptions=True)
            await runtime.close()

    asyncio.run(scenario())


def test_selecting_playing_replay_retains_truthful_paused_status(memory_source):
    async def scenario():
        runtime = offline_runtime(memory_source)
        try:
            session = await runtime.create("demo")
            playing = await session.control(str(session.generation), "play")
            assert playing["status"] == "playing"
            selected = await runtime.select(
                session, str(session.generation), session.instrument_id
            )
            assert selected["status"] == "paused"
            assert selected["replay"]["status"] == "paused"
            assert session.play_task is None
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_live_drain_failure_during_stop_freezes_exact_accounting_prefix(
    tmp_path, monkeypatch
):
    from src.workstation.api import PaperConfigureRequest

    async def scenario():
        runtime, registry, instrument = live_runtime(tmp_path)
        entered, release = threading.Event(), threading.Event()
        try:
            session = await runtime.create(
                "live", "live", str(instrument.instrument_id)
            )
            async with asyncio.timeout(5):
                while session.delivery < 4:
                    await asyncio.sleep(0.001)
            session.live_task.cancel()
            await asyncio.gather(session.live_task, return_exceptions=True)
            await session.work(
                session._paper_configure,
                PaperConfigureRequest(
                    session_id=session.id,
                    generation=str(session.generation),
                    balances=[
                        {
                            "venue": instrument.venue,
                            "asset_id": instrument.quote.asset_id,
                            "available": "100000",
                        }
                    ],
                    fees=[],
                ),
            )
            before = session.delivery
            before_paper = await session.work(
                session.paper.snapshot, session.live_clock.reading
            )
            original = session._apply_live_batch
            failure = ValueError("observer failed after complete first delivery")

            def failing_batch(batch, bootstrap=False):
                original(batch[:1], bootstrap)
                entered.set()
                if not release.wait(10):
                    raise RuntimeError("owner was not released")
                raise failure

            monkeypatch.setattr(session, "_apply_live_batch", failing_batch)
            start = session.live_clock.reading.mono_ns
            deliveries = [
                live_trade_events(session, instrument, ordinal, start + ordinal)
                for ordinal in range(1, 130)
            ]
            for events in deliveries:
                session.offer(events, ())
            session.live_task = asyncio.create_task(session.consume_live())
            assert await asyncio.to_thread(entered.wait, 5)
            for _ in range(3):
                session.live_task.cancel()
                await asyncio.sleep(0)
                assert not session.live_task.done()
                assert session.live_inflight == 128
                assert session.live_queue.qsize() == 1
            release.set()
            with pytest.raises(asyncio.CancelledError) as cancelled:
                async with asyncio.timeout(5):
                    await session.live_task
            assert cancelled.value.__cause__ is failure
            assert session.status == "error"
            assert session.error == str(failure)
            assert session.delivery == before + 1
            assert [
                batch.events
                for batch in session.history
                if batch.delivery_index > before
            ] == deliveries[:1]
            after_paper = await session.work(
                session.paper.snapshot, session.live_clock.reading
            )
            assert after_paper.delivery_index == before_paper.delivery_index + 1
            assert after_paper.balances == before_paper.balances
            assert after_paper.fills == before_paper.fills
            assert "paper_frozen" in after_paper.reasons
            assert any(
                "analytical_observer_failure" in reason
                for reason in after_paper.reasons
            )
            assert session.live_inflight == 0
            assert session.live_queue.qsize() == 1
            assert session.live_bytes == len(repr(deliveries[-1]))
            # Lifecycle cleanup, not stop/cancellation, retires queued ownership.
            await runtime.remove(session.id)
            assert session.live_queue.empty()
            assert session.live_bytes == 0
        finally:
            release.set()
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


async def wait_fixture_gate(event, *, owner, detail):
    """Bound a gate and surface a failed owner rather than waiting for its signal."""
    waiter = asyncio.create_task(event.wait())
    try:
        done, _ = await asyncio.wait(
            (waiter, owner), timeout=5, return_when=asyncio.FIRST_COMPLETED
        )
        if owner in done:
            try:
                owner.result()
            except BaseException as error:
                raise AssertionError(f"{detail}: owner exited before gate") from error
            raise AssertionError(f"{detail}: owner completed before gate")
        assert waiter in done, f"{detail}: gate not reached within 5 seconds"
    finally:
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)


async def ready_fixture_entry(entry):
    await wait_fixture_gate(
        entry.supervisor.fixture_ready,
        owner=entry.task,
        detail=f"initial native delivery for {entry.supervisor.key}",
    )


async def drain_fixture_session(session):
    """Join the real consumer, then deterministically deliver its accepted suffix."""
    if session.live_task is not None:
        session.live_task.cancel()
        await asyncio.gather(session.live_task, return_exceptions=True)
    async with session.lock:
        while not session.live_queue.empty():
            batch = session._take_live_batch(session.live_queue.get_nowait())
            await session._consume_live_batch(batch, True)


async def ready_fixture_session(runtime, registry, instrument):
    session = await runtime.create("live", "live", instrument.instrument_id)
    await asyncio.gather(
        *(ready_fixture_entry(entry) for entry in registry._entries.values())
    )
    await drain_fixture_session(session)
    return session


async def publish_fixture_book(registry, instrument, quantity):
    entry = next(
        entry
        for key, entry in registry._entries.items()
        if key.instrument_id == instrument.instrument_id and key.channel == "book"
    )
    await ready_fixture_entry(entry)
    feed = entry.supervisor
    message = {
        "channel": "l2Book",
        "data": {
            "coin": instrument.native_symbol,
            "time": 1700000001000,
            "levels": [
                [{"px": "60000", "sz": str(quantity), "n": 1}],
                [{"px": "60001", "sz": "2", "n": 1}],
            ],
        },
    }
    feed._receive(
        json.dumps(message).encode(), "ws", "wss://api.hyperliquid.xyz/ws", feed.epoch
    )
    raw = feed.queue.get_nowait()
    feed.queued_bytes -= len(raw.payload)
    await feed._process(raw)


@pytest.mark.parametrize("during_join", ("quiet", "book", "reset", "trade"))
def test_shared_hot_peer_join_registers_exact_prefix_and_seeds_book(
    tmp_path, monkeypatch, during_join
):
    from dataclasses import replace
    from src.workstation.events import Control

    async def scenario():
        instruments = tuple(
            next(
                spec.instrument
                for spec in demo_source().streams
                if spec.instrument.venue == "hyperliquid"
                and spec.instrument.base.ticker == ticker
            )
            for ticker in ("BTC", "ETH")
        )
        runtime, registry, primary = live_runtime(tmp_path, instruments=instruments)
        entered, release = asyncio.Event(), asyncio.Event()
        operation = None
        try:
            foreign = await ready_fixture_session(runtime, registry, instruments[1])
            session = await ready_fixture_session(runtime, registry, primary)
            prefix = tuple(session.history)
            original_work = session.work

            async def held_registration(fn, *args, **kwargs):
                if fn == session._replace_live_streams:
                    entered.set()
                    await release.wait()
                return await original_work(fn, *args, **kwargs)

            monkeypatch.setattr(session, "work", held_registration)
            operation = asyncio.create_task(
                runtime.compare(
                    session, str(session.generation), instruments[1].instrument_id, True
                )
            )
            await asyncio.wait_for(entered.wait(), 5)
            expected = None
            if during_join == "book":
                await publish_fixture_book(registry, instruments[1], 7)
            elif during_join in ("reset", "trade"):
                channel = "book" if during_join == "reset" else "trades"
                template = next(
                    event
                    for batch in reversed(foreign.history)
                    for event in batch.events
                    if event.key.channel == channel
                )
                expected = replace(
                    template,
                    ingest_ordinal=template.ingest_ordinal + 100,
                    receive_mono_ns=template.receive_mono_ns + 100,
                    payload=Control("source_change", "authored_join_reset")
                    if during_join == "reset"
                    else replace(template.payload, trade_id="join-new-print"),
                )
                registry._processed((expected,), None)
            release.set()
            await operation
            await drain_fixture_session(session)
            assert tuple(session.history)[: len(prefix)] == prefix
            peer_book = next(
                (
                    book
                    for book in session.live_books
                    if book.instrument_id == instruments[1].instrument_id
                ),
                None,
            )
            snapshot = await session.work(
                session.engine.snapshot,
                instruments[1].instrument_id,
                session.live_clock.reading,
            )
            if during_join == "reset":
                assert peer_book is None
                assert any(expected in batch.events for batch in session.history)
            else:
                assert peer_book is not None
                assert peer_book.bids[0].quantity == (7 if during_join == "book" else 1)
                assert any(metric.value is not None for metric in snapshot.metrics)
                assert bool(snapshot.tape) == (during_join == "trade")
                if expected is not None:
                    assert snapshot.tape[-1].trade.trade_id == "join-new-print"
            assert all(
                status.reference_count == 2
                for status in registry.snapshot()
                if status.key.instrument_id == instruments[1].instrument_id
            )
        finally:
            release.set()
            if operation:
                await asyncio.gather(operation, return_exceptions=True)
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_cancelled_peer_remove_joins_observer_filter_and_shared_lease_release(
    tmp_path, monkeypatch
):
    async def scenario():
        instruments = tuple(
            next(
                spec.instrument
                for spec in demo_source().streams
                if spec.instrument.venue == "hyperliquid"
                and spec.instrument.base.ticker == ticker
            )
            for ticker in ("BTC", "ETH")
        )
        runtime, registry, primary = live_runtime(tmp_path, instruments=instruments)
        entered, release = asyncio.Event(), asyncio.Event()
        operation = None
        try:
            await ready_fixture_session(runtime, registry, instruments[1])
            session = await ready_fixture_session(runtime, registry, primary)
            await runtime.compare(
                session, str(session.generation), instruments[1].instrument_id, True
            )
            original_work = session.work

            async def held_removal(fn, *args, **kwargs):
                if fn == session._replace_live_streams:
                    entered.set()
                    await release.wait()
                return await original_work(fn, *args, **kwargs)

            monkeypatch.setattr(session, "work", held_removal)
            operation = asyncio.create_task(
                runtime.compare(
                    session,
                    str(session.generation),
                    instruments[1].instrument_id,
                    False,
                )
            )
            await asyncio.wait_for(entered.wait(), 5)
            operation.cancel()
            await original_work(lambda: None)
            operation.cancel()
            assert not operation.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await operation
            assert not session.peers
            assert session.live_keys == session.primary_keys
            assert all(spec.instrument == primary for spec in session.streams)
            assert all(
                book.instrument_id == primary.instrument_id
                for book in session.live_books
            )
            assert all(status.reference_count == 1 for status in registry.snapshot())
            frame = await session.frame()
            assert frame["selection"]["comparison_ids"] == []
            assert frame["selection"]["instrument_id"] == primary.instrument_id
        finally:
            release.set()
            if operation:
                await asyncio.gather(operation, return_exceptions=True)
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("cancel_selection", (False, True))
def test_same_primary_keeps_callback_through_all_peer_closes(
    tmp_path, monkeypatch, cancel_selection
):
    from dataclasses import replace
    from src.workstation.api import PaperConfigureRequest, PaperOrderInput
    from src.workstation.events import Control

    clock = [time.monotonic_ns(), time.time_ns()]
    # Freeze source observation time only. asyncio deadlines use monotonic(),
    # which must keep advancing while native workers and owner locks are joined.
    monkeypatch.setattr(time, "monotonic_ns", lambda: clock[0])
    monkeypatch.setattr(time, "time_ns", lambda: clock[1])

    async def scenario():
        primary = next(
            spec.instrument
            for spec in demo_source().streams
            if spec.instrument.venue == "hyperliquid"
            and spec.instrument.market_type == "spot"
        )
        peer = replace(
            primary,
            instrument_id="hyperliquid:info:spot:@999999",
            native_symbol="@999999",
            native_asset_id="999999",
        )
        runtime, registry, _ = live_runtime(tmp_path, instruments=(primary, peer))
        entered, release, applied = asyncio.Event(), asyncio.Event(), asyncio.Event()
        operation = None
        try:
            session = await ready_fixture_session(runtime, registry, primary)
            await runtime.compare(
                session, str(session.generation), peer.instrument_id, True
            )
            await runtime.compare(
                session, str(session.generation), primary.instrument_id, True, "context"
            )
            await asyncio.gather(
                *(ready_fixture_entry(entry) for entry in registry._entries.values())
            )
            await drain_fixture_session(session)
            identity = {"session_id": session.id, "generation": str(session.generation)}
            await session.work(
                session._paper_configure,
                PaperConfigureRequest(
                    **identity,
                    balances=[
                        {
                            "venue": primary.venue,
                            "asset_id": primary.quote.asset_id,
                            "available": "100000",
                        }
                    ],
                    fees=[
                        {
                            "instrument_id": primary.instrument_id,
                            "fee_bps": "0",
                            "fee_provenance": "authored regression",
                            "fee_date": "2025-01-01",
                            "fee_asset_id": primary.quote.asset_id,
                        }
                    ],
                    order_latency_ns="1000000000",
                ),
            )
            await session.work(
                session._paper_order,
                PaperOrderInput(
                    **identity,
                    instrument_id=primary.instrument_id,
                    side="buy",
                    quantity="1",
                ),
            )
            owners = {client for client, _streams in session.peers.values()}
            actual_release, actual_apply = registry.release_client, session._apply_live
            released = []
            loop = asyncio.get_running_loop()

            async def held_release(client):
                if client in owners:
                    released.append(client)
                    if len(released) == 1:
                        entered.set()
                        await asyncio.wait_for(release.wait(), 5)
                await actual_release(client)

            def observe_apply(events, books, event_bytes):
                actual_apply(events, books, event_bytes)
                if any(
                    isinstance(event.payload, Control)
                    and event.payload.reason_code == "during_peer_close"
                    for event in events
                ):
                    loop.call_soon_threadsafe(applied.set)

            monkeypatch.setattr(registry, "release_client", held_release)
            monkeypatch.setattr(session, "_apply_live", observe_apply)
            template = next(
                event
                for batch in reversed(session.history)
                for event in batch.events
                if event.key == session.key
            )
            operation = asyncio.create_task(
                runtime.select(session, str(session.generation), primary.instrument_id)
            )
            await wait_fixture_gate(
                entered, owner=operation, detail="first optional owner close"
            )
            assert session.lock.locked()
            assert session.unsubscribe is not None
            clock[0] += 2_000_000_000
            clock[1] += 2_000_000_000
            boundary = replace(
                template,
                ingest_ordinal=template.ingest_ordinal + 100,
                receive_mono_ns=clock[0],
                receive_wall_ns=clock[1],
                process_start_mono_ns=None,
                process_end_mono_ns=None,
                publish_mono_ns=None,
                raw_ref=None,
                sequence=None,
                checksum=None,
                payload=Control("source_change", "during_peer_close"),
            )
            registry._processed((boundary,), None)
            await wait_fixture_gate(
                applied, owner=operation, detail="primary boundary during peer close"
            )
            frozen = await session.work(lambda: session.paper.snapshot(None))
            assert frozen.orders[0].status == "pending" and not frozen.fills
            assert "observation_gap" in frozen.reasons
            if cancel_selection:
                operation.cancel()
                await session.work(lambda: None)
                assert not operation.done()
            release.set()
            if cancel_selection:
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(operation, 5)
            else:
                frame = await asyncio.wait_for(operation, 5)
                assert frame["selection"]["instrument_id"] == primary.instrument_id
            assert set(released) == owners
            assert not session.peers
            assert all(
                lease.client_id not in owners for lease in registry._leases.values()
            )
            after = await session.work(lambda: session.paper.snapshot(None))
            assert after.orders == frozen.orders and after.fills == frozen.fills
            assert after.balances == frozen.balances
        finally:
            release.set()
            if operation:
                await asyncio.wait_for(
                    asyncio.gather(operation, return_exceptions=True), 5
                )
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("pending_peer", (False, True))
def test_peer_loss_is_ordered_before_later_primary_delivery_and_paper_command(
    tmp_path, monkeypatch, pending_peer
):
    from dataclasses import replace
    from src.workstation import runtime as runtime_module
    from src.workstation.api import PaperConfigureRequest, PaperOrderInput, PaperQuery

    clock = [time.monotonic_ns(), time.time_ns()]
    monkeypatch.setattr(time, "monotonic_ns", lambda: clock[0])
    monkeypatch.setattr(time, "time_ns", lambda: clock[1])

    async def scenario():
        primary = next(
            spec.instrument
            for spec in demo_source().streams
            if spec.instrument.venue == "hyperliquid"
            and spec.instrument.market_type == "spot"
        )
        peer = replace(
            primary,
            instrument_id="hyperliquid:info:spot:@999999",
            native_symbol="@999999",
            native_asset_id="999999",
        )
        runtime, registry, _ = live_runtime(tmp_path, instruments=(primary, peer))
        try:
            session = await ready_fixture_session(runtime, registry, primary)
            await runtime.compare(
                session, str(session.generation), peer.instrument_id, True
            )
            await asyncio.gather(
                *(ready_fixture_entry(entry) for entry in registry._entries.values())
            )
            await drain_fixture_session(session)
            identity = {"session_id": session.id, "generation": str(session.generation)}
            await session.work(
                session._paper_configure,
                PaperConfigureRequest(
                    **identity,
                    balances=[
                        {
                            "venue": primary.venue,
                            "asset_id": primary.quote.asset_id,
                            "available": "100000",
                        }
                    ],
                    fees=[
                        {
                            "instrument_id": instrument.instrument_id,
                            "fee_bps": "0",
                            "fee_provenance": "authored regression",
                            "fee_date": "2025-01-01",
                            "fee_asset_id": instrument.quote.asset_id,
                        }
                        for instrument in (primary, peer)
                    ],
                    order_latency_ns="1000000000",
                ),
            )
            await session.work(
                session._paper_order,
                PaperOrderInput(
                    **identity,
                    instrument_id=peer.instrument_id
                    if pending_peer
                    else primary.instrument_id,
                    side="buy",
                    quantity="1",
                ),
            )
            before = await session.work(lambda: session.paper.snapshot(None))
            peer_book = next(
                book
                for book in session.live_books
                if book.instrument_id == peer.instrument_id
            )
            template = next(
                event
                for batch in reversed(session.history)
                for event in batch.events
                if event.key == peer_book.key
            )
            monkeypatch.setattr(runtime_module, "PEER_QUEUE_COUNT", 2)
            accepted = []
            for index in range(3):
                event = replace(
                    template,
                    ingest_ordinal=100 + index,
                    receive_mono_ns=clock[0] + index + 1,
                    receive_wall_ns=clock[1] + index + 1,
                    process_start_mono_ns=None,
                    process_end_mono_ns=None,
                    publish_mono_ns=None,
                    raw_ref=None,
                )
                book = replace(
                    peer_book, asof=event.ref(), revision=peer_book.revision + index + 1
                )
                session.offer((event,), (book,))
                if index < 2:
                    accepted.append(event)
            assert peer_book.key in session.peer_failures
            with pytest.raises(
                RuntimeFailure, match="paper observation prefix is pending"
            ):
                await session.work(session._paper_query, PaperQuery(**identity))
            clock[0] += 2_000_000_000
            clock[1] += 2_000_000_000
            later = live_trade_events(session, primary, 200, clock[0])
            session.offer(later, session.live_books)
            await drain_fixture_session(session)
            assert all(
                any(event in batch.events for batch in session.history)
                for event in accepted
            )
            assert any(later[0] in batch.events for batch in session.history)
            after = await session.work(lambda: session.paper.snapshot(None))
            if pending_peer:
                assert after.fills == before.fills and after.balances == before.balances
                assert after.orders == before.orders
                assert "observation_gap" in after.reasons
                assert after.at.mono_ns == accepted[-1].receive_mono_ns
            else:
                assert session.paper.frozen_reason is None
                assert after.orders[0].status == "filled"
                assert len(after.fills) == 1
                assert after.fills[0].instrument_id == primary.instrument_id
                with pytest.raises(RuntimeFailure, match="configured observed scope"):
                    await session.work(
                        session._paper_order,
                        PaperOrderInput(
                            **identity,
                            instrument_id=peer.instrument_id,
                            side="buy",
                            quantity="1",
                        ),
                    )
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_peer_removal_fences_paper_before_post_cut_primary_delivery(
    tmp_path, monkeypatch
):
    from dataclasses import replace
    from src.workstation import runtime as runtime_module
    from src.workstation.api import PaperConfigureRequest, PaperOrderInput, PaperQuery
    from src.workstation.events import Control

    clock = [time.monotonic_ns(), time.time_ns()]
    monkeypatch.setattr(time, "monotonic_ns", lambda: clock[0])
    monkeypatch.setattr(time, "time_ns", lambda: clock[1])

    async def scenario():
        primary = next(
            spec.instrument
            for spec in demo_source().streams
            if spec.instrument.venue == "hyperliquid"
            and spec.instrument.market_type == "spot"
        )
        peer = replace(
            primary,
            instrument_id="hyperliquid:info:spot:@999999",
            native_symbol="@999999",
            native_asset_id="999999",
        )
        runtime, registry, _ = live_runtime(tmp_path, instruments=(primary, peer))
        entered, release, removing = asyncio.Event(), asyncio.Event(), asyncio.Event()
        operation = None
        try:
            session = await ready_fixture_session(runtime, registry, primary)
            await runtime.compare(
                session, str(session.generation), peer.instrument_id, True
            )
            await asyncio.gather(
                *(ready_fixture_entry(entry) for entry in registry._entries.values())
            )
            await drain_fixture_session(session)
            identity = {"session_id": session.id, "generation": str(session.generation)}
            await session.work(
                session._paper_configure,
                PaperConfigureRequest(
                    **identity,
                    balances=[
                        {
                            "venue": peer.venue,
                            "asset_id": peer.quote.asset_id,
                            "available": "100000",
                        }
                    ],
                    fees=[
                        {
                            "instrument_id": peer.instrument_id,
                            "fee_bps": "0",
                            "fee_provenance": "authored regression",
                            "fee_date": "2025-01-01",
                            "fee_asset_id": peer.quote.asset_id,
                        }
                    ],
                    order_latency_ns="1000000000",
                ),
            )
            await session.work(
                session._paper_order,
                PaperOrderInput(
                    **identity,
                    instrument_id=peer.instrument_id,
                    side="buy",
                    quantity="1",
                ),
            )
            before = await session.work(lambda: session.paper.snapshot(None))
            book = next(
                book
                for book in session.live_books
                if book.instrument_id == peer.instrument_id
            )
            template = next(
                event
                for batch in reversed(session.history)
                for event in batch.events
                if event.key == book.key
            )
            original_work, original_join = session.work, runtime_module.join_owned

            async def held_apply(fn, *args, **kwargs):
                if fn == session._apply_live_batch and not entered.is_set():
                    entered.set()
                    await release.wait()
                return await original_work(fn, *args, **kwargs)

            def observe_join(awaitable):
                if session.removing_stream_ids:
                    removing.set()
                return original_join(awaitable)

            monkeypatch.setattr(session, "work", held_apply)
            monkeypatch.setattr(runtime_module, "join_owned", observe_join)
            first = live_trade_events(session, primary, 100, clock[0] + 1)
            session.offer(first, session.live_books)
            session.live_task = asyncio.create_task(session.consume_live())
            await wait_fixture_gate(
                entered,
                owner=session.live_task,
                detail="in-flight pre-removal delivery",
            )
            accepted = replace(
                template,
                ingest_ordinal=100,
                receive_mono_ns=clock[0] + 2,
                receive_wall_ns=clock[1] + 2,
                process_start_mono_ns=None,
                process_end_mono_ns=None,
                publish_mono_ns=None,
                raw_ref=None,
            )
            session.offer(
                (accepted,),
                (replace(book, asof=accepted.ref(), revision=book.revision + 1),),
            )
            frontier = session.live_admitted
            operation = asyncio.create_task(
                runtime.compare(
                    session, str(session.generation), peer.instrument_id, False
                )
            )
            await wait_fixture_gate(
                removing, owner=operation, detail="removal joining the in-flight owner"
            )
            assert session.live_inflight == 1
            reset = replace(
                accepted,
                ingest_ordinal=101,
                receive_mono_ns=clock[0] + 3,
                receive_wall_ns=clock[1] + 3,
                payload=Control("source_change", "during_peer_removal"),
                sequence=None,
                checksum=None,
            )
            registry._processed((reset,), None)
            assert session.live_admitted == frontier
            clock[0] += 2_000_000_000
            clock[1] += 2_000_000_000
            later = live_trade_events(session, primary, 200, clock[0])
            session.offer(later, registry.books())
            with pytest.raises(
                RuntimeFailure, match="paper observation prefix is pending"
            ):
                await session.work(session._paper_query, PaperQuery(**identity))
            release.set()
            await asyncio.wait_for(operation, 5)
            await drain_fixture_session(session)
            assert any(accepted in batch.events for batch in session.history)
            assert any(later[0] in batch.events for batch in session.history)
            assert not any(reset in batch.events for batch in session.history)
            after = await session.work(lambda: session.paper.snapshot(None))
            assert after.orders == before.orders
            assert after.fills == before.fills and after.balances == before.balances
            assert after.at.mono_ns == accepted.receive_mono_ns
            assert "observation_gap" in after.reasons
            assert json.loads(session.paper.frozen_reason.split(":", 1)[1])[
                "reason"
            ] == ("observation_departure")
            assert session.live_processed == session.live_admitted
            assert session.live_bytes == session.peer_bytes == session.peer_count == 0
        finally:
            release.set()
            if operation:
                await asyncio.wait_for(
                    asyncio.gather(operation, return_exceptions=True), 5
                )
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("failed_channel", ("book", "trades"))
def test_failed_peer_promotion_keeps_bootstrap_and_hot_primary_during_other_release(
    tmp_path, monkeypatch, failed_channel
):
    from dataclasses import replace
    from src.workstation import runtime as runtime_module
    from src.workstation.events import Control

    clock = [time.monotonic_ns(), time.time_ns()]
    monkeypatch.setattr(time, "monotonic_ns", lambda: clock[0])
    monkeypatch.setattr(time, "time_ns", lambda: clock[1])

    async def scenario():
        instruments = tuple(
            next(
                spec.instrument
                for spec in demo_source().streams
                if spec.instrument.venue == "hyperliquid"
                and spec.instrument.base.ticker == ticker
            )
            for ticker in ("BTC", "ETH")
        )
        primary, peer = instruments
        runtime, registry, _ = live_runtime(tmp_path, instruments=instruments)
        initializing, initialize_release = asyncio.Event(), asyncio.Event()
        closing, close_release = asyncio.Event(), asyncio.Event()
        applied = (asyncio.Event(), asyncio.Event())
        operation = None
        try:
            foreign = await ready_fixture_session(runtime, registry, peer)
            session = await ready_fixture_session(runtime, registry, primary)
            await runtime.compare(
                session, str(session.generation), peer.instrument_id, True
            )
            await runtime.compare(
                session, str(session.generation), primary.instrument_id, True, "context"
            )
            await asyncio.gather(
                *(ready_fixture_entry(entry) for entry in registry._entries.values())
            )
            await drain_fixture_session(session)
            template = next(
                event
                for batch in reversed(foreign.history)
                for event in batch.events
                if event.key.channel == failed_channel
            )
            original_owners = {spec.key: spec.stream_id for spec in foreign.streams}
            monkeypatch.setattr(runtime_module, "PEER_QUEUE_COUNT", 2)
            for index in range(3):
                event = replace(
                    template,
                    ingest_ordinal=100 + index,
                    receive_mono_ns=clock[0] + index + 1,
                    receive_wall_ns=clock[1] + index + 1,
                    process_start_mono_ns=None,
                    process_end_mono_ns=None,
                    publish_mono_ns=None,
                    raw_ref=None,
                )
                session.offer((event,), registry.books())
            await drain_fixture_session(session)
            assert template.key in session.peer_failures
            assert template.key in session.peer_settled
            assert session.telemetry["overflows"] == 1
            assert session.status == "live"
            clock[0] += 10
            clock[1] += 10
            closing_client = session.peers[("context", primary.instrument_id)][0]
            original_work = session.work
            original_release, original_apply = (
                registry.release_client,
                session._apply_live,
            )
            loop = asyncio.get_running_loop()
            deliveries = []

            async def held_initialize(fn, *args, **kwargs):
                if fn == session._initialize_live:
                    initializing.set()
                    await initialize_release.wait()
                return await original_work(fn, *args, **kwargs)

            async def held_release(client):
                if client == closing_client:
                    closing.set()
                    await close_release.wait()
                await original_release(client)

            def observe_apply(events, books, event_bytes):
                original_apply(events, books, event_bytes)
                for index, event in enumerate(deliveries):
                    if event in events:
                        loop.call_soon_threadsafe(applied[index].set)

            def publish(index):
                clock[0] += 1
                clock[1] += 1
                event = replace(
                    template,
                    ingest_ordinal=1000 + index,
                    receive_mono_ns=clock[0],
                    receive_wall_ns=clock[1],
                    process_start_mono_ns=None,
                    process_end_mono_ns=None,
                    publish_mono_ns=None,
                    raw_ref=None,
                    sequence=None,
                    checksum=None,
                    payload=Control("source_change", f"promoted-{index}")
                    if failed_channel == "book"
                    else replace(
                        template.payload,
                        trade_id=f"promoted-{index}",
                        dedup_key=f"promoted-{index}",
                    ),
                )
                deliveries.append(event)
                registry._processed((event,), None)

            monkeypatch.setattr(session, "work", held_initialize)
            monkeypatch.setattr(registry, "release_client", held_release)
            monkeypatch.setattr(session, "_apply_live", observe_apply)
            operation = asyncio.create_task(
                runtime.select(session, str(session.generation), peer.instrument_id)
            )
            await wait_fixture_gate(
                initializing, owner=operation, detail="new primary baseline sampled"
            )
            publish(0)
            initialize_release.set()
            await wait_fixture_gate(
                closing, owner=operation, detail="unrelated optional owner release"
            )
            await wait_fixture_gate(
                applied[0], owner=operation, detail="post-baseline bootstrap delivery"
            )
            publish(1)
            await wait_fixture_gate(
                applied[1],
                owner=operation,
                detail="hot primary during optional release",
            )
            assert all(
                status.stream_id == original_owners[status.key]
                and status.reference_count == 2
                for status in registry.snapshot()
                if status.key.instrument_id == peer.instrument_id
            )
            assert not session.peer_failures and not session.peer_settled
            close_release.set()
            frame = await asyncio.wait_for(operation, 5)
            assert frame["selection"]["instrument_id"] == peer.instrument_id
            assert all(
                any(event in batch.events for batch in session.history)
                for event in deliveries
            )
            if failed_channel == "book":
                assert not any(book.key == template.key for book in session.live_books)
            else:
                snapshot = await session.work(
                    session.engine.snapshot,
                    peer.instrument_id,
                    session.live_clock.reading,
                )
                assert [entry.trade.trade_id for entry in snapshot.tape] == [
                    "promoted-0",
                    "promoted-1",
                ]
            assert session.telemetry["overflows"] == 1
        finally:
            initialize_release.set()
            close_release.set()
            if operation:
                await asyncio.wait_for(
                    asyncio.gather(operation, return_exceptions=True), 5
                )
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_explicit_context_remains_queryable_without_candle_membership(tmp_path):
    from dataclasses import replace
    from src.workstation.api import ContextRequest

    async def scenario():
        primary = next(
            spec.instrument
            for spec in demo_source().streams
            if spec.instrument.venue == "hyperliquid"
            and spec.instrument.base.ticker == "BTC"
        )
        peer = replace(
            primary,
            instrument_id="hyperliquid:info:perpetual:BTCALT",
            native_symbol="BTCALT",
            native_asset_id="999999",
        )
        unrelated = next(
            spec.instrument
            for spec in demo_source().streams
            if spec.instrument.venue == "hyperliquid"
            and spec.instrument.base.ticker == "ETH"
        )
        runtime, registry, _ = live_runtime(
            tmp_path, instruments=(primary, peer, unrelated)
        )
        try:
            session = await ready_fixture_session(runtime, registry, primary)
            for instrument in (peer, unrelated):
                await runtime.compare(
                    session,
                    str(session.generation),
                    instrument.instrument_id,
                    True,
                    "context",
                )
            await asyncio.gather(
                *(ready_fixture_entry(entry) for entry in registry._entries.values())
            )
            await drain_fixture_session(session)
            result = await session.work(
                session._context_query,
                ContextRequest(
                    session_id=session.id,
                    generation=str(session.generation),
                ),
            )
            observations = {
                row["instrument"]["instrument_id"]: row
                for row in result["snapshot"]["contexts"]
            }
            assert (
                observations[unrelated.instrument_id]["value"]["open_interest"] == "100"
            )
            assert observations[peer.instrument_id]["value"]["mark"] == "60000.5"
            with pytest.raises(
                RuntimeFailure, match="not an active pinned native cohort"
            ):
                await session.work(
                    session._candle_input,
                    "1m",
                    10,
                    (primary.instrument_id, peer.instrument_id),
                )
            assert all(
                status.key.channel in ("reference", "context")
                for status in registry.snapshot()
                if status.key.instrument_id
                in (peer.instrument_id, unrelated.instrument_id)
            )
        finally:
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_mounted_controlled_recording_uses_shared_synthetic_classifier(
    tmp_path, monkeypatch
):
    from dataclasses import replace

    async def scenario():
        with await create_demo(tmp_path / "controlled", duration_seconds=1) as capture:
            path = capture.reader.path
        runtime = TerminalRuntime(captures=(path,))
        original = runtime._capture_descriptor

        def controlled_descriptor(location):
            manifest, identity = original(location)
            # An authored descriptor with the current controlled-evidence marker,
            # not the legacy demo fixture keys. Never rewrite recorded evidence.
            return replace(
                manifest, config=(("evidence_class", "synthetic_controlled"),)
            ), identity

        monkeypatch.setattr(runtime, "_capture_descriptor", controlled_descriptor)
        try:
            await runtime.start()
            await runtime.demo_task
            mounted = next(
                source
                for source in runtime.sources.values()
                if source["mode"] == "replay"
            )
            assert mounted["status"] == "ready"
            assert mounted["synthetic"] is True
        finally:
            await runtime.close()

    asyncio.run(scenario())
