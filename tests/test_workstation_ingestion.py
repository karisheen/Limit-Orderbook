"""Offline supervision faults and retained public payloads; no external sockets."""

import asyncio
from dataclasses import replace
from decimal import Decimal
import time

import httpx
import pytest

from src.workstation.adapter_catalog import AdapterCatalog, VenueStatus
from src.workstation.adapters.base import (
    DecodeError,
    DecodedEvent,
    DecodeResult,
    TransportRequest,
)
from src.workstation.book import BookReducer
from src.workstation.events import (
    BookUpdate,
    Control,
    Gap,
    LevelChange,
    SubscriptionKey,
    Trade,
    synthetic_envelope,
)
from src.workstation.ingestion import (
    FeedCallbacks,
    FeedFault,
    FeedSupervisor,
    ReceiveBoundary,
    SinkOverflow,
    SupervisorConfig,
)
from src.workstation.instruments import MetadataSnapshot, synthetic_instrument
from src.workstation.quality import Capabilities
from src.workstation.subscriptions import PresentationQueue, SubscriptionRegistry
from src.workstation.transport import (
    PublicTransportError,
    fetch_public,
    retry_after_seconds,
)


class FixtureAdapter:
    def __init__(self, *, ws=True, snapshot=True):
        self.ws, self.snapshot = ws, snapshot

    def capabilities(self, instrument, key):
        return Capabilities(snapshot=True, trades=True)

    def new_reducer(self, instrument, key):
        return BookReducer(
            instrument, key, capabilities=self.capabilities(instrument, key)
        )

    def ws_endpoint(self, instrument, key):
        return "wss://fixture.example/ws" if self.ws else None

    def snapshot_request(self, instrument, key):
        return (
            TransportRequest("GET", "https://fixture.example/snapshot")
            if self.snapshot
            else None
        )

    def subscription_requests(self, instrument, key):
        return (
            TransportRequest(
                "WS", self.ws_endpoint(instrument, key), b'{"subscribe":true}'
            ),
        )

    def decode(self, frame, instrument, key):
        if frame.payload == b"bad":
            return DecodeResult(
                error=DecodeError(
                    "bad_json", frame.payload_sha256, "synthetic malformed payload"
                )
            )
        if frame.payload == b"heartbeat":
            return DecodeResult(controls=(Control("heartbeat"),))
        if frame.payload == b"ack":
            return DecodeResult(controls=(Control("ack"),))
        if frame.payload == b"reject":
            return DecodeResult(controls=(Control("rejection", "unsupported_symbol"),))
        if frame.payload.startswith(b"trade"):
            return DecodeResult(
                events=(
                    DecodedEvent(
                        Trade(
                            "one", frame.payload.decode(), Decimal("100"), Decimal("1")
                        )
                    ),
                )
            )
        update = BookUpdate(
            "snapshot",
            (
                LevelChange("bid", Decimal("99"), Decimal("1")),
                LevelChange("ask", Decimal("101"), Decimal("1")),
            ),
        )
        return DecodeResult(events=(DecodedEvent(update),))


class FixtureSocket:
    def __init__(self, messages=(), *, repeat=None, fail_open=False):
        self.messages = list(messages)
        self.repeat = repeat
        self.fail_open = fail_open
        self.sent = []
        self.closed = False
        self.opened = False

    async def __aenter__(self):
        if self.fail_open:
            raise OSError("synthetic connection failure")
        self.opened = True
        return self

    async def __aexit__(self, *args):
        self.closed = True

    def __aiter__(self):
        return self

    async def __anext__(self):
        await asyncio.sleep(0.001)
        if self.messages:
            return self.messages.pop(0)
        if self.repeat is not None:
            return self.repeat
        await asyncio.Event().wait()
        raise StopAsyncIteration

    async def send(self, body):
        self.sent.append(body)


def supervisor(
    *,
    adapter=None,
    callbacks=None,
    config=None,
    ws_connect=None,
    http_fetch=None,
    channel="book",
):
    instrument = synthetic_instrument()
    key = SubscriptionKey.for_instrument(instrument, channel=channel)
    options = {}
    if ws_connect is not None:
        options["ws_connect"] = ws_connect
    if http_fetch is not None:
        options["http_fetch"] = http_fetch
    return FeedSupervisor(
        adapter or FixtureAdapter(),
        instrument,
        key,
        callbacks=callbacks,
        config=config or SupervisorConfig(),
        **options,
    )


def fast_config(**overrides):
    return SupervisorConfig(
        **dict(
            dict(
                ack_timeout=0.03,
                snapshot_timeout=0.05,
                silence_timeout=0.03,
                valid_data_timeout=0.04,
                poll_interval=0.005,
                ws_recovery_interval=0.02,
                backoff_base=0.001,
                backoff_max=0.005,
                circuit_cooldown=0.01,
            ),
            **overrides,
        )
    )


def test_shared_receive_boundary_assigns_global_ordinals():
    boundary = ReceiveBoundary()
    a = boundary.frame("a", "ca", 1, "ws", "endpoint", b"one")
    b = boundary.frame("b", "cb", 1, "rest", "endpoint", b"two")
    assert (a.ingest_ordinal, b.ingest_ordinal) == (1, 2)
    assert a.clock_id == b.clock_id and a.session_id == b.session_id
    assert b.receive_mono_ns >= a.receive_mono_ns


@pytest.mark.parametrize("bound", ["count", "bytes"])
def test_required_queue_overflow_is_out_of_band_and_raw_preserved(bound):
    async def scenario():
        raw, events, books = [], [], []
        config = SupervisorConfig(
            queue_count=1 if bound == "count" else 10,
            queue_bytes=3 if bound == "bytes" else 100,
        )
        feed = supervisor(
            callbacks=FeedCallbacks(
                raw=raw.append, events=events.extend, book=books.append
            ),
            config=config,
        )
        feed._start_epoch(False)
        feed._receive(b"ok", "ws", "endpoint", feed.epoch)
        feed._receive(b"ok", "ws", "endpoint", feed.epoch)
        assert len(raw) == 2 and feed.queue.qsize() == 1
        assert feed._fault.is_set()
        with pytest.raises(FeedFault, match="required_queue_overflow"):
            await feed._consume(time.monotonic(), require_ack=False)
        feed._gap(feed._fault_reason)
        assert isinstance(events[-1].payload, Gap)
        assert events[-1].ingest_ordinal > raw[-1].ingest_ordinal
        assert feed.lifecycle == "resynchronizing"

    asyncio.run(scenario())


def test_buffered_reader_yields_between_required_frames():
    async def scenario():
        raw, events = [], []
        exhausted = asyncio.Event()
        hold_open = asyncio.Event()

        class BufferedSocket:
            def __init__(self):
                self.remaining = 64

            def __aiter__(self):
                return self

            async def __anext__(self):
                if not self.remaining:
                    exhausted.set()
                    await hold_open.wait()
                    raise StopAsyncIteration
                self.remaining -= 1
                # Buffered websocket receives need not suspend.
                return b"ok"

        feed = supervisor(callbacks=FeedCallbacks(raw=raw.append, events=events.extend))
        feed._start_epoch(False)
        reader = asyncio.create_task(
            feed._reader(BufferedSocket(), "endpoint", feed.epoch)
        )
        try:
            await asyncio.sleep(0)
            # One reader turn must not consume an entire buffered burst.
            assert len(raw) == feed.queue.qsize() == 1
            await asyncio.wait_for(exhausted.wait(), 2)
            assert len(raw) == feed.queue.qsize() == 64
            assert not feed._fault.is_set()
            await feed._drain_queued()
            assert feed.processed_frames == 64
            assert feed.queue.empty() and feed.queued_bytes == 0
            delivered = [
                event for event in events if isinstance(event.payload, BookUpdate)
            ]
            assert [event.ingest_ordinal for event in delivered] == [
                frame.ingest_ordinal for frame in raw
            ]
            assert all(
                event.raw_ref == frame.ref()
                for event, frame in zip(delivered, raw, strict=True)
            )
            assert feed.capture_complete
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)

    asyncio.run(scenario())


def test_buffered_trade_burst_reaches_consumer_without_queue_loss():
    """A runnable consumer must keep up with a buffered native trade burst."""
    import json
    from pathlib import Path

    from src.workstation.adapters.binance import BinanceGlobalAdapter
    from src.workstation.instruments import Instrument
    from src.workstation.wire import from_wire

    async def scenario():
        fixture_path = (
            Path(__file__).parent / "fixtures/synthetic_binance_trade_burst.json"
        )
        fixture = json.loads(fixture_path.read_text())
        payloads = [payload.encode() for payload in fixture["payloads"]]
        instrument = from_wire(fixture["instrument"], Instrument)
        key = SubscriptionKey.for_instrument(instrument, channel="trades")
        raw, events = [], []
        complete = asyncio.Event()
        hold_open = asyncio.Event()
        peer_turns = 0

        class BufferedSocket:
            def __init__(self):
                self.messages = iter(payloads)

            def __aiter__(self):
                return self

            async def __anext__(self):
                payload = next(self.messages, None)
                if payload is None:
                    await hold_open.wait()
                    raise StopAsyncIteration
                return payload

        def received(batch):
            events.extend(batch)
            if sum(isinstance(event.payload, Trade) for event in events) == len(
                payloads
            ):
                complete.set()

        feed = FeedSupervisor(
            BinanceGlobalAdapter(),
            instrument,
            key,
            callbacks=FeedCallbacks(raw=raw.append, events=received),
            config=SupervisorConfig(queue_count=16),
        )
        feed._start_epoch(False)

        async def peer():
            nonlocal peer_turns
            while not complete.is_set():
                peer_turns += 1
                await asyncio.sleep(0)

        reader = asyncio.create_task(
            feed._reader(
                BufferedSocket(), feed.adapter.ws_endpoint(instrument, key), feed.epoch
            )
        )
        consumer = asyncio.create_task(
            feed._consume(time.monotonic(), require_ack=False)
        )
        observer = asyncio.create_task(peer())
        finished = asyncio.create_task(complete.wait())
        try:
            done, _ = await asyncio.wait(
                (consumer, finished), timeout=5, return_when=asyncio.FIRST_COMPLETED
            )
            if consumer in done:
                await consumer
            assert finished in done
            trades = [event for event in events if isinstance(event.payload, Trade)]
            expected = [
                feed.adapter.decode(frame, instrument, key).events[0].payload
                for frame in raw
            ]
            assert [frame.payload for frame in raw] == payloads
            assert [event.payload for event in trades] == expected
            assert [event.raw_ref for event in trades] == [frame.ref() for frame in raw]
            assert feed.processed_frames == len(payloads)
            assert feed.capture_complete and not feed._fault.is_set()
            assert feed.queue.empty() and feed.queued_bytes == 0
            assert peer_turns > 1
        finally:
            for task in (reader, consumer, observer, finished):
                task.cancel()
            await asyncio.gather(
                reader, consumer, observer, finished, return_exceptions=True
            )

    asyncio.run(scenario())


@pytest.mark.parametrize("venue,depth", [("kraken", 25), ("bybit", 50)])
def test_buffered_native_book_burst_retains_every_boundary_and_full_depth(
    monkeypatch, venue, depth
):
    """Tiny native books must not wait on executor handoffs behind a burst."""
    from collections import OrderedDict
    import json
    import zlib

    from src.workstation.adapters.bybit import BybitAdapter
    from src.workstation.adapters.kraken import KrakenAdapter
    from src.workstation.ingestion import decode_frame, normalize_events

    async def scenario():
        adapter = KrakenAdapter() if venue == "kraken" else BybitAdapter()
        instrument = synthetic_instrument(
            venue=venue,
            api_family="spot-v2" if venue == "kraken" else "v5-spot",
            native_symbol="BTC/USD" if venue == "kraken" else "BTCUSDT",
        )
        key = SubscriptionKey.for_instrument(instrument, depth=depth)
        bids = [[str(10000 - level), "1.000"] for level in range(depth)]
        asks = [[str(11000 + level), "1.000"] for level in range(depth)]
        payloads = []
        for index in range(1024):
            # Alternate exact top-level quantities while retaining every tail.
            bids[0][1] = "1.000" if index % 2 == 0 else "2.000"
            incoming_bids = bids if index == 0 else bids[:1]
            incoming_asks = asks if index == 0 else []
            if venue == "kraken":
                crc_text = "".join(
                    value.replace(".", "").lstrip("0")
                    for side in (asks, bids)
                    for level in side[:10]
                    for value in level
                )
                body = {
                    "channel": "book",
                    "type": "snapshot" if index == 0 else "update",
                    "data": [
                        {
                            "symbol": instrument.native_symbol,
                            "bids": [
                                {"price": price, "qty": qty}
                                for price, qty in incoming_bids
                            ],
                            "asks": [
                                {"price": price, "qty": qty}
                                for price, qty in incoming_asks
                            ],
                            "checksum": zlib.crc32(crc_text.encode()) & 0xFFFFFFFF,
                        }
                    ],
                }
            else:
                body = {
                    "topic": f"orderbook.{depth}.{instrument.native_symbol}",
                    "type": "snapshot" if index == 0 else "delta",
                    "ts": 1700000000000 + index,
                    "data": {
                        "s": instrument.native_symbol,
                        "u": 100 + index * 2,
                        "seq": 500 + index * 3,
                        "b": incoming_bids,
                        "a": incoming_asks,
                    },
                }
            payloads.append(json.dumps(body, separators=(",", ":")).encode())

        raw, events, books, processed = [], [], [], []
        complete, hold_open = asyncio.Event(), asyncio.Event()
        peer_counts = []

        class BufferedSocket:
            def __init__(self):
                self.messages = iter(payloads)

            def __aiter__(self):
                return self

            async def __anext__(self):
                payload = next(self.messages, None)
                if payload is None:
                    await hold_open.wait()
                    raise StopAsyncIteration
                return payload

        def received(batch, book):
            if isinstance(batch[0].payload, BookUpdate):
                processed.append((batch, book))
                if len(processed) == len(payloads):
                    complete.set()

        feed = FeedSupervisor(
            adapter,
            instrument,
            key,
            callbacks=FeedCallbacks(
                raw=raw.append,
                events=events.extend,
                book=books.append,
                processed=received,
            ),
            config=SupervisorConfig(queue_count=16),
        )
        feed._start_epoch(False)

        def unexpected_dispatch(*args):
            raise AssertionError("bounded native book dispatched to a worker")

        monkeypatch.setattr(
            asyncio.get_running_loop(), "run_in_executor", unexpected_dispatch
        )

        async def peer():
            while not complete.is_set():
                peer_counts.append(feed.processed_frames)
                await asyncio.sleep(0)

        reader = asyncio.create_task(
            feed._reader(
                BufferedSocket(), adapter.ws_endpoint(instrument, key), feed.epoch
            )
        )
        consumer = asyncio.create_task(
            feed._consume(time.monotonic(), require_ack=False)
        )
        observer = asyncio.create_task(peer())
        finished = asyncio.create_task(complete.wait())
        try:
            done, _ = await asyncio.wait(
                (consumer, finished), timeout=10, return_when=asyncio.FIRST_COMPLETED
            )
            if consumer in done:
                await consumer
            assert finished in done
            assert [frame.payload for frame in raw] == payloads
            assert feed.processed_frames == len(payloads)
            assert feed.queue.empty() and feed.queued_bytes == 0
            assert feed.queue_highwater_count <= 2
            assert feed.capture_complete and not feed._fault.is_set()
            assert len(peer_counts) > 1
            assert all(
                right - left <= 1 for left, right in zip(peer_counts, peer_counts[1:])
            )
            delivered = [
                event for event in events if isinstance(event.payload, BookUpdate)
            ]
            assert len(delivered) == len(books) == len(processed) == len(raw)
            replay = adapter.new_reducer(instrument, key)
            replay.reset(feed.epoch, feed.segment_id)
            dedup = OrderedDict()
            for frame, event, book, transaction in zip(
                raw, delivered, books, processed, strict=True
            ):
                decoded = decode_frame(
                    adapter, instrument, key, frame, feed.segment_id, feed.source_mode
                )
                reduction = replay.apply(decoded)
                assert reduction.recovery is None
                (expected,) = normalize_events(
                    decoded, reduction.events, dedup, feed.config.dedup_capacity
                )
                assert event == replace(
                    expected,
                    process_start_mono_ns=event.process_start_mono_ns,
                    process_end_mono_ns=event.process_end_mono_ns,
                    publish_mono_ns=event.publish_mono_ns,
                )
                assert event.raw_ref == frame.ref()
                assert book == reduction.book
                assert transaction == ((event,), book)
                assert len(book.bids) == len(book.asks) == depth
                assert book.quality.integrity == "valid"
        finally:
            for task in (reader, consumer, observer, finished):
                task.cancel()
            await asyncio.gather(
                reader, consumer, observer, finished, return_exceptions=True
            )

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "depth,truncate,payload_size,expected_inline",
    [
        (50, True, 4096, True),
        (50, True, 4097, False),
        (51, True, 2, False),
        (50, False, 2, False),
        (None, False, 2, False),
    ],
)
def test_book_dispatch_bounds_preserve_worker_context(
    depth, truncate, payload_size, expected_inline
):
    from contextvars import ContextVar
    import threading

    marker = ContextVar("ingestion_dispatch_marker")

    async def scenario():
        owner = threading.get_ident()
        observed = []

        class BoundedAdapter(FixtureAdapter):
            def new_reducer(self, instrument, key):
                reducer = super().new_reducer(instrument, key)
                reducer.truncate_depth = truncate
                return reducer

            def decode(self, frame, instrument, key):
                observed.append((threading.get_ident(), marker.get()))
                return super().decode(frame, instrument, key)

        instrument = synthetic_instrument()
        key = SubscriptionKey.for_instrument(instrument, depth=depth)
        feed = FeedSupervisor(BoundedAdapter(), instrument, key)
        feed._start_epoch(False)
        frame = feed.boundary.frame(
            feed.stream_id,
            feed.connection_id,
            feed.epoch,
            "ws",
            "endpoint",
            b"x" * payload_size,
        )
        token = marker.set("owner-context")
        try:
            await feed._process(frame)
        finally:
            marker.reset(token)
        assert len(observed) == 1
        assert (observed[0][0] == owner) is expected_inline
        assert observed[0][1] == "owner-context"
        assert feed.processed_frames == 1
        assert feed.book.quality.integrity == "valid"

    asyncio.run(scenario())


def test_trade_stop_drains_queued_input_before_boundary():
    import json
    from pathlib import Path

    from src.workstation.adapters.binance import BinanceGlobalAdapter
    from src.workstation.instruments import Instrument
    from src.workstation.wire import from_wire

    async def scenario():
        fixture_path = (
            Path(__file__).parent / "fixtures/synthetic_binance_trade_burst.json"
        )
        fixture = json.loads(fixture_path.read_text())
        instrument = from_wire(fixture["instrument"], Instrument)
        key = SubscriptionKey.for_instrument(instrument, channel="trades")
        payloads = [payload.encode() for payload in fixture["payloads"]]
        raw, events = [], []

        def delivered(batch):
            events.extend(batch)
            if (
                any(isinstance(event.payload, Trade) for event in batch)
                and not feed._stop_requested
            ):
                feed.request_stop()
                consumer.cancel()

        feed = FeedSupervisor(
            BinanceGlobalAdapter(),
            instrument,
            key,
            callbacks=FeedCallbacks(raw=raw.append, events=delivered),
            config=SupervisorConfig(queue_count=len(payloads)),
        )
        feed._start_epoch(False)
        feed._running = True
        for payload in payloads:
            feed._receive(
                payload, "ws", feed.adapter.ws_endpoint(instrument, key), feed.epoch
            )
        consumer = asyncio.create_task(
            feed._consume(time.monotonic(), require_ack=False)
        )
        try:
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(consumer, 5)
            assert 0 < feed.processed_frames < len(payloads)
        finally:
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
            await feed._shutdown()
        trades = [event for event in events if isinstance(event.payload, Trade)]
        expected = [
            feed.adapter.decode(frame, instrument, key).events[0].payload
            for frame in raw
        ]
        assert [event.payload for event in trades] == expected
        assert [event.raw_ref for event in trades] == [frame.ref() for frame in raw]
        assert feed.processed_frames == len(payloads)
        assert feed.queue.empty() and feed.queued_bytes == 0
        assert feed.capture_complete
        assert isinstance(events[-1].payload, Gap)
        assert events[-1].payload.reason_code == "owner_stopped"
        assert not events[-1].payload.capture_lost

    asyncio.run(scenario())


@pytest.mark.parametrize("stop_during_decode", [False, True])
def test_large_trade_array_keeps_owner_responsive_and_exact(
    stop_during_decode,
):
    import json
    from pathlib import Path
    import threading

    from src.workstation.adapters.hyperliquid import HyperliquidAdapter
    from src.workstation.instruments import Instrument
    from src.workstation.wire import from_wire

    async def scenario():
        fixture_path = (
            Path(__file__).parent / "fixtures/synthetic_hyperliquid_trade_array.json"
        )
        fixture = json.loads(fixture_path.read_text())
        instrument = from_wire(fixture["instrument"], Instrument)
        key = SubscriptionKey.for_instrument(instrument, channel="trades")
        adapter = HyperliquidAdapter()
        entered = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()
        events = []
        decode = adapter.decode

        def held_decode(frame, instrument, key):
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(2):
                raise RuntimeError("owner could not service decoder release")
            return decode(frame, instrument, key)

        adapter.decode = held_decode
        feed = FeedSupervisor(
            adapter, instrument, key, callbacks=FeedCallbacks(events=events.extend)
        )
        feed._start_epoch(False)
        feed._running = True
        feed._receive(
            fixture["payload"].encode(),
            "ws",
            adapter.ws_endpoint(instrument, key),
            feed.epoch,
        )
        frame = feed.queue.get_nowait()
        feed.queued_bytes -= len(frame.payload)
        expected = [event.payload for event in decode(frame, instrument, key).events]
        task = asyncio.create_task(feed._process(frame))
        try:
            await asyncio.wait_for(entered.wait(), 1)
            assert not task.done()
            if stop_during_decode:
                feed.request_stop()
                task.cancel()
                await asyncio.sleep(0)
                assert not task.done()
            release.set()
            if stop_during_decode:
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                await task
            trades = [event for event in events if isinstance(event.payload, Trade)]
            assert [event.payload for event in trades] == expected
            assert all(event.raw_ref == frame.ref() for event in trades)
            assert feed.processed_frames == 1
            assert feed._pending_ordinal is None
            assert feed.capture_complete
        finally:
            release.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await feed._shutdown()

    asyncio.run(scenario())


@pytest.mark.parametrize("bound", ["count", "bytes"])
def test_buffered_reader_still_reports_required_queue_overflow(bound):
    async def scenario():
        raw, events = [], []

        class BufferedSocket:
            def __aiter__(self):
                return self

            async def __anext__(self):
                return b"ok"

        feed = supervisor(
            callbacks=FeedCallbacks(raw=raw.append, events=events.extend),
            config=SupervisorConfig(
                queue_count=1 if bound == "count" else 10,
                queue_bytes=3 if bound == "bytes" else 100,
            ),
        )
        feed._start_epoch(False)
        await asyncio.wait_for(
            feed._reader(BufferedSocket(), "endpoint", feed.epoch), 2
        )
        assert len(raw) == 2 and feed.queue.qsize() == 1
        assert feed._fault_reason == "required_queue_overflow"
        feed._gap(feed._fault_reason)
        gap = events[-1].payload
        assert isinstance(gap, Gap) and gap.capture_lost
        assert gap.first_missing_ordinal == raw[0].ingest_ordinal
        assert gap.last_missing_ordinal == raw[1].ingest_ordinal
        assert not feed.capture_complete

    asyncio.run(scenario())


def test_capture_overflow_marks_capture_incomplete():
    async def scenario():
        def full(frame):
            raise SinkOverflow("recorder queue full")

        feed = supervisor(callbacks=FeedCallbacks(raw=full))
        feed._start_epoch(False)
        feed._receive(b"ok", "ws", "endpoint", feed.epoch)
        assert not feed.capture_complete
        assert feed._fault_reason == "capture_overflow"
        assert feed.queue.empty()

    asyncio.run(scenario())


def test_native_websocket_trust_load_is_single_nonblocking_and_cancel_safe(monkeypatch):
    import ssl
    from threading import Event, get_ident

    from src.workstation import transport

    release = Event()
    create_context = ssl.create_default_context
    loads = []
    opened = []
    transport._cached_websocket_ssl_context.cache_clear()
    monkeypatch.setattr(transport, "get_proxy", lambda uri: None)

    async def scenario():
        loop = asyncio.get_running_loop()
        loop_thread = get_ident()
        entered = asyncio.Event()
        observed = [[] for _ in range(34)]
        feeds = [
            supervisor(callbacks=FeedCallbacks(events=events.extend))
            for events in observed
        ]

        def blocked_context():
            loads.append(get_ident())
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(5), "trust initialization blocked the event loop"
            return create_context()

        async def socket_boundary(factory, **kwargs):
            # Execute native connect through its actual TLS/SNI setup, not an
            # injected supervisor connector. Only external socket I/O is stopped.
            opened.append(kwargs)
            assert kwargs["host"] == "fixture.example"
            assert kwargs["server_hostname"] == "fixture.example"
            assert kwargs["ssl"].check_hostname
            assert kwargs["ssl"].verify_mode == ssl.CERT_REQUIRED
            raise OSError("socket boundary")

        monkeypatch.setattr(ssl, "create_default_context", blocked_context)
        monkeypatch.setattr(loop, "create_connection", socket_boundary)
        tasks = [asyncio.create_task(feed._ws_session()) for feed in feeds]
        try:
            await asyncio.wait_for(entered.wait(), 2)
            for _ in range(5):
                await asyncio.sleep(0)
            assert loads == [loads[0]] and loads[0] != loop_thread
            assert not opened
            assert all(not task.done() for task in tasks)
            cancelled_epoch = feeds[0].epoch
            cancelled_events = tuple(observed[0])
            tasks[0].cancel()
            await asyncio.sleep(0)
            tasks[0].cancel()
            await asyncio.sleep(0)
            assert not tasks[0].done()
            release.set()
            outcomes = await asyncio.gather(*tasks, return_exceptions=True)
            assert isinstance(outcomes[0], asyncio.CancelledError)
            assert all(
                isinstance(outcome, OSError) and str(outcome) == "socket boundary"
                for outcome in outcomes[1:]
            )
            assert len(opened) == 33
            assert feeds[0].epoch == cancelled_epoch
            assert tuple(observed[0]) == cancelled_events
            assert feeds[0].book is None and feeds[0].queue.empty()
            assert not any(feed._producer_tasks for feed in feeds)
            # A subsequent native connection attempt reuses the completed trust
            # load, even after one concurrent session was repeatedly cancelled.
            with pytest.raises(OSError, match="socket boundary"):
                await feeds[1]._ws_session()
            assert len(opened) == 34
            assert len(loads) == 1
            assert all(options["ssl"] is opened[0]["ssl"] for options in opened)
            assert not transport._WS_SSL_PENDING
        finally:
            release.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for feed in feeds:
                await feed._shutdown()

    try:
        asyncio.run(scenario())
    finally:
        release.set()
        transport._cached_websocket_ssl_context.cache_clear()


def test_injected_websocket_connector_keeps_its_own_tls_policy(monkeypatch):
    from src.workstation import transport

    async def unexpected_trust():
        raise AssertionError("injected connectors own their trust configuration")

    monkeypatch.setattr(transport, "_websocket_ssl_context", unexpected_trust)
    socket = FixtureSocket([b"reject"])

    # Deliberately no **kwargs: don't add ssl/proxy options to injected clients.
    def connector(
        endpoint,
        *,
        max_size,
        max_queue,
        open_timeout,
        ping_interval,
        ping_timeout,
        close_timeout,
    ):
        assert endpoint == "wss://fixture.example/ws"
        return socket

    async def scenario():
        feed = supervisor(ws_connect=connector, config=fast_config())
        with pytest.raises(FeedFault, match="subscription_rejected"):
            await feed._ws_session()
        assert socket.opened and socket.closed

    asyncio.run(scenario())


@pytest.fixture(scope="module")
def native_websocket_certificate(tmp_path_factory):
    """Local-only TLS peer; no external certificates, sockets or services."""
    import subprocess

    directory = tmp_path_factory.mktemp("native-websocket-tls")
    certificate = directory / "certificate.pem"
    key = directory / "key.pem"
    config = directory / "openssl.cnf"
    config.write_text(
        "[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n"
        "[dn]\nCN=fixture.example\n[ext]\nsubjectAltName=DNS:fixture.example\n"
        "basicConstraints=critical,CA:TRUE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign\n"
        "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n"
    )
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "2",
            "-config",
            str(config),
            "-out",
            str(certificate),
            "-keyout",
            str(key),
        ],
        check=True,
        capture_output=True,
        timeout=15,
    )
    return certificate, key


@pytest.mark.parametrize("security", ["trusted", "untrusted", "wrong_hostname"])
def test_native_websocket_session_enforces_environment_trust_and_hostname(
    monkeypatch, tmp_path, native_websocket_certificate, security
):
    import ssl

    from websockets.asyncio.server import serve

    from src.workstation import transport

    certificate, key = native_websocket_certificate
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(certificate, key)
    server_names = []
    server_context.set_servername_callback(
        lambda socket, hostname, context: server_names.append(hostname)
    )
    # Avoid ambient CA directories so the negative case has no trust anchor.
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path))
    monkeypatch.setenv(
        "SSL_CERT_FILE",
        str(tmp_path / "missing.pem") if security == "untrusted" else str(certificate),
    )
    monkeypatch.setattr(transport, "get_proxy", lambda uri: None)
    transport._cached_websocket_ssl_context.cache_clear()
    hostname = "wrong.example" if security == "wrong_hostname" else "fixture.example"

    class LocalAdapter(FixtureAdapter):
        def ws_endpoint(self, instrument, key):
            return f"wss://{hostname}/ws"

    async def scenario():
        received = asyncio.Event()

        async def server(ws):
            await ws.recv()
            await ws.send(b"ok")
            await ws.wait_closed()

        async with serve(server, "127.0.0.1", 0, ssl=server_context) as listener:
            port = listener.sockets[0].getsockname()[1]
            loop = asyncio.get_running_loop()
            create_connection = loop.create_connection

            async def local_connection(factory, **kwargs):
                # Change only routing. The native endpoint still determines SNI
                # and certificate hostname validation at the real TLS handshake.
                assert kwargs["server_hostname"] == hostname
                kwargs["host"], kwargs["port"] = "127.0.0.1", port
                return await create_connection(factory, **kwargs)

            monkeypatch.setattr(loop, "create_connection", local_connection)
            feed = supervisor(
                adapter=LocalAdapter(),
                callbacks=FeedCallbacks(
                    processed=lambda events, book: (
                        received.set() if book is not None else None
                    )
                ),
            )
            task = asyncio.create_task(feed._ws_session())
            try:
                if security == "trusted":
                    await asyncio.wait_for(received.wait(), 5)
                    assert feed.book is not None
                    assert not task.done()
                else:
                    with pytest.raises(ssl.SSLCertVerificationError):
                        await asyncio.wait_for(task, 5)
                    assert not received.is_set()
                    assert feed.book is None
                assert server_names == [hostname]
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await feed._shutdown()

    try:
        asyncio.run(scenario())
    finally:
        transport._cached_websocket_ssl_context.cache_clear()


def test_heartbeat_only_and_ack_only_do_not_establish_valid_book():
    async def scenario(payload):
        socket = FixtureSocket([b"ack"], repeat=payload)
        feed = supervisor(
            adapter=FixtureAdapter(snapshot=False),
            config=fast_config(),
            ws_connect=lambda *a, **kw: socket,
        )
        with pytest.raises(FeedFault, match="valid_snapshot_timeout"):
            await feed._ws_session()
        assert feed.book is None
        assert socket.closed

    asyncio.run(scenario(b"heartbeat"))
    asyncio.run(scenario(b"ack"))


def test_silence_and_stalled_data_are_distinct():
    async def scenario(repeat, reason):
        socket = FixtureSocket([b"ok"], repeat=repeat)
        feed = supervisor(config=fast_config(), ws_connect=lambda *a, **kw: socket)
        with pytest.raises(FeedFault, match=reason):
            await feed._ws_session()
        assert feed.book is not None

    asyncio.run(scenario(None, "transport_silence"))
    asyncio.run(scenario(b"heartbeat", "valid_data_stalled"))


@pytest.mark.parametrize(
    "payload,reason",
    [(b"bad", "decode:bad_json"), (b"reject", "subscription_rejected")],
)
def test_decode_and_subscription_failures_trigger_recovery(payload, reason):
    async def scenario():
        socket = FixtureSocket([payload])
        feed = supervisor(config=fast_config(), ws_connect=lambda *a, **kw: socket)
        with pytest.raises(FeedFault, match=reason):
            await feed._ws_session()
        assert socket.closed

    asyncio.run(scenario())


def test_trade_dedup_survives_epoch_change_raw_keeps_duplicates():
    async def scenario():
        raw, events = [], []
        feed = supervisor(
            channel="trades",
            callbacks=FeedCallbacks(raw=raw.append, events=events.extend),
            config=SupervisorConfig(dedup_capacity=2),
        )
        for payload in (b"trade1", b"trade1", b"trade2", b"trade3", b"trade1"):
            feed._start_epoch(False)
            feed._receive(payload, "ws", "endpoint", feed.epoch)
            frame = feed.queue.get_nowait()
            feed.queued_bytes -= len(payload)
            await feed._process(frame)
        assert len(raw) == 5
        assert sum(isinstance(e.payload, Trade) for e in events) == 4
        assert feed.duplicate_trades == 1
        assert any(
            isinstance(e.payload, Control)
            and e.payload.reason_code == "duplicate_trade"
            for e in events
        )
        assert len(feed._dedup) == 2

    asyncio.run(scenario())


def test_obsolete_epoch_cannot_write_new_book():
    async def scenario():
        feed = supervisor()
        feed._start_epoch(False)
        old = feed.boundary.frame(
            feed.stream_id, feed.connection_id, feed.epoch, "ws", "endpoint", b"ok"
        )
        feed._start_epoch(False)
        await feed._process(old)
        assert feed.book is None and feed.reason == "obsolete_epoch"
        feed._receive(b"ok", "ws", "endpoint", old.connection_epoch)
        assert feed.queue.empty()

    asyncio.run(scenario())


def test_rest_fallback_recovers_ws_and_resegments():
    async def scenario():
        books, events, sockets = [], [], []
        recovered = asyncio.Event()

        def connector(*args, **kwargs):
            socket = FixtureSocket(fail_open=not sockets, repeat=b"ok")
            sockets.append(socket)
            return socket

        async def fetch(request):
            return b"ok"

        def book_callback(book):
            books.append(book)
            if (
                book.quality.integrity == "valid"
                and book.quality.source_mode == "ws_snapshot"
            ):
                recovered.set()

        feed = supervisor(
            callbacks=FeedCallbacks(book=book_callback, events=events.extend),
            config=fast_config(ws_failures_before_rest=1),
            ws_connect=connector,
            http_fetch=fetch,
        )
        task = asyncio.create_task(feed.run())
        try:
            await asyncio.wait_for(recovered.wait(), 2)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        rest = next(
            book for book in books if book.quality.source_mode == "rest_snapshot"
        )
        ws = next(
            book
            for book in books
            if book.quality.source_mode == "ws_snapshot"
            and book.quality.integrity == "valid"
        )
        assert rest.quality.lifecycle == "degraded"
        assert not rest.quality.capabilities.exact_event_flow
        assert (
            ws.segment_id != rest.segment_id
            and ws.connection_epoch > rest.connection_epoch
        )
        assert any(
            isinstance(e.payload, Gap) and e.payload.reason_code == "ws_recovery_probe"
            for e in events
        )
        assert all(socket.closed for socket in sockets[1:])
        assert feed.lifecycle == "disconnected"

    asyncio.run(scenario())


def test_rest_only_trade_unavailability_is_explicit():
    async def scenario():
        feed = supervisor(
            adapter=FixtureAdapter(ws=False, snapshot=False), channel="trades"
        )
        with pytest.raises(FeedFault, match="rest_channel_unsupported"):
            await feed._rest_session()

    asyncio.run(scenario())


def make_catalog():
    catalog = AdapterCatalog()
    instrument = synthetic_instrument()
    catalog.instruments.apply_metadata(
        MetadataSnapshot("fixture", 1, "synthetic", (instrument,))
    )
    catalog.adapters[instrument.venue] = FixtureAdapter()
    return catalog, instrument


class WaitingSupervisor(FeedSupervisor):
    created = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.stopped = asyncio.Event()
        self.started = asyncio.Event()
        self.created.append(self)

    async def run(self):
        self.started.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0.001)
            self.stopped.set()


def test_registry_shares_owner_and_headless_lease_survives_tab(tmp_path):
    async def scenario():
        catalog, instrument = make_catalog()
        registry = SubscriptionRegistry(
            catalog,
            supervisor_factory=WaitingSupervisor,
            lock_path=tmp_path / "collector",
        )
        key = SubscriptionKey.for_instrument(instrument)
        try:
            first, second, recorder = await asyncio.gather(
                registry.acquire("tab-a", key),
                registry.acquire("tab-b", key),
                registry.acquire("recorder", key),
            )
            assert first.stream_id == second.stream_id == recorder.stream_id
            assert registry.snapshot()[0].reference_count == 3
            owner = registry._entries[key].supervisor
            await owner.started.wait()
            await registry.release_client("tab-a")
            await registry.release_client("tab-b")
            assert registry.snapshot()[0].reference_count == 1
            assert not owner.stopped.is_set()
            await registry.release(recorder.lease_id)
            assert owner.stopped.is_set()
            assert not registry.snapshot()
        finally:
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "venue,aggregation,depth",
    [
        ("binance-global", (), 5000),
        ("binance-us", (), 20),
        ("kraken", (), 25),
        ("bybit", (), 50),
        ("kucoin", (), 20),
        ("hyperliquid", (), 20),
        ("hyperliquid", (("fast", "true"),), 5),
    ],
)
def test_registry_default_depth_and_explicit_depth_share_owner(
    tmp_path, venue, aggregation, depth
):
    async def scenario():
        catalog = AdapterCatalog(include_binance_us=True)
        instrument = synthetic_instrument(venue=venue)
        catalog.instruments.apply_metadata(
            MetadataSnapshot("fixture", 1, "synthetic", (instrument,))
        )
        catalog.adapters[venue] = FixtureAdapter()
        implicit = SubscriptionKey.for_instrument(instrument, aggregation=aggregation)
        explicit = replace(implicit, depth=depth)
        async with SubscriptionRegistry(
            catalog,
            supervisor_factory=WaitingSupervisor,
            lock_path=tmp_path / "collector",
        ) as registry:
            first = await registry.acquire("tab", implicit)
            assert first.key == explicit
            assert await registry.acquire("tab", explicit) == first
            (recorder,) = await registry.replace(
                "recorder", frozenset({implicit, explicit}), 1
            )
            assert recorder.stream_id == first.stream_id
            assert registry.snapshot()[0].reference_count == 2
            assert await registry.replace("recorder", frozenset({implicit}), 1) == (
                recorder,
            )
            await registry.release(first.lease_id)
            assert registry.snapshot()[0].reference_count == 1
            # Explicit reconstruction options are not silently rewritten.
            different = replace(explicit, depth=depth + 1)
            other = await registry.acquire("other", different)
            assert other.key == different and other.stream_id != recorder.stream_id
            aggregated = replace(explicit, aggregation=(("nSigFigs", "5"),))
            third = await registry.acquire("aggregated", aggregated)
            assert third.key == aggregated and third.stream_id != recorder.stream_id

    asyncio.run(scenario())


def test_registry_replacement_generations_and_rollback(tmp_path):
    async def scenario():
        catalog, instrument = make_catalog()
        registry = SubscriptionRegistry(
            catalog,
            supervisor_factory=WaitingSupervisor,
            lock_path=tmp_path / "collector",
        )
        key = SubscriptionKey.for_instrument(instrument)
        trades = SubscriptionKey.for_instrument(instrument, channel="trades")
        try:
            (lease,) = await registry.replace("tab", frozenset({key}), 1)
            await registry.acquire("other-tab", key)
            (replaced,) = await registry.replace("tab", frozenset({trades}), 2)
            assert replaced.key == trades
            assert len(registry.snapshot()) == 2
            with pytest.raises(ValueError, match="obsolete"):
                await registry.replace("tab", frozenset({key}), 1)
            bad = replace(key, instrument_id="missing")
            with pytest.raises(LookupError):
                await registry.replace("tab", frozenset({bad, key}), 3)
            assert {
                item.key
                for item in registry._leases.values()
                if item.client_id == "tab"
            } == {trades}
            assert registry._generations["tab"] == 2
            assert lease.lease_id not in registry._leases
        finally:
            await registry.close()
        assert not registry.snapshot()

    asyncio.run(scenario())


def test_acquire_waits_for_last_owner_to_join(tmp_path):
    async def scenario():
        catalog, instrument = make_catalog()
        registry = SubscriptionRegistry(
            catalog,
            supervisor_factory=WaitingSupervisor,
            lock_path=tmp_path / "collector",
        )
        key = SubscriptionKey.for_instrument(instrument)
        try:
            lease = await registry.acquire("first", key)
            owner = registry._entries[key].supervisor
            await owner.started.wait()
            releasing = asyncio.create_task(registry.release(lease.lease_id))
            await asyncio.sleep(0)
            replacement = await registry.acquire("second", key)
            await releasing
            assert owner.stopped.is_set()
            assert replacement.stream_id != lease.stream_id
            assert registry.snapshot()[0].reference_count == 1
        finally:
            await registry.close()

    asyncio.run(scenario())


def test_registry_singleton_lock_and_close_race(tmp_path):
    async def scenario():
        catalog, instrument = make_catalog()
        key = SubscriptionKey.for_instrument(instrument)
        first = SubscriptionRegistry(
            catalog,
            supervisor_factory=WaitingSupervisor,
            lock_path=tmp_path / "collector",
        )
        second = SubscriptionRegistry(
            catalog,
            supervisor_factory=WaitingSupervisor,
            lock_path=tmp_path / "collector",
        )
        try:
            await first.acquire("first", key)
            with pytest.raises(RuntimeError, match="singleton"):
                await second.acquire("second", key)
            await asyncio.gather(first.close(), first.close())
            await second.acquire("second", key)
            await asyncio.gather(second.release_client("second"), second.close())
            assert not first.snapshot() and not second.snapshot()
            with pytest.raises(RuntimeError, match="closed"):
                await first.acquire("late", key)
        finally:
            await first.close()
            await second.close()

    asyncio.run(scenario())


def test_multiworker_configuration_is_rejected():
    with pytest.raises(RuntimeError, match="one backend worker"):
        SubscriptionRegistry(worker_count=2)


def fixture_book():
    instrument = synthetic_instrument()
    key = SubscriptionKey.for_instrument(instrument)
    reducer = BookReducer(instrument, key, segment_id="synthetic-segment")
    event = synthetic_envelope(
        instrument,
        BookUpdate(
            "snapshot",
            (
                LevelChange("bid", Decimal("99"), Decimal("1")),
                LevelChange("ask", Decimal("101"), Decimal("1")),
            ),
        ),
        key=key,
    )
    return reducer.apply((event,)).book


def test_slow_presentation_coalesces_without_changing_book():
    async def scenario():
        queue = PresentationQueue(1)
        book = fixture_book()
        for revision in range(100):
            queue.put(replace(book, revision=revision))
        assert len(queue) == 1
        presentation = await queue.get()
        assert presentation.book.revision == 99
        assert presentation.coalesced == 99 and presentation.resync_required
        queue.close()
        with pytest.raises(EOFError):
            await queue.get()

    asyncio.run(scenario())


def test_empty_presentation_queue_closes_on_disconnect(tmp_path):
    async def scenario():
        registry = SubscriptionRegistry(lock_path=tmp_path / "collector")
        queue = registry.presentation_queue("tab")
        await registry.release_client("tab")
        assert queue.closed
        await registry.close()

    asyncio.run(scenario())


def test_catalog_preference_requires_every_dependency_and_distinct_us():
    catalog = AdapterCatalog(include_binance_us=True)
    full = tuple(
        (name, "available") for name in ("metadata", "snapshot", "trades", "ws")
    )
    catalog.statuses["binance-global"] = VenueStatus(
        "binance-global", dependencies=full[:-1]
    )
    assert catalog.preferred_binance is None
    catalog.statuses["binance-us"] = VenueStatus("binance-us", dependencies=full)
    assert catalog.preferred_binance == "binance-us"
    catalog.statuses["binance-global"] = VenueStatus(
        "binance-global", dependencies=full
    )
    assert catalog.preferred_binance == "binance-global"
    with pytest.raises(ValueError, match="opt-in"):
        AdapterCatalog().adapter("binance-us")


def test_retry_after_parsing():
    assert retry_after_seconds("2") == 2
    assert retry_after_seconds("Thu, 01 Jan 1970 00:00:03 GMT", now=1) == 2
    assert retry_after_seconds("invalid") == 0
    assert retry_after_seconds("NaN") == 0
    assert retry_after_seconds("-1") == 0


@pytest.fixture
def public_transport_clock(monkeypatch):
    from types import SimpleNamespace

    import src.workstation.transport as transport

    clock = SimpleNamespace(now=1000.0, waits=[], before_sleep=None)

    async def sleep(delay):
        clock.waits.append(delay)
        if clock.before_sleep is not None:
            await clock.before_sleep(delay)
        clock.now += delay
        await asyncio.sleep(0)

    # Replace only this transport's external clock/wait boundaries, not the
    # event loop's clock or scheduling primitives used by the test itself.
    monkeypatch.setattr(transport, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(
        transport,
        "asyncio",
        SimpleNamespace(sleep=sleep, get_running_loop=asyncio.get_running_loop),
    )
    return clock


@pytest.mark.parametrize("attempts", [1, 3])
def test_public_transport_read_timeout_exhausts_configured_attempts(
    public_transport_clock, attempts
):
    async def scenario():
        failures = []

        def handler(request):
            error = httpx.ReadTimeout("read stalled", request=request)
            failures.append(error)
            raise error

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(PublicTransportError) as caught:
                await fetch_public(
                    TransportRequest("GET", "https://timeout.example/public"),
                    client=client,
                    attempts=attempts,
                )
            assert not client.is_closed
        assert len(failures) == attempts
        assert caught.value.reason == "network_error"
        assert caught.value.status is None
        assert caught.value.retry_after == 0
        assert caught.value.__cause__ is failures[-1]

    asyncio.run(scenario())


def test_public_transport_proxy_error_recovers_exact_bytes(public_transport_clock):
    async def scenario():
        calls = []
        raw = b' { "price":1.2300,"id":999999999999999999 }\n'

        def handler(request):
            calls.append(request)
            if len(calls) == 1:
                raise httpx.ProxyError("proxy unavailable", request=request)
            return httpx.Response(200, content=raw)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await fetch_public(
                TransportRequest("GET", "https://proxy.example/public"),
                client=client,
                attempts=2,
            )
            assert not client.is_closed
        assert result == raw
        assert len(calls) == 2

    asyncio.run(scenario())


def test_public_transport_repeated_429_preserves_final_cooldown(
    public_transport_clock,
):
    async def scenario():
        calls = []
        cooldowns = (2, 5, 7)

        def handler(request):
            calls.append(public_transport_clock.now)
            return httpx.Response(
                429, headers={"Retry-After": str(cooldowns[len(calls) - 1])}
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(PublicTransportError) as caught:
                await fetch_public(
                    TransportRequest("GET", "https://exhausted-rate.example/public"),
                    client=client,
                    attempts=3,
                )
        assert calls == [1000, 1002, 1007]
        assert caught.value.reason == "rate_limited"
        assert caught.value.status == 429
        assert caught.value.retry_after == 7
        assert [delay for delay in public_transport_clock.waits if delay > 0] == [2, 5]

    asyncio.run(scenario())


@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize("retry_after", [2, 120])
def test_public_transport_positive_retry_after_waits_without_clamping(
    public_transport_clock, status, retry_after
):
    async def scenario():
        waiting, release = asyncio.Event(), asyncio.Event()
        calls = []

        async def hold_wait(delay):
            if delay > 0:
                waiting.set()
                await release.wait()

        public_transport_clock.before_sleep = hold_wait

        def handler(request):
            calls.append(public_transport_clock.now)
            if len(calls) == 1:
                return httpx.Response(status, headers={"Retry-After": str(retry_after)})
            return httpx.Response(200, content=b"recovered")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            task = asyncio.create_task(
                fetch_public(
                    TransportRequest("GET", "https://cooldown.example/public"),
                    client=client,
                    attempts=2,
                )
            )
            try:
                await asyncio.wait_for(waiting.wait(), 1)
                assert calls == [1000]
                assert public_transport_clock.waits[-1] == retry_after
                assert not task.done()
                release.set()
                assert await asyncio.wait_for(task, 1) == b"recovered"
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        assert calls == [1000, 1000 + retry_after]

    asyncio.run(scenario())


def test_public_transport_cancellation_during_retry_wait_stops_requests(
    public_transport_clock,
):
    async def scenario():
        waiting, release = asyncio.Event(), asyncio.Event()
        calls = []

        async def hold_wait(delay):
            if delay > 0:
                waiting.set()
                await release.wait()

        public_transport_clock.before_sleep = hold_wait

        def handler(request):
            calls.append(request)
            return httpx.Response(429, headers={"Retry-After": "30"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            task = asyncio.create_task(
                fetch_public(
                    TransportRequest("GET", "https://cancel-retry.example/public"),
                    client=client,
                    attempts=3,
                )
            )
            try:
                await asyncio.wait_for(waiting.wait(), 1)
                assert len(calls) == 1
                assert public_transport_clock.waits[-1] == 30
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                release.set()
                await asyncio.sleep(0)
                assert len(calls) == 1
                assert not client.is_closed
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


@pytest.mark.parametrize("outcome", ["success", "error", "cancellation"])
def test_public_transport_owned_client_closes_on_every_exit(
    monkeypatch, public_transport_clock, outcome
):
    async def scenario():
        entered, cancelled = asyncio.Event(), asyncio.Event()
        clients, calls, closes = [], [], []
        raw = b'{"price":"1.2300"}'
        real_client = httpx.AsyncClient

        async def handler(request):
            calls.append(request)
            entered.set()
            if outcome == "error":
                raise httpx.ReadTimeout("read stalled", request=request)
            if outcome == "cancellation":
                try:
                    await asyncio.Future()
                finally:
                    cancelled.set()
            return httpx.Response(200, content=raw)

        class ClosingTransport(httpx.MockTransport):
            async def aclose(self):
                closes.append(self)
                await super().aclose()

        mock_transport = ClosingTransport(handler)

        def make_client(**kwargs):
            client = real_client(transport=mock_transport, **kwargs)
            clients.append(client)
            return client

        monkeypatch.setattr(httpx, "AsyncClient", make_client)
        task = asyncio.create_task(
            fetch_public(
                TransportRequest("GET", "https://owned-client.example/public"),
                attempts=1,
            )
        )
        try:
            if outcome == "cancellation":
                await asyncio.wait_for(entered.wait(), 1)
                assert not clients[0].is_closed
                assert closes == []
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert cancelled.is_set()
            elif outcome == "error":
                with pytest.raises(PublicTransportError) as caught:
                    await asyncio.wait_for(task, 1)
                assert caught.value.reason == "network_error"
            else:
                assert await asyncio.wait_for(task, 1) == raw
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        assert len(calls) == 1
        assert len(clients) == 1
        assert clients[0].is_closed
        assert closes == [mock_transport]

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "status,reason",
    [(403, "blocked"), (451, "blocked"), (404, "unsupported"), (410, "unsupported")],
)
def test_public_transport_classifies_without_retry(status, reason):
    async def scenario():
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(status, content=b"not a book")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(PublicTransportError, match=reason):
                await fetch_public(
                    TransportRequest("GET", "https://blocked.example/public"),
                    client=client,
                )
        assert len(calls) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("status", [429, 503])
def test_public_transport_retries_and_preserves_exact_body(status):
    async def scenario():
        calls = []
        raw = b'{"price":"1.2300","id":999999999999999999}'

        def handler(request):
            calls.append(request)
            return (
                httpx.Response(status, headers={"Retry-After": "0"})
                if len(calls) == 1
                else httpx.Response(200, content=raw)
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await fetch_public(
                TransportRequest("GET", "https://retry.example/public"), client=client
            )
        assert result == raw and len(calls) == 2

    asyncio.run(scenario())


def test_public_transport_long_retry_after_opens_circuit():
    async def scenario():
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(429, headers={"Retry-After": "3600"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            request = TransportRequest("GET", "https://rate.example/public")
            with pytest.raises(PublicTransportError, match="rate_limited"):
                await fetch_public(request, client=client)
            with pytest.raises(PublicTransportError, match="circuit_open"):
                await fetch_public(request, client=client)
        assert len(calls) == 1

    asyncio.run(scenario())


def test_binance_ws_opens_and_buffers_before_snapshot_in_receive_order():
    from src.workstation.adapters.binance import BinanceGlobalAdapter

    async def scenario():
        instrument = synthetic_instrument(
            venue="binance-global", api_family="spot-v3", native_symbol="BTCUSDT"
        )
        key = SubscriptionKey.for_instrument(instrument)
        delta = (
            b'{"stream":"btcusdt@depth@100ms","data":'
            b'{"e":"depthUpdate","s":"BTCUSDT","E":1,"U":100,"u":101,'
            b'"b":[["99","2"]],"a":[]}}'
        )
        snapshot = b'{"lastUpdateId":100,"bids":[["99","1"]],"asks":[["101","1"]]}'
        socket = FixtureSocket([delta])
        buffered, valid = asyncio.Event(), asyncio.Event()
        raw, checkpoints = [], []
        feed = None

        def events_callback(events):
            if any(
                isinstance(event.payload, BookUpdate) and event.payload.kind == "delta"
                for event in events
            ):
                checkpoints.append(feed.reducer.checkpoint())
                buffered.set()

        def books_callback(book):
            if book.quality.integrity == "valid":
                valid.set()

        def connect(endpoint, **kwargs):
            assert endpoint == "wss://data-stream.binance.vision:443/stream"
            return socket

        async def fetch(request):
            assert socket.opened and not socket.closed
            assert socket.sent == [
                '{"method":"SUBSCRIBE","params":["btcusdt@depth@100ms"],"id":1}'
            ]
            assert request == TransportRequest(
                "GET",
                "https://data-api.binance.vision/api/v3/depth?symbol=BTCUSDT&limit=5000",
            )
            await buffered.wait()
            return snapshot

        feed = FeedSupervisor(
            BinanceGlobalAdapter(),
            instrument,
            key,
            callbacks=FeedCallbacks(
                raw=raw.append, events=events_callback, book=books_callback
            ),
            ws_connect=connect,
            http_fetch=fetch,
        )
        task = asyncio.create_task(feed._ws_session())
        valid_task = asyncio.create_task(valid.wait())
        try:
            done, _ = await asyncio.wait(
                (task, valid_task), timeout=2, return_when=asyncio.FIRST_COMPLETED
            )
            if task in done:
                await task  # Surface protocol/transport failures instead of timing out.
            assert valid_task in done
            assert feed.book.bids[0].quantity == Decimal("2")
            assert [frame.transport for frame in raw] == ["ws", "rest"]
            assert raw[0].payload == delta and raw[1].payload == snapshot
            assert raw[0].endpoint_id == "wss://data-stream.binance.vision:443/stream"
            assert raw[1].endpoint_id == (
                "https://data-api.binance.vision/api/v3/depth?symbol=BTCUSDT&limit=5000"
            )
            assert raw[0].ingest_ordinal < raw[1].ingest_ordinal
            assert feed.book.asof.ingest_ordinal == raw[1].ingest_ordinal
            restored = feed.adapter.new_reducer(instrument, key)
            restored.restore(checkpoints[0])
            assert len(restored.buffered_events) == 1
            assert restored.buffered_events[0].ingest_ordinal == raw[0].ingest_ordinal
        finally:
            task.cancel()
            valid_task.cancel()
            await asyncio.gather(task, valid_task, return_exceptions=True)
        assert socket.closed

    asyncio.run(scenario())


def test_cancellation_joins_inflight_decode_before_owner_stops():
    import threading

    async def scenario():
        entered, release = threading.Event(), threading.Event()

        class SlowAdapter(FixtureAdapter):
            def decode(self, frame, instrument, key):
                entered.set()
                release.wait(2)
                return super().decode(frame, instrument, key)

        feed = supervisor(adapter=SlowAdapter())
        feed._start_epoch(False)
        frame = feed.boundary.frame(
            feed.stream_id, feed.connection_id, feed.epoch, "ws", "endpoint", b"ok"
        )
        task = asyncio.create_task(feed._process(frame))
        await asyncio.to_thread(entered.wait, 1)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        assert feed._pending_ordinal == frame.ingest_ordinal
        release.set()
        (result,) = await asyncio.gather(task, return_exceptions=True)
        assert isinstance(result, asyncio.CancelledError)
        assert feed.book is None

    asyncio.run(scenario())


def test_analytical_sink_failure_is_not_silently_coalesced():
    async def scenario():
        gaps = []

        def sink(events):
            if any(isinstance(event.payload, Trade) for event in events):
                raise SinkOverflow("analytical queue full")
            gaps.extend(event for event in events if isinstance(event.payload, Gap))

        feed = supervisor(channel="trades", callbacks=FeedCallbacks(events=sink))
        feed._start_epoch(False)
        frame = feed.boundary.frame(
            feed.stream_id, feed.connection_id, feed.epoch, "ws", "endpoint", b"trade1"
        )
        with pytest.raises(FeedFault, match="event_sink_failed"):
            await feed._process(frame)
        assert not feed.capture_complete
        assert any(
            gap.payload.continuity_lost and gap.payload.capture_lost for gap in gaps
        )
        feed._gap("analytical_queue_overflow")
        assert any(
            gap.payload.first_missing_ordinal == frame.ingest_ordinal
            and gap.payload.last_missing_ordinal == frame.ingest_ordinal
            for gap in gaps
        )

    asyncio.run(scenario())


def test_ws_recovery_deadline_interrupts_stalled_rest_request():
    async def scenario():
        cancelled = asyncio.Event()

        async def hanging_fetch(request):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        events = []
        feed = supervisor(
            config=fast_config(),
            http_fetch=hanging_fetch,
            callbacks=FeedCallbacks(events=events.extend),
        )
        await asyncio.wait_for(feed._rest_session(), 0.5)
        assert cancelled.is_set()
        assert any(
            isinstance(event.payload, Gap)
            and event.payload.reason_code == "ws_recovery_probe"
            for event in events
        )

    asyncio.run(scenario())


def test_public_transport_response_bound_and_retry_circuit(monkeypatch):
    import src.workstation.transport as transport

    async def scenario():
        monkeypatch.setattr(transport, "MAX_MARKET_DATA_BYTES", 4)
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, content=b"12345")
            )
        ) as client:
            with pytest.raises(PublicTransportError, match="response_too_large"):
                await fetch_public(
                    TransportRequest("GET", "https://large.example/public"),
                    client=client,
                )
        calls = []

        def failing(request):
            calls.append(request)
            return httpx.Response(503)

        async with httpx.AsyncClient(transport=httpx.MockTransport(failing)) as client:
            request = TransportRequest("GET", "https://circuit.example/public")
            for attempt in range(6):
                with pytest.raises(
                    PublicTransportError,
                    match="circuit_open" if attempt == 5 else "server_error",
                ):
                    await fetch_public(request, client=client, attempts=1)
            with pytest.raises(PublicTransportError, match="circuit_open"):
                await fetch_public(request, client=client, attempts=1)
        assert len(calls) == 6

    asyncio.run(scenario())


def test_cancelled_registry_close_still_joins_owner(tmp_path):
    async def scenario():
        catalog, instrument = make_catalog()
        registry = SubscriptionRegistry(
            catalog,
            supervisor_factory=WaitingSupervisor,
            lock_path=tmp_path / "collector",
        )
        key = SubscriptionKey.for_instrument(instrument)
        await registry.acquire("tab", key)
        owner = registry._entries[key].supervisor
        await owner.started.wait()
        closing = asyncio.create_task(registry.close())
        await asyncio.sleep(0)
        closing.cancel()
        await asyncio.gather(closing, return_exceptions=True)
        assert owner.stopped.is_set()
        assert not registry.snapshot()
        await registry.close()

    asyncio.run(scenario())


def test_capture_incompleteness_survives_source_reset():
    feed = supervisor()
    feed.capture_complete = False
    feed._start_epoch(True)
    assert not feed.reducer.quality.capture_complete
    feed._start_epoch(False)
    assert not feed.reducer.quality.capture_complete


@pytest.mark.parametrize(
    "continuous,rest", [(True, False), (False, False), (True, True)]
)
def test_only_healthy_continuous_book_heartbeats_refresh_valid_data_deadline(
    monkeypatch, continuous, rest
):
    from types import SimpleNamespace

    import src.workstation.ingestion as ingestion

    clock = [1]
    monkeypatch.setattr(
        ingestion,
        "time",
        SimpleNamespace(
            monotonic=lambda: clock[0],
            monotonic_ns=lambda: clock[0] * 1_000_000_000,
            time_ns=lambda: clock[0] * 1_000_000_000,
        ),
    )

    class ContinuousAdapter(FixtureAdapter):
        def capabilities(self, instrument, key):
            return Capabilities(
                snapshot=True, deltas=continuous, exact_event_flow=continuous
            )

    async def scenario():
        feed = supervisor(adapter=ContinuousAdapter())
        feed._start_epoch(rest)

        async def receive(payload):
            raw = feed.boundary.frame(
                feed.stream_id,
                feed.connection_id,
                feed.epoch,
                "rest" if rest else "ws",
                "fixture",
                payload,
            )
            await feed._process(raw)

        await receive(b"heartbeat")
        assert feed.book is None and not feed._valid
        clock[0] = 2
        await receive(b"snapshot")
        initial = feed.book
        assert initial.quality.integrity == "valid" and feed.last_valid == 2
        for now in (42, 82):
            clock[0] = now
            await receive(b"heartbeat")
            healthy = continuous and not rest
            assert feed.last_valid == (now if healthy else 2)
            assert feed.book.quality.last_healthy_observation_mono_ns == (
                (now if healthy else 2) * 1_000_000_000
            )
            assert (
                feed.book.quality.last_book_observation_mono_ns
                == initial.quality.last_book_observation_mono_ns
            )
            assert (
                feed.book.quality.last_book_change_mono_ns
                == initial.quality.last_book_change_mono_ns
            )
        last_valid = feed.last_valid
        feed._gap("synthetic_loss")
        clock[0] = 122
        await receive(b"heartbeat")
        assert feed.last_valid == last_valid
        assert feed.book.quality.integrity == "invalid"
        assert feed.lifecycle == "resynchronizing"

    asyncio.run(scenario())


@pytest.mark.parametrize("acknowledged", [True, False])
def test_binance_protocol_ping_records_only_observed_pong(acknowledged):
    from src.workstation.adapters.binance import BinanceGlobalAdapter

    async def scenario():
        instrument = synthetic_instrument(
            venue="binance-global", api_family="spot-v3", native_symbol="BTCUSDT"
        )
        raw = []
        ping_sent, received = asyncio.Event(), asyncio.Event()
        pong = asyncio.get_running_loop().create_future()

        class PingSocket:
            async def ping(self):
                ping_sent.set()
                return pong

        def captured(frame):
            raw.append(frame)
            received.set()

        feed = FeedSupervisor(
            BinanceGlobalAdapter(),
            instrument,
            SubscriptionKey.for_instrument(instrument),
            callbacks=FeedCallbacks(raw=captured),
            config=SupervisorConfig(heartbeat_interval=0.001, silence_timeout=0.05),
        )
        feed._start_epoch(False)
        task = asyncio.create_task(feed._heartbeat(PingSocket()))
        try:
            await asyncio.wait_for(ping_sent.wait(), 1)
            assert not raw and feed.queue.empty()
            if acknowledged:
                pong.set_result(0.001)
                await asyncio.wait_for(received.wait(), 1)
                assert len(raw) == 1
                assert raw[0].transport == "local" and raw[0].endpoint_id == "ws_pong"
                queued = feed.queue.get_nowait()
                assert queued is raw[0]
                events, reduction, _ = feed._decode_reduce(queued)
                assert events[0].payload == Control("heartbeat", "ws_pong")
                assert events[0].ingest_ordinal == raw[0].ingest_ordinal
                assert reduction.book is None and not feed.reducer.synchronized
            else:
                await asyncio.wait_for(task, 1)
                assert feed._fault.is_set()
                assert not raw and feed.queue.empty()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_hyperliquid_rest_clone_preserves_effective_depth_and_price_rules():
    from src.workstation.adapters.hyperliquid import HyperliquidAdapter

    async def scenario():
        adapter = HyperliquidAdapter()
        instrument = synthetic_instrument(
            venue="hyperliquid",
            api_family="info",
            native_symbol="BTC",
            market_type="perpetual",
            dex_namespace="default",
            tick_size="1",
        )
        key = SubscriptionKey.for_instrument(
            instrument, aggregation=(("nSigFigs", "5"),)
        )
        body = (
            b'{"coin":"BTC","time":1,"levels":'
            b'[[{"px":"99.9","sz":"1","n":1}],'
            b'[{"px":"101.1","sz":"1","n":1}]]}'
        )

        async def fetch(request):
            return body

        feed = FeedSupervisor(adapter, instrument, key, http_fetch=fetch)
        feed._start_epoch(True)
        request = adapter.snapshot_request(instrument, key)
        await feed._snapshot(request, feed.epoch)
        await feed._process(feed.queue.get_nowait())
        assert feed.book.key == key and key.depth is None
        assert feed.book.bids[0].price == Decimal("99.9")
        assert feed.book.quality.integrity == "valid"
        assert feed.book.quality.source_mode == "rest_snapshot"
        assert feed.book.quality.coverage.subscribed_depth == 20
        assert dict(feed.book.quality.coverage.source_aggregation) == {
            "fast": "false",
            "nSigFigs": "5",
        }
        assert feed.book.quality.coverage.expected_cadence_ns == 2_000_000_000
        assert not feed.book.quality.capabilities.exact_event_flow

    asyncio.run(scenario())


def test_coinbase_rest_snapshot_uses_same_reducer_in_supervisor_and_probe(monkeypatch):
    from src.workstation.adapters.coinbase import CoinbaseAdapter
    import src.workstation.transport as transport
    from tools.probe_feeds import rest_dependency

    async def scenario():
        adapter = CoinbaseAdapter()
        instrument = synthetic_instrument(
            venue="coinbase", api_family="advanced-trade", native_symbol="BTC-USD"
        )
        key = SubscriptionKey.for_instrument(instrument)
        body = (
            b'{"pricebook":{"product_id":"BTC-USD",'
            b'"bids":[{"price":"99","size":"1"}],'
            b'"asks":[{"price":"101","size":"1"}],'
            b'"time":"2026-10-31T10:00:00Z"}}'
        )

        async def fetch(request):
            return body

        monkeypatch.setattr(transport, "fetch_public", fetch)
        feed = FeedSupervisor(adapter, instrument, key, http_fetch=fetch)
        feed._start_epoch(True)
        await feed._snapshot(adapter.snapshot_request(instrument, key), feed.epoch)
        await feed._process(feed.queue.get_nowait())
        assert feed.book.quality.integrity == "valid"
        assert feed.book.quality.lifecycle == "degraded"
        assert feed.book.quality.source_mode == "rest_snapshot"
        assert feed.book.quality.capabilities.sequence_scope is None
        assert not feed.book.quality.capabilities.exact_event_flow
        assert not feed.book.quality.coverage.full_depth
        assert feed.book.quality.coverage.expected_cadence_ns == 2_000_000_000
        report = await rest_dependency(adapter, instrument, key, 1, ReceiveBoundary())
        assert report["status"] == "passed" and report["integrity"] == "valid"
        assert report["recovery"] is None
        assert report["coverage"]["expected_cadence_ns"] is None
        assert report["coverage"]["full_depth"] is False

    asyncio.run(scenario())


def test_supervisor_publishes_checked_checksum_and_preserves_rejected_source_event():
    import zlib

    from src.workstation.adapters.kraken import KrakenAdapter

    async def scenario():
        adapter = KrakenAdapter()
        instrument = synthetic_instrument(
            venue="kraken", api_family="spot-v2", native_symbol="BTC/USD"
        )
        key = SubscriptionKey.for_instrument(instrument, depth=25)
        # Kraken's top-ten CRC concatenates asks before bids, retaining decimal scale.
        checksum = zlib.crc32(b"101010009901000") & 0xFFFFFFFF
        template = (
            b'{"channel":"book","type":"snapshot","data":[{"symbol":"BTC/USD",'
            b'"bids":[{"price":"99.0","qty":"1.000"}],'
            b'"asks":[{"price":"101.0","qty":"1.000"}],"checksum":CHECKSUM}]}'
        )
        raw, normalized = [], []
        feed = FeedSupervisor(
            adapter,
            instrument,
            key,
            callbacks=FeedCallbacks(raw=raw.append, events=normalized.extend),
        )
        feed._start_epoch(False)
        body = template.replace(b"CHECKSUM", str(checksum).encode())
        feed._receive(body, "ws", adapter.websocket_url, feed.epoch)
        frame = feed.queue.get_nowait()
        decoded = adapter.decode(frame, instrument, key)
        assert decoded.events[0].checksum.result == "unchecked"
        await feed._process(frame)
        event = next(
            event for event in normalized if isinstance(event.payload, BookUpdate)
        )
        assert event.checksum.result == "match"
        assert event.checksum.calculated == event.checksum.supplied == str(checksum)
        assert event.ingest_ordinal == frame.ingest_ordinal
        assert raw[0].payload == body
        replay = adapter.new_reducer(instrument, key)
        replay.reset(feed.epoch, feed.segment_id)
        assert replay.apply((event,)).book == feed.book

        corrupt = template.replace(b"CHECKSUM", str(checksum ^ 1).encode())
        feed._receive(corrupt, "ws", adapter.websocket_url, feed.epoch)
        rejected = feed.queue.get_nowait()
        with pytest.raises(FeedFault, match="checksum_mismatch"):
            await feed._process(rejected)
        # Rejected source remains visible; its explicit gap follows, not a fake match.
        failed_event = next(
            event
            for event in reversed(normalized)
            if isinstance(event.payload, BookUpdate)
        )
        assert isinstance(failed_event.payload, BookUpdate)
        assert failed_event.ingest_ordinal == rejected.ingest_ordinal
        assert failed_event.checksum.result == "unchecked"
        assert failed_event.checksum.calculated is None
        feed._gap("checksum_mismatch")
        assert isinstance(normalized[-1].payload, Gap)
        assert normalized[-1].payload.reason_code == "checksum_mismatch"
        assert normalized[-1].ingest_ordinal > failed_event.ingest_ordinal
        assert raw[1].payload == corrupt

    asyncio.run(scenario())


@pytest.mark.parametrize("sink_kind", ["raw", "events", "book"])
@pytest.mark.parametrize("failure_kind", ["object", "long", "control", "broken_str"])
def test_arbitrary_sink_failure_recovers_and_cleans_up(sink_kind, failure_kind):
    async def scenario():
        class BrokenFailure(RuntimeError):
            def __str__(self):
                raise RuntimeError("cannot stringify")

        failure = (
            BrokenFailure()
            if failure_kind == "broken_str"
            else RuntimeError(
                "x" * 5000 if failure_kind == "long" else "bad\n\x00detail"
            )
        )
        failure.reason = object() if failure_kind == "object" else failure.args
        failed = False
        gaps, sockets = [], []
        recovered = asyncio.Event()

        def fail_once():
            nonlocal failed
            if not failed:
                failed = True
                raise failure

        def raw_sink(frame):
            if sink_kind == "raw":
                fail_once()

        def event_sink(events):
            gaps.extend(e for e in events if isinstance(e.payload, Gap))
            if sink_kind == "events" and any(
                isinstance(e.payload, BookUpdate) for e in events
            ):
                fail_once()

        def book_sink(book):
            if book.quality.integrity == "valid":
                if sink_kind == "book":
                    fail_once()
                if feed.epoch >= 2:
                    recovered.set()

        def connect(*args, **kwargs):
            socket = FixtureSocket([b"ok"])
            sockets.append(socket)
            return socket

        feed = supervisor(
            adapter=FixtureAdapter(snapshot=False),
            callbacks=FeedCallbacks(raw=raw_sink, events=event_sink, book=book_sink),
            config=fast_config(snapshot_timeout=1, silence_timeout=1),
            ws_connect=connect,
        )
        task = asyncio.create_task(feed.run())
        try:
            await asyncio.wait_for(recovered.wait(), 2)
            assert not task.done()
            assert feed.book.quality.integrity == "valid"
            assert (
                gaps
                and gaps[0].payload.reason_code
                == {
                    "raw": "capture_overflow",
                    "events": "event_sink_failed",
                    "book": "book_sink_failed",
                }[sink_kind]
            )
            assert len(feed.diagnostic_detail) <= 4096
            assert all(c.isprintable() for c in feed.diagnostic_detail)
            if sink_kind != "book":
                assert not feed.book.quality.capture_complete
                assert gaps[0].payload.capture_lost
        finally:
            task.cancel()
            result = await asyncio.gather(task, return_exceptions=True)
        assert isinstance(result[0], asyncio.CancelledError)
        assert not feed._running and feed.lifecycle == "disconnected"
        assert all(socket.closed for socket in sockets)
        assert gaps[-1].payload.reason_code == "owner_stopped"

    asyncio.run(scenario())


def test_failing_gap_and_diagnostic_sinks_cannot_kill_owner():
    async def scenario():
        recovered = asyncio.Event()
        sockets = []

        def events(batch):
            if feed.epoch == 1 or any(isinstance(e.payload, Gap) for e in batch):
                raise RuntimeError("\x00" * 6000)

        def diagnostic(reason):
            raise RuntimeError("diagnostic sink failure")

        def book(value):
            if value.quality.integrity == "valid":
                recovered.set()
            else:
                raise RuntimeError("invalid-book sink failure")

        def connect(*args, **kwargs):
            socket = FixtureSocket([b"ok"])
            sockets.append(socket)
            return socket

        feed = supervisor(
            adapter=FixtureAdapter(snapshot=False),
            callbacks=FeedCallbacks(events=events, book=book, diagnostic=diagnostic),
            config=fast_config(silence_timeout=1),
            ws_connect=connect,
        )
        task = asyncio.create_task(feed.run())
        try:
            await asyncio.wait_for(recovered.wait(), 2)
            assert not task.done()
            assert feed.epoch >= 2
            assert not feed.capture_complete
            assert not feed.book.quality.capture_complete
        finally:
            task.cancel()
            result = await asyncio.gather(task, return_exceptions=True)
        assert isinstance(result[0], asyncio.CancelledError)
        assert not feed._running
        assert all(socket.closed for socket in sockets)

    asyncio.run(scenario())


@pytest.mark.parametrize("reason", [object(), "x" * 6000, "bad\nreason", "blocked"])
def test_snapshot_exception_reasons_are_bounded_and_preserve_known_codes(reason):
    async def scenario():
        async def fetch(request):
            raise PublicTransportError(reason)

        events = []
        feed = supervisor(
            http_fetch=fetch, callbacks=FeedCallbacks(events=events.extend)
        )
        feed._start_epoch(True)
        await feed._snapshot(
            feed.adapter.snapshot_request(feed.instrument, feed.key), feed.epoch
        )
        feed._gap(feed._fault_reason)
        assert events[-1].payload.reason_code == (
            "snapshot:blocked"
            if reason == "blocked"
            else "snapshot:invalid_failure_reason"
        )
        assert events[-1].payload.first_missing_ordinal is None
        assert events[-1].payload.last_missing_ordinal is None

    asyncio.run(scenario())


@pytest.mark.parametrize("loss_kind", ["count", "bytes", "capture"])
def test_known_lost_ordinals_include_flushed_queue_not_other_stream(loss_kind):
    async def scenario():
        boundary = ReceiveBoundary()
        raw, events = [], []

        def capture(frame):
            raw.append(frame)
            if loss_kind == "capture" and len(raw) == 2:
                raise RuntimeError("capture failed")

        feed = supervisor(
            callbacks=FeedCallbacks(raw=capture, events=events.extend),
            config=SupervisorConfig(
                queue_count=1 if loss_kind == "count" else 10,
                queue_bytes=2 if loss_kind == "bytes" else 100,
            ),
        )
        other = supervisor()
        feed.boundary = other.boundary = boundary
        feed._start_epoch(False)
        other._start_epoch(False)
        feed._receive(b"ok", "ws", "endpoint", feed.epoch)
        other._receive(b"ok", "ws", "endpoint", other.epoch)
        other_frame = other.queue.get_nowait()
        feed._receive(b"ok", "ws", "endpoint", feed.epoch)
        assert feed._fault.is_set()
        feed._gap(feed._fault_reason)
        gap = events[-1].payload
        assert gap.first_missing_ordinal == raw[0].ingest_ordinal
        assert gap.last_missing_ordinal == raw[1].ingest_ordinal
        assert (
            gap.first_missing_ordinal
            < other_frame.ingest_ordinal
            < gap.last_missing_ordinal
        )
        assert gap.affected_streams == (feed.stream_id,)
        assert gap.capture_lost  # Raw or required normalized delivery was lost.
        assert feed.queue.empty() and feed.queued_bytes == 0
        feed._gap("unknown_disconnect")
        assert events[-1].payload.first_missing_ordinal is None
        assert events[-1].payload.last_missing_ordinal is None

    asyncio.run(scenario())


def test_single_capture_loss_records_exact_ordinal():
    events, raw = [], []

    def capture(frame):
        raw.append(frame)
        raise RuntimeError("capture failed")

    feed = supervisor(callbacks=FeedCallbacks(raw=capture, events=events.extend))
    feed._start_epoch(False)
    feed._receive(b"ok", "ws", "endpoint", feed.epoch)
    feed._gap(feed._fault_reason)
    gap = events[-1].payload
    assert (
        gap.first_missing_ordinal == gap.last_missing_ordinal == raw[0].ingest_ordinal
    )
    assert gap.capture_lost


def test_processing_stages_use_live_origin_without_rewriting_source_receive(
    monkeypatch,
):
    async def scenario():
        delivered = []
        feed = supervisor(callbacks=FeedCallbacks(events=delivered.extend))
        feed._start_epoch(False)
        frame = feed.boundary.frame(
            feed.stream_id, feed.connection_id, feed.epoch, "ws", "endpoint", b"ok"
        )
        origin = frame.receive_mono_ns
        ticks = iter(origin + offset for offset in (100, 200, 300, 400, 500, 600))
        monkeypatch.setattr(time, "monotonic_ns", lambda: next(ticks))
        await feed._process(frame)
        event = delivered[-1]
        assert event.receive_mono_ns == origin
        assert event.receive_wall_ns == frame.receive_wall_ns
        assert (
            event.process_start_mono_ns,
            event.process_end_mono_ns,
            event.publish_mono_ns,
        ) == (origin + 200, origin + 500, origin + 600)
        stages = feed.last_processing
        assert stages.clock_id == frame.clock_id
        assert stages.queue_exit_mono_ns - stages.receive_mono_ns == 100
        assert stages.decode_start_mono_ns - stages.queue_exit_mono_ns == 100
        assert stages.decode_end_mono_ns - stages.decode_start_mono_ns == 100
        assert stages.validation_end_mono_ns - stages.decode_end_mono_ns == 100
        assert feed.book.bids[0].price == Decimal("99")

    asyncio.run(scenario())


@pytest.fixture
def coinbase_wire_owner(monkeypatch):
    import json
    from types import SimpleNamespace

    import src.workstation.ingestion as ingestion
    from src.workstation.adapters.coinbase import CoinbaseAdapter

    now = [1]
    monkeypatch.setattr(
        ingestion,
        "time",
        SimpleNamespace(
            monotonic=lambda: now[0],
            monotonic_ns=lambda: now[0] * 1_000_000_000,
            time_ns=lambda: now[0] * 1_000_000_000,
        ),
    )

    def create(channel):
        instrument = synthetic_instrument(
            venue="coinbase",
            api_family="advanced-trade",
            instrument_id="coinbase:advanced-trade:spot:BTC-USD",
            native_symbol="BTC-USD",
            status="active",
        )
        events, raw = [], []
        feed = FeedSupervisor(
            CoinbaseAdapter(),
            instrument,
            SubscriptionKey.for_instrument(instrument, channel=channel),
            callbacks=FeedCallbacks(events=events.extend, raw=raw.append),
        )
        feed._start_epoch(False)

        async def receive(at, wire_channel, sequence, rows):
            now[0] = at
            feed._receive(
                json.dumps(
                    {
                        "channel": wire_channel,
                        "timestamp": "2025-01-01T00:00:00Z",
                        "sequence_num": sequence,
                        "events": rows,
                    }
                ).encode(),
                "ws",
                feed.adapter.websocket_url,
                feed.epoch,
            )
            frame = feed.queue.get_nowait()
            feed.queued_bytes -= len(frame.payload)
            await feed._process(frame)

        return SimpleNamespace(
            feed=feed, receive=receive, now=now, events=events, raw=raw
        )

    return create


@pytest.mark.parametrize("channel", ["book", "trades"])
def test_coinbase_ignored_market_frames_cannot_extend_watchdog(
    coinbase_wire_owner, channel
):
    async def scenario():
        owner = coinbase_wire_owner(channel)
        feed = owner.feed
        wire_channel = "l2_data" if channel == "book" else "market_trades"
        subscription_channel = "level2" if channel == "book" else "market_trades"
        await owner.receive(
            1,
            "subscriptions",
            0,
            [{"subscriptions": {subscription_channel: ["BTC-USD"]}}],
        )
        if channel == "book":
            market = [
                {
                    "type": "snapshot",
                    "product_id": "BTC-USD",
                    "updates": [
                        {"side": "bid", "price_level": "99", "new_quantity": "1"},
                        {"side": "offer", "price_level": "101", "new_quantity": "1"},
                    ],
                }
            ]
        else:
            market = [
                {
                    "type": "update",
                    "trades": [
                        {
                            "product_id": "BTC-USD",
                            "trade_id": "first",
                            "time": "2025-01-01T00:00:00Z",
                            "price": "100",
                            "size": "1",
                            "side": "BUY",
                        }
                    ],
                }
            ]
        await owner.receive(3, wire_channel, 1, market)
        assert feed._valid and feed.last_valid == 3
        initial_book = feed.book

        if channel == "trades":
            # A new connection sequence carrying an already seen print is not evidence.
            await owner.receive(10, wire_channel, 2, market)
            assert feed.last_valid == 3
            assert feed.duplicate_trades == 1
            assert owner.events[-1].payload.reason_code == "duplicate_trade"
            # A previously unseen ID on an ignored sequence is also not accepted evidence.
            market[0]["trades"][0]["trade_id"] = "ignored-new-id"
            ignored_sequence = 2
        else:
            market[0]["updates"][0]["new_quantity"] = "9"
            ignored_sequence = 1
        await owner.receive(20, wire_channel, ignored_sequence, market)
        assert feed.last_valid == 3
        assert feed.last_transport == 20
        if channel == "book":
            assert feed.book.revision == initial_book.revision
            assert feed.book.bids == initial_book.bids
            assert feed.book.quality.last_healthy_observation_mono_ns == 3_000_000_000
        else:
            assert owner.events[-1].payload == Control(
                "ack",
                "unaccepted_trade_sequence",
                f"{feed.instrument.instrument_id}:trade:ignored-new-id",
            )
            assert feed.duplicate_trades == 1

        # Even heartbeat-shaped input must pass the native sequence validator.
        await owner.receive(33, "heartbeats", ignored_sequence, [{}])
        assert feed.last_valid == 3
        assert feed.last_transport == 33
        assert owner.raw[-1].receive_mono_ns == 33_000_000_000
        with pytest.raises(FeedFault, match="^valid_data_stalled$"):
            await feed._consume(1, require_ack=True)

    asyncio.run(scenario())


@pytest.mark.parametrize("rejected_sequence", [0, 2])
def test_coinbase_unaccepted_prints_preserve_evidence_without_training_dedup(
    coinbase_wire_owner, rejected_sequence
):
    from src.workstation.ingestion import decode_frame

    async def scenario():
        owner = coinbase_wire_owner("trades")
        feed = owner.feed
        first = {
            "product_id": "BTC-USD",
            "trade_id": "first",
            "time": "2025-01-01T00:00:00Z",
            "price": "100",
            "size": "1",
            "side": "BUY",
        }
        await owner.receive(
            1, "market_trades", 0, [{"type": "update", "trades": [first]}]
        )
        assert isinstance(owner.events[-1].payload, Trade)
        first_dedup_key = owner.events[-1].payload.dedup_key
        dedup_before = tuple(feed._dedup)
        feed._acked = False
        event_count = len(owner.events)
        rows = [{"type": "update", "trades": [first, {**first, "trade_id": "late"}]}]
        if rejected_sequence == 2:
            with pytest.raises(FeedFault, match="^sequence_gap$"):
                await owner.receive(2, "market_trades", rejected_sequence, rows)
        else:
            await owner.receive(2, "market_trades", rejected_sequence, rows)

        frame = owner.raw[-1]
        decoded = decode_frame(
            feed.adapter,
            feed.instrument,
            feed.key,
            frame,
            feed.segment_id,
            feed.source_mode,
        )
        delivered = owner.events[event_count:]
        controls = [
            event for event in delivered if event.ingest_ordinal == frame.ingest_ordinal
        ]
        assert [event.order_key for event in controls] == [
            (frame.ingest_ordinal, 0),
            (frame.ingest_ordinal, 1),
        ]
        assert len(decoded) == 2
        for event, source in zip(controls, decoded, strict=True):
            assert event == replace(
                source,
                payload=Control(
                    "ack", "unaccepted_trade_sequence", source.payload.dedup_key[:4096]
                ),
                process_start_mono_ns=event.process_start_mono_ns,
                process_end_mono_ns=event.process_end_mono_ns,
                publish_mono_ns=event.publish_mono_ns,
            )
        assert tuple(feed._dedup) == dedup_before
        assert not feed._acked
        assert feed.last_valid == 1
        assert feed.last_transport == 2
        assert feed.duplicate_trades == 0
        assert frame.receive_mono_ns == 2_000_000_000
        assert feed.capture_complete
        assert feed._pending_ordinal is None

        if rejected_sequence == 2:
            assert len(delivered) == 3
            gap = delivered[-1]
            assert delivered == [*controls, gap]
            assert gap.payload == Gap(
                "sequence_gap", affected_streams=(feed.stream_id,)
            )
            assert controls[-1].order_key < gap.order_key
            assert gap.connection_epoch == frame.connection_epoch
            assert gap.connection_id == frame.connection_id
            assert gap.stream_id == frame.stream_id
            assert gap.segment_id == controls[-1].segment_id
            assert gap.receive_mono_ns == frame.receive_mono_ns
            assert feed._fault.is_set()
            assert feed.lifecycle == "resynchronizing"
            # A pending fault wins even when acknowledgement/data deadlines expire.
            owner.now[0] = 31
            with pytest.raises(FeedFault, match="^sequence_gap$"):
                await feed._consume(1, require_ack=True)
            feed._gap(feed._fault_reason)
            cleanup = owner.events[-1]
            assert cleanup.payload == gap.payload
            assert gap.order_key < cleanup.order_key
            assert not feed._valid
            assert feed.capture_complete
            assert tuple(feed._dedup) == dedup_before
            assert feed.last_transport == 2 and feed.last_valid == 1
        else:
            assert delivered == controls
            assert not feed._fault.is_set()
            assert feed._valid and feed.lifecycle == "live"
            # Isolate valid-data expiry from the deliberately unset acknowledgement.
            # Rejected input refreshed transport, so silence has not yet expired.
            owner.now[0] = 31
            with pytest.raises(FeedFault, match="^valid_data_stalled$"):
                await feed._consume(1, require_ack=False)
            await owner.receive(32, "market_trades", 1, rows)
            duplicate, accepted = owner.events[-2:]
            assert duplicate.payload == Control(
                "ack", "duplicate_trade", first_dedup_key
            )
            assert isinstance(accepted.payload, Trade)
            assert accepted.payload.trade_id == "late"
            assert feed.duplicate_trades == 1
            assert feed._acked and feed.last_valid == 32
            assert feed.last_transport == 32

    asyncio.run(scenario())


@pytest.mark.parametrize("quiet_channel", ["heartbeats", "market_trades"])
def test_coinbase_quiet_trade_transport_stays_operational_until_true_silence(
    coinbase_wire_owner, quiet_channel
):
    async def scenario():
        owner = coinbase_wire_owner("trades")
        feed = owner.feed
        await owner.receive(
            1,
            "subscriptions",
            0,
            [{"subscriptions": {"market_trades": ["BTC-USD"]}}],
        )
        history = [
            {
                "type": "snapshot",
                "trades": [
                    {
                        "product_id": "BTC-USD",
                        "trade_id": "history",
                        "time": "2025-01-01T00:00:00Z",
                        "price": "100",
                        "size": "1",
                        "side": "SELL",
                    }
                ],
            }
        ]
        await owner.receive(2, "market_trades", 1, history)
        quiet = (
            [{"current_time": "2025-01-01T00:00:00Z", "heartbeat_counter": "1"}]
            if quiet_channel == "heartbeats"
            else [{"type": "update", "trades": []}]
        )
        await owner.receive(3, quiet_channel, 2, quiet)
        assert not feed._valid
        assert feed.last_valid == 1
        history[0]["type"] = "update"
        history[0]["trades"][0]["trade_id"] = "first"
        await owner.receive(4, "market_trades", 3, history)
        assert feed._valid

        # More than a watchdog period elapses, but accepted quiet transport survives.
        for sequence, at in enumerate((10, 29, 48), start=4):
            await owner.receive(at, quiet_channel, sequence, quiet)
            assert feed.last_valid == at
            assert feed.last_transport == at
            assert feed.lifecycle == "live"
        assert [
            event.payload.trade_id
            for event in owner.events
            if isinstance(event.payload, Trade)
            and not event.payload.is_subscription_history
        ] == ["first"]
        assert feed.config.valid_data_timeout == 30
        assert feed.config.silence_timeout == 30
        owner.now[0] = 78
        with pytest.raises(FeedFault, match="^transport_silence$"):
            await feed._consume(1, require_ack=True)

    asyncio.run(scenario())


def test_quiet_trade_transport_keeps_owner_alive_but_never_invents_a_trade():
    async def scenario():
        delivered = []
        feed = supervisor(
            channel="trades", callbacks=FeedCallbacks(events=delivered.extend)
        )
        feed._start_epoch(False)

        async def process(payload):
            frame = feed.boundary.frame(
                feed.stream_id,
                feed.connection_id,
                feed.epoch,
                "ws",
                "endpoint",
                payload,
            )
            await feed._process(frame)

        await process(b"heartbeat")
        assert not feed._valid
        await process(b"trade1")
        assert feed._valid
        feed.last_valid = 0
        await process(b"heartbeat")
        assert feed.last_valid > 0
        assert [
            event.payload.dedup_key
            for event in delivered
            if isinstance(event.payload, Trade)
        ] == ["trade1"]
        assert delivered[-1].payload == Control("heartbeat")

    asyncio.run(scenario())


@pytest.mark.parametrize("fault", ["disconnect", "checksum", "overflow"])
def test_kraken_gap_requires_native_snapshot_and_isolates_trade_channel(fault):
    import zlib

    from src.workstation.adapters.kraken import KrakenAdapter

    async def scenario():
        adapter = KrakenAdapter()
        instrument = replace(
            synthetic_instrument(
                venue="kraken", api_family="spot-v2", native_symbol="BTC/USD"
            ),
            native_asset_id="XXBTZUSD",
        )
        books, events = [], []
        feed = FeedSupervisor(
            adapter,
            instrument,
            SubscriptionKey.for_instrument(instrument, depth=25),
            config=SupervisorConfig(queue_count=1),
            callbacks=FeedCallbacks(book=books.append, events=events.extend),
        )
        peer = supervisor(channel="trades")
        peer._start_epoch(False)
        await peer._process(
            peer.boundary.frame(
                peer.stream_id, peer.connection_id, peer.epoch, "ws", "peer", b"trade1"
            )
        )
        peer_epoch, peer_valid = peer.epoch, peer.last_valid
        checksum = zlib.crc32(b"101010009901000") & 0xFFFFFFFF
        snapshot = (
            b'{"channel":"book","type":"snapshot","data":[{"symbol":"BTC/USD",'
            b'"bids":[{"price":"99.0","qty":"1.000"}],'
            b'"asks":[{"price":"101.0","qty":"1.000"}],"checksum":'
            + str(checksum).encode()
            + b"}]}"
        )
        delta = snapshot.replace(b'"snapshot"', b'"update"')

        async def process(body, *, rest=False):
            frame = feed.boundary.frame(
                feed.stream_id,
                feed.connection_id,
                feed.epoch,
                "rest" if rest else "ws",
                adapter.snapshot_request(instrument, feed.key).endpoint_id
                if rest
                else adapter.websocket_url,
                body,
            )
            await feed._process(frame)
            return frame

        feed._start_epoch(False)
        old = await process(snapshot)
        initial = feed.book
        assert initial.quality.integrity == "valid"
        if fault == "checksum":
            corrupt = delta.replace(str(checksum).encode(), str(checksum ^ 1).encode())
            with pytest.raises(FeedFault, match="checksum_mismatch"):
                await process(corrupt)
        elif fault == "disconnect":

            class ClosedSocket:
                def __aiter__(self):
                    return self

                async def __anext__(self):
                    raise StopAsyncIteration

            await feed._reader(ClosedSocket(), adapter.websocket_url, feed.epoch)
        else:
            feed._receive(delta, "ws", adapter.websocket_url, feed.epoch)
            feed._receive(delta, "ws", adapter.websocket_url, feed.epoch)
        assert feed._fault.is_set()
        assert feed.book.quality.integrity == "invalid"
        after_fault = len(books)
        with pytest.raises(FeedFault):
            await process(delta)
        assert len(books) == after_fault
        feed._gap(feed._fault_reason)

        # An independent REST observation is useful, but cannot repair WS continuity.
        feed._start_epoch(True)
        await process(
            b'{"error":[],"result":{"XXBTZUSD":{"bids":[["99.0","1.000",1]],'
            b'"asks":[["101.0","1.000",1]]}}}',
            rest=True,
        )
        rest_book = feed.book
        assert rest_book.quality.lifecycle == "degraded"
        assert not rest_book.quality.capabilities.exact_event_flow
        feed._start_epoch(False)
        with pytest.raises(FeedFault):
            await process(delta)
        assert feed.book is None or feed.book.quality.integrity != "valid"

        feed._gap(feed._fault_reason)
        feed._start_epoch(False)
        await feed._process(old)
        assert feed.book is None
        native_frame = await process(snapshot)
        assert feed.book.quality.integrity == "valid"
        assert feed.book.quality.source_mode == "ws_delta"
        assert (
            feed.book.connection_epoch
            > rest_book.connection_epoch
            > initial.connection_epoch
        )
        assert feed.book.segment_id not in (initial.segment_id, rest_book.segment_id)
        assert feed.book.quality.continuous_since_ordinal == native_frame.ingest_ordinal
        if fault == "overflow":
            assert not feed.book.quality.capture_complete
        assert (
            peer._valid and peer.epoch == peer_epoch and peer.last_valid == peer_valid
        )
        assert any(isinstance(event.payload, Gap) for event in events)

    asyncio.run(scenario())


def test_kraken_history_heartbeat_and_duplicate_do_not_establish_live_trade_epoch():
    from src.workstation.adapters.kraken import KrakenAdapter

    async def scenario():
        instrument = synthetic_instrument(
            venue="kraken", api_family="spot-v2", native_symbol="BTC/USD"
        )
        events = []
        feed = FeedSupervisor(
            KrakenAdapter(),
            instrument,
            SubscriptionKey.for_instrument(instrument, channel="trades"),
            callbacks=FeedCallbacks(events=events.extend),
        )

        async def process(body):
            await feed._process(
                feed.boundary.frame(
                    feed.stream_id,
                    feed.connection_id,
                    feed.epoch,
                    "ws",
                    feed.adapter.websocket_url,
                    body,
                )
            )

        history = (
            b'{"channel":"trade","type":"snapshot","data":[{"symbol":"BTC/USD",'
            b'"trade_id":1,"price":"100","qty":"1","side":"buy"}]}'
        )
        live = history.replace(b'"snapshot"', b'"update"').replace(
            b'"trade_id":1', b'"trade_id":2'
        )
        feed._start_epoch(False)
        await process(history)
        await process(b'{"channel":"heartbeat"}')
        assert not feed._valid
        await process(live)
        assert feed._valid
        feed._gap("ws_closed")
        feed._start_epoch(False)
        await process(live)
        await process(b'{"channel":"heartbeat"}')
        assert not feed._valid
        trades = [event.payload for event in events if isinstance(event.payload, Trade)]
        assert len(trades) == 2
        assert trades[0].is_subscription_history
        assert not trades[1].is_subscription_history

    asyncio.run(scenario())


@pytest.mark.parametrize("status", [403, 451, 404, 410])
@pytest.mark.parametrize("source", ["ws", "rest", "fallback"])
def test_admitted_denial_is_terminal_without_fallback_or_retry(status, source):
    from websockets.datastructures import Headers
    from websockets.exceptions import InvalidStatus
    from websockets.http11 import Response

    async def scenario():
        denied = asyncio.Event()
        attempts, requests = [], []
        reason = "blocked" if status in (403, 451) else "unsupported"

        def connect(*args, **kwargs):
            attempts.append(status)
            if source == "fallback":
                raise OSError("authored disconnect")
            raise InvalidStatus(Response(status, "authored refusal", Headers()))

        async def fetch(request):
            requests.append(request)
            raise PublicTransportError(
                reason, status=status, endpoint_id=request.endpoint_id
            )

        def diagnostic(value):
            if value.endswith(reason):
                denied.set()

        feed = supervisor(
            adapter=FixtureAdapter(ws=source != "rest"),
            ws_connect=connect,
            http_fetch=fetch,
            config=fast_config(ws_failures_before_rest=1),
            callbacks=FeedCallbacks(diagnostic=diagnostic),
        )
        task = asyncio.create_task(feed.run())
        try:
            await asyncio.wait_for(denied.wait(), 1)
            assert feed.lifecycle == reason
            assert str(status) in feed.diagnostic_detail
            assert feed.provider_http_status == status
            assert len(requests) == (0 if source == "ws" else 1)
            assert not task.done()
            feed.request_stop()
            await asyncio.wait_for(task, 1)
            assert len(attempts) == (0 if source == "rest" else 1)
            assert len(requests) == (0 if source == "ws" else 1)
            # Recorder teardown/re-attachment restarts this same admitted owner.
            # It cannot turn a terminal provider refusal into a fresh attempt.
            denied.clear()
            restarted = asyncio.create_task(feed.run())
            await asyncio.wait_for(denied.wait(), 1)
            assert feed.lifecycle == reason
            assert len(attempts) == (0 if source == "rest" else 1)
            assert len(requests) == (0 if source == "ws" else 1)
            feed.request_stop()
            await asyncio.wait_for(restarted, 1)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize("dated", [False, True])
@pytest.mark.parametrize("fallback", [False, True])
def test_ws_retry_deadline_precedes_reconnect_and_delegated_rest(
    monkeypatch, status, dated, fallback
):
    from email.utils import formatdate
    from types import SimpleNamespace

    from websockets.datastructures import Headers
    from websockets.exceptions import InvalidStatus
    from websockets.http11 import Response

    from src.workstation import ingestion, transport

    async def scenario():
        now = [1000.0]
        monkeypatch.setattr(
            ingestion,
            "time",
            SimpleNamespace(
                monotonic=lambda: now[0],
                monotonic_ns=time.monotonic_ns,
                time_ns=time.time_ns,
            ),
        )
        monkeypatch.setattr(transport, "time", SimpleNamespace(time=lambda: 1000.0))
        header = formatdate(1120, usegmt=True) if dated else "120"
        waiting, release, resumed = asyncio.Event(), asyncio.Event(), asyncio.Event()
        attempts, requests, waits = [], [], []

        def connect(*args, **kwargs):
            attempts.append(now[0])
            if len(attempts) == 1:
                raise InvalidStatus(
                    Response(
                        status, "authored cooldown", Headers({"Retry-After": header})
                    )
                )
            resumed.set()
            return FixtureSocket()

        async def fetch(request):
            requests.append(now[0])
            resumed.set()
            await asyncio.Event().wait()

        async def cooldown(delay):
            waits.append(delay)
            waiting.set()
            await release.wait()

        feed = supervisor(
            adapter=FixtureAdapter(snapshot=fallback),
            ws_connect=connect,
            http_fetch=fetch,
            config=fast_config(ws_failures_before_rest=1),
        )
        monkeypatch.setattr(feed, "_cooldown", cooldown)
        task = asyncio.create_task(feed.run())
        try:
            await asyncio.wait_for(waiting.wait(), 1)
            assert waits == [120]
            assert attempts == [1000] and requests == []
            assert feed._ws_retry_until == 1120
            assert feed.provider_http_status == status
            now[0] = 1120
            release.set()
            await asyncio.wait_for(resumed.wait(), 1)
            assert attempts == ([1000] if fallback else [1000, 1120])
            assert requests == ([1120] if fallback else [])
            feed.request_stop()
            await asyncio.wait_for(task, 1)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_duplicate_retry_after_headers_honor_longest_valid_deadline(monkeypatch):
    from email.utils import formatdate
    from types import SimpleNamespace
    from websockets.datastructures import Headers
    from websockets.exceptions import InvalidStatus
    from websockets.http11 import Response
    from src.workstation import ingestion, transport

    async def scenario():
        monkeypatch.setattr(
            ingestion,
            "time",
            SimpleNamespace(
                monotonic=lambda: 1000.0,
                monotonic_ns=time.monotonic_ns,
                time_ns=time.time_ns,
            ),
        )
        monkeypatch.setattr(transport, "time", SimpleNamespace(time=lambda: 1000.0))
        observed = asyncio.Event()
        calls = []

        def connect(*args, **kwargs):
            calls.append(args)
            raise InvalidStatus(
                Response(
                    503,
                    "authored cooldown",
                    Headers(
                        [
                            ("Retry-After", "not-a-date"),
                            ("Retry-After", "120"),
                            ("Retry-After", formatdate(1150, usegmt=True)),
                            ("Retry-After", "-1"),
                        ]
                    ),
                )
            )

        feed = supervisor(
            ws_connect=connect,
            config=fast_config(ws_failures_before_rest=1),
            callbacks=FeedCallbacks(diagnostic=lambda _: observed.set()),
        )
        task = asyncio.create_task(feed.run())
        try:
            await asyncio.wait_for(observed.wait(), 1)
            assert len(calls) == 1
            assert feed.provider_http_status == 503
            assert feed._ws_retry_until == 1150
            assert feed.retry_status(1000.0) == (
                1150 * 1_000_000_000,
                150 * 1_000_000_000,
            )
            feed.request_stop()
            await asyncio.wait_for(task, 1)
            assert len(calls) == 1
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_fresh_admission_keeps_exact_cooldown_without_poisoning_peer(tmp_path):
    from websockets.datastructures import Headers
    from websockets.exceptions import InvalidStatus
    from websockets.http11 import Response

    async def scenario():
        catalog, instrument = make_catalog()
        peer = synthetic_instrument(base="ETH")
        catalog.instruments.apply_metadata(
            MetadataSnapshot("fixture", 2, "synthetic", (instrument, peer))
        )
        key = SubscriptionKey.for_instrument(instrument)
        peer_key = SubscriptionKey.for_instrument(peer)
        attempted = asyncio.Event()
        peer_started = asyncio.Event()
        attempts = []

        def connect(*args, **kwargs):
            attempts.append(time.monotonic())
            if len(attempts) == 1:
                attempted.set()
                raise InvalidStatus(
                    Response(
                        429,
                        "authored cooldown",
                        Headers({"Retry-After": "120"}),
                    )
                )
            peer_started.set()
            return FixtureSocket(repeat=b"ack")

        registry = SubscriptionRegistry(
            catalog,
            supervisor_factory=lambda *args, **kwargs: FeedSupervisor(
                *args,
                **kwargs,
                ws_connect=connect,
            ),
            lock_path=tmp_path / "collector",
            config=fast_config(ws_failures_before_rest=1),
        )
        try:
            await registry.acquire("browser", key)
            await asyncio.wait_for(attempted.wait(), 1)

            async def cooldown_sample():
                while registry.snapshot()[0].retry_remaining_ns is None:
                    await asyncio.sleep(0)

            await asyncio.wait_for(cooldown_sample(), 1)
            assert registry.snapshot()[0].provider_http_status == 429
            await registry.release_client("browser")
            await registry.acquire("peer", peer_key)
            await asyncio.wait_for(peer_started.wait(), 1)
            await registry.acquire("browser-new", key)

            async def readmitted_deadline():
                while True:
                    scoped = next(row for row in registry.snapshot() if row.key == key)
                    if scoped.retry_remaining_ns is not None:
                        return scoped
                    await asyncio.sleep(0)

            scoped = await asyncio.wait_for(readmitted_deadline(), 1)
            assert len(attempts) == 2
            assert scoped.provider_http_status is None
            assert scoped.retry_remaining_ns is not None
            assert scoped.retry_after_mono_ns is not None
            assert scoped.retry_remaining_ns > 0
        finally:
            await registry.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("source", ["ws", "http"])
def test_owner_stop_interrupts_long_retry_without_another_operation(source):
    from websockets.datastructures import Headers
    from websockets.exceptions import InvalidStatus
    from websockets.http11 import Response

    async def scenario():
        waiting = asyncio.Event()
        attempts = []

        def connect(*args, **kwargs):
            attempts.append("ws")
            raise InvalidStatus(
                Response(503, "authored cooldown", Headers({"Retry-After": "3600"}))
            )

        async def fetch(request):
            attempts.append("http")
            raise PublicTransportError("server_error", status=503, retry_after=3600)

        feed = supervisor(
            adapter=FixtureAdapter(ws=source == "ws"),
            ws_connect=connect,
            http_fetch=fetch,
            callbacks=FeedCallbacks(diagnostic=lambda reason: waiting.set()),
        )
        task = asyncio.create_task(feed.run())
        try:
            await asyncio.wait_for(waiting.wait(), 1)
            feed.request_stop()
            await asyncio.wait_for(task, 1)
            assert attempts == [source]
            assert not feed._running
            cooling = asyncio.Event()
            original_cooldown = feed._cooldown

            async def observe_cooldown(delay):
                assert delay > 0
                cooling.set()
                await original_cooldown(delay)

            feed._cooldown = observe_cooldown
            restarted = asyncio.create_task(feed.run())
            await asyncio.wait_for(cooling.wait(), 1)
            assert attempts == [source]
            feed.request_stop()
            await asyncio.wait_for(restarted, 1)
            assert attempts == [source]
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_snapshot_owner_receives_retry_deadline_before_bootstrap_timeout(monkeypatch):
    from src.workstation import ingestion

    async def scenario():
        failed = asyncio.Event()
        calls = []

        async def fetch(request, *, attempts):
            calls.append(attempts)
            raise PublicTransportError("server_error", status=503, retry_after=120)

        monkeypatch.setattr(ingestion, "fetch_public", fetch)
        feed = supervisor(
            adapter=FixtureAdapter(ws=False),
            config=fast_config(),
            callbacks=FeedCallbacks(diagnostic=lambda reason: failed.set()),
        )
        started = time.monotonic()
        task = asyncio.create_task(feed.run())
        try:
            await asyncio.wait_for(failed.wait(), 1)
            assert calls == [1]
            assert feed._http_retry_until >= started + 120
            feed.request_stop()
            await asyncio.wait_for(task, 1)
            assert calls == [1]
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_decode_gap_invalidates_book_before_slow_socket_close():
    async def scenario():
        closing, release = asyncio.Event(), asyncio.Event()

        class SlowCloseSocket(FixtureSocket):
            async def __aexit__(self, *args):
                closing.set()
                await release.wait()
                self.closed = True

        socket = SlowCloseSocket([b"ok", b"bad"])
        feed = supervisor(
            ws_connect=lambda *args, **kwargs: socket,
            config=fast_config(),
        )
        task = asyncio.create_task(feed._ws_session())
        try:
            await asyncio.wait_for(closing.wait(), 1)
            assert feed.book is not None
            assert feed.book.quality.integrity == "invalid"
            assert feed.book.quality.continuous_since_ordinal is None
            assert feed.book.quality.reason_codes == ("decode:bad_json",)
            assert not socket.closed
            release.set()
            with pytest.raises(FeedFault, match="decode:bad_json"):
                await asyncio.wait_for(task, 1)
        finally:
            release.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


@pytest.mark.parametrize("source", ["ws", "http"])
@pytest.mark.parametrize("status", [403, 404, 429, 503])
@pytest.mark.parametrize("restart", ["attach", "detach"])
def test_response_policy_survives_recorder_restart_before_parent_handling(
    monkeypatch, tmp_path, source, status, restart
):
    from types import SimpleNamespace

    from websockets.datastructures import Headers
    from websockets.exceptions import InvalidStatus
    from websockets.http11 import Response

    from src.workstation import ingestion, subscriptions
    from src.workstation.adapters.kraken import KrakenAdapter
    from src.workstation.recording import Recorder, RecorderLimits
    from src.workstation.subscriptions import RecorderBinding
    from tools.pr10_controlled import (
        PRIMARY,
        book_payload,
        encoded,
        metadata,
        trade_payload,
    )

    async def scenario():
        now = [1000.0]
        monkeypatch.setattr(
            ingestion,
            "time",
            SimpleNamespace(
                monotonic=lambda: now[0],
                monotonic_ns=time.monotonic_ns,
                time_ns=time.time_ns,
            ),
        )
        monkeypatch.setattr(
            subscriptions, "time", SimpleNamespace(monotonic=lambda: now[0])
        )

        class HttpOnlyBookAdapter(KrakenAdapter):
            def ws_endpoint(self, instrument, key):
                endpoint = super().ws_endpoint(instrument, key)
                # Only transport selection is injected. Metadata, decoding and
                # reducer identity remain reconstructible by the native adapter.
                return None if key.channel == "book" else endpoint

        adapter = HttpOnlyBookAdapter() if source == "http" else KrakenAdapter()
        catalog = AdapterCatalog()
        catalog.adapters[adapter.venue] = adapter
        catalog.instruments.apply_metadata(metadata(adapter))
        instrument = catalog.instruments.get(PRIMARY)
        key = SubscriptionKey.for_instrument(instrument, depth=25)
        peer_key = SubscriptionKey.for_instrument(instrument, channel="trades")
        reason = {
            403: "blocked",
            404: "unsupported",
            429: "rate_limited",
            503: "server_error",
        }[status]
        terminal = status in (403, 404)
        deadline = (1120 * 1_000_000_000, 120 * 1_000_000_000)
        wall_ns = 1_700_000_000_000_000_000
        ws_book = book_payload(instrument.native_symbol, 1, wall_ns, snapshot=True)
        ws_trade = trade_payload(instrument.native_symbol, 1, wall_ns)
        rest_book = encoded(
            {
                "error": [],
                "result": {
                    instrument.native_asset_id: {
                        "bids": [["60000", "2", 1_700_000_000]],
                        "asks": [["60001", "2", 1_700_000_000]],
                    }
                },
            }
        )
        received, peer_delivered, recovered = (
            asyncio.Event(),
            asyncio.Event(),
            asyncio.Event(),
        )
        handoff = asyncio.Event()
        policy_waits = asyncio.Queue()
        attempts, published_policy = [], []

        class PausedHandoffSupervisor(FeedSupervisor):
            held = False

            async def _ws_session(self):
                try:
                    await super()._ws_session()
                except FeedFault as exc:
                    if (
                        self.key == key
                        and source == "ws"
                        and not self.held
                        and exc.args == (reason,)
                        and isinstance(exc.__cause__, InvalidStatus)
                        and exc.__cause__.response.status_code == status
                        and self.provider_http_status == status
                        and self.retry_status(now[0]) == deadline
                    ):
                        self.held = True
                        received.set()
                        # The real receiving child has handled the response,
                        # but its owner cannot yet see the failed session.
                        await handoff.wait()
                    raise

            async def _snapshot(self, request, epoch):
                await super()._snapshot(request, epoch)
                if (
                    self.key == key
                    and source == "http"
                    and not self.held
                    and self._fault_reason == "snapshot:" + reason
                    and self.provider_http_status == status
                    and self.retry_status(now[0]) == deadline
                ):
                    self.held = True
                    received.set()
                    # REST fault publication already happened in this child.
                    await handoff.wait()

            async def _terminal(self, failure):
                if self.key == key:
                    policy_waits.put_nowait(("terminal", failure, None))
                return await super()._terminal(failure)

            async def _cooldown(self, delay):
                if self.key != key:
                    await super()._cooldown(delay)
                elif delay > 0 and not self._stop_requested:
                    release = asyncio.Event()
                    policy_waits.put_nowait(("cooldown", delay, release))
                    await release.wait()
                    now[0] += delay

        def factory(adapter, selected_instrument, selected_key, **kwargs):
            refused = False

            def response(transport):
                nonlocal refused
                assert transport == (source if selected_key == key else "ws")
                attempts.append((selected_key.channel, transport, now[0]))
                if selected_key == key and not refused:
                    refused = True
                    if transport == "ws":
                        raise InvalidStatus(
                            Response(
                                status,
                                "authored refusal",
                                Headers({"Retry-After": "120"}),
                            )
                        )
                    raise PublicTransportError(reason, status=status, retry_after=120)
                if selected_key == peer_key:
                    return ws_trade
                return ws_book if transport == "ws" else rest_book

            class ResponseSocket(FixtureSocket):
                async def __aenter__(self):
                    self.messages.append(response("ws"))
                    return await super().__aenter__()

                async def __anext__(self):
                    if self.messages:
                        return self.messages.pop(0)
                    await asyncio.Event().wait()
                    raise StopAsyncIteration

            async def fetch(request):
                assert selected_key == key
                assert request == adapter.snapshot_request(
                    selected_instrument, selected_key
                )
                return response("http")

            return PausedHandoffSupervisor(
                adapter,
                selected_instrument,
                selected_key,
                **kwargs,
                ws_connect=lambda *args, **options: ResponseSocket(),
                http_fetch=fetch,
            )

        registry = SubscriptionRegistry(
            catalog,
            supervisor_factory=factory,
            lock_path=tmp_path / "collector",
            config=SupervisorConfig(
                ws_failures_before_rest=1,
                ack_timeout=1000,
                snapshot_timeout=1000,
                silence_timeout=1000,
                valid_data_timeout=1000,
            ),
        )

        def observe(events, books):
            for event in events:
                if isinstance(event.payload, Trade):
                    peer_delivered.set()
                if (
                    isinstance(event.payload, Gap)
                    and event.payload.reason_code == "snapshot:" + reason
                ):
                    feed = registry._entries[key].supervisor
                    published_policy.append(
                        (
                            feed.provider_http_status,
                            feed._terminal_reason,
                            feed.retry_status(now[0]),
                        )
                    )
            if any(
                book.key == key and book.quality.integrity == "valid" for book in books
            ):
                recovered.set()

        unsubscribe = registry.subscribe_processed(observe)
        recorder = Recorder(
            tmp_path / "captures",
            session_id=registry.session_id,
            clock_id=registry.clock_id,
            config=registry.recording_config,
            limits=RecorderLimits(min_free_bytes=0),
            provenance="authored native Kraken refusal at recorder restart",
        )
        binding = None
        try:
            if restart == "detach":
                binding = await asyncio.wait_for(
                    RecorderBinding.start(registry, recorder, (key,)), 2
                )
            await registry.acquire("browser", key)
            await asyncio.wait_for(received.wait(), 1)
            feed = registry._entries[key].supervisor
            old_owner = registry._entries[key].task
            assert not old_owner.done() and feed.reconnects == 0
            assert feed.provider_http_status == status
            assert feed._terminal_reason == (reason if terminal else None)
            assert feed.retry_status(now[0]) == deadline
            assert policy_waits.empty()
            if source == "http":
                assert published_policy == [
                    (status, reason if terminal else None, deadline)
                ]

            # Same origin and instrument, but a separate channel must remain usable.
            await registry.acquire("unrelated", peer_key)
            await asyncio.wait_for(peer_delivered.wait(), 1)
            peer = registry._entries[peer_key].supervisor
            peer_epoch = peer.epoch
            assert peer.retry_status(now[0]) == (None, None)
            assert peer._terminal_reason is None
            assert peer._valid and peer.capture_complete

            if restart == "attach":
                binding = await asyncio.wait_for(
                    RecorderBinding.start(registry, recorder, (key,)), 2
                )
            else:
                await asyncio.wait_for(binding.stop(), 2)
                binding = None
            assert old_owner.cancelled()
            assert registry._entries[key].supervisor is feed
            kind, value, release = await asyncio.wait_for(policy_waits.get(), 1)
            assert attempts == [("book", source, 1000), ("trades", "ws", 1000)]
            assert peer.epoch == peer_epoch
            assert peer._terminal_reason is None
            assert peer.retry_status(now[0]) == (None, None)
            assert peer._valid and peer.capture_complete
            if terminal:
                assert kind == "terminal" and value == reason
                assert feed.lifecycle == reason
                assert not recovered.is_set()
            else:
                assert kind == "cooldown" and value == 120
                # No operation occurred during cancellation, restart, or the
                # owned wait. Only releasing its full deadline permits intake.
                assert now[0] == 1000
                release.set()
                await asyncio.wait_for(recovered.wait(), 1)
                assert attempts == [
                    ("book", source, 1000),
                    ("trades", "ws", 1000),
                    ("book", source, 1120),
                ]
                assert feed.book.quality.integrity == "valid"
                assert feed.book.quality.source_mode == (
                    "rest_snapshot" if source == "http" else "ws_delta"
                )
                assert feed.reconnects == 0
                assert peer.epoch == peer_epoch and peer._valid
            assert feed.capture_complete
        finally:
            if binding is not None:
                await asyncio.wait_for(binding.stop(), 2)
            unsubscribe()
            await asyncio.wait_for(registry.close(), 2)
            manifest = await asyncio.wait_for(recorder.finalize(), 2)
        assert manifest.complete, manifest.incomplete_reasons

    asyncio.run(scenario())
