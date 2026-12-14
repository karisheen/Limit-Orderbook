"""Authored native-schema inputs only; no sockets, captures or incident diagnosis."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import replace
from decimal import Decimal, localcontext
import json
import threading

import pytest

from src.workstation.adapters.hyperliquid import (
    HyperliquidAdapter,
    HyperliquidBookReducer,
    validate_price,
)
from src.workstation.events import BookUpdate, Gap, SubscriptionKey, Trade
from src.workstation.ingestion import (
    FeedCallbacks,
    FeedFault,
    FeedSupervisor,
    SinkOverflow,
    decode_frame,
)
from src.workstation.quality import ClockReading, evaluate
from src.workstation.quote_protocol import QuoteProtocol


_STAMP = 1_700_000_000_000
_SECOND = 1_000_000_000


def _encode(message):
    return json.dumps(message, separators=(",", ":")).encode("ascii")


def _snapshot(*, stamp=_STAMP, depth=20):
    return _encode(
        {
            "channel": "l2Book",
            "data": {
                "coin": "BTC",
                "time": stamp,
                "levels": [
                    [
                        {"px": f"{60000 - level}.0", "sz": "0.12345", "n": 1}
                        for level in range(depth)
                    ],
                    [
                        {"px": f"{60100 + level}.0", "sz": "0.23456", "n": 2}
                        for level in range(depth)
                    ],
                ],
            },
        }
    )


@pytest.fixture
def display_book_executor():
    # The display owner, not FeedSupervisor, owns and joins its private worker.
    with ThreadPoolExecutor(max_workers=1) as executor:
        yield executor


def _feed(*, display_book_executor, callbacks=None, fast=False):
    adapter = HyperliquidAdapter()
    (instrument,) = adapter.parse_metadata(
        {
            "collateralToken": 0,
            "universe": [{"name": "BTC", "szDecimals": 5}],
        },
        {
            "tokens": [
                {"name": "USDC", "index": 0, "tokenId": "0x01", "szDecimals": 8}
            ],
            "universe": [],
        },
        fetch_wall_ns=1,
        payload_hash="authored-hyperliquid-freshness",
    ).instruments
    instrument = replace(instrument, data_access="available")
    key = SubscriptionKey.for_instrument(
        instrument, aggregation=(("fast", "true"),) if fast else ()
    )
    feed = FeedSupervisor(
        adapter,
        instrument,
        key,
        callbacks=callbacks,
        display_book_executor=display_book_executor,
    )
    feed._start_epoch(False)
    return feed


def _frame(feed, payload, mono_ns):
    # Keep the real owner's identities and ordinals, but advance a synthetic
    # receive clock without sleeping or altering the asyncio scheduler's clock.
    frame = feed.boundary.frame(
        feed.stream_id, feed.connection_id, feed.epoch, "ws", "authored", payload
    )
    return replace(frame, receive_mono_ns=mono_ns, receive_wall_ns=10 * _SECOND)


def _eligibility(feed, now):
    return evaluate(
        feed.book,
        feed.instrument,
        "comparison",
        ClockReading(feed.boundary.clock_id, now),
    )


@asynccontextmanager
async def _occupied_workers():
    """Occupy every shared worker until explicit release, never a timed sleep."""
    loop = asyncio.get_running_loop()
    loop.set_default_executor(ThreadPoolExecutor(max_workers=2))
    release = threading.Event()
    entered = [asyncio.Event(), asyncio.Event()]

    def hold(started):
        loop.call_soon_threadsafe(started.set)
        release.wait()

    workers = [loop.run_in_executor(None, hold, started) for started in entered]
    try:
        await asyncio.wait_for(
            asyncio.gather(*(started.wait() for started in entered)), timeout=2
        )
        yield
    finally:
        release.set()
        await asyncio.gather(*workers)


def test_slow20_snapshots_publish_off_loop_with_shared_workers_occupied(
    monkeypatch, display_book_executor
):
    async def scenario():
        transactions = []
        feed = _feed(
            display_book_executor=display_book_executor,
            callbacks=FeedCallbacks(
                processed=lambda events, book: transactions.append((events, book))
            ),
        )
        transactions.clear()
        loop = asyncio.get_running_loop()
        owner = threading.get_ident()
        entered = asyncio.Event()
        release = threading.Event()
        decode_reduce = feed._decode_reduce

        def hold_decode_reduce(frame):
            # Assert before waiting so an inline regression cannot deadlock the loop.
            assert threading.get_ident() != owner
            loop.call_soon_threadsafe(entered.set)
            release.wait()
            return decode_reduce(frame)

        monkeypatch.setattr(feed, "_decode_reduce", hold_decode_reduce)

        async def publish():
            # Exact native quantities must survive the propagated caller context.
            with localcontext() as context:
                context.prec = 2
                for index in range(8):
                    payload = _snapshot(stamp=_STAMP + index)
                    assert len(payload) <= 4096
                    await feed._process(_frame(feed, payload, (index + 1) * _SECOND))

        producer = None
        try:
            async with _occupied_workers():
                producer = asyncio.create_task(publish())
                await asyncio.wait_for(entered.wait(), timeout=2)
                # The event loop remains responsive while decode/reduce is blocked
                # on the display worker and all shared workers remain occupied.
                assert not producer.done()
                assert not transactions
                assert feed.processed_frames == 0
                release.set()
                # A watchdog, not a performance threshold: shared workers stay
                # occupied throughout publication, even on a very slow host.
                await asyncio.wait_for(asyncio.shield(producer), timeout=2)
                assert feed.processed_frames == 8
                assert len(transactions) == 8
                for index, (events, book) in enumerate(transactions):
                    (event,) = events
                    assert isinstance(event.payload, BookUpdate)
                    assert event.exchange_event_wall_ns == (_STAMP + index) * 1_000_000
                    assert event.receive_mono_ns == (index + 1) * _SECOND
                    assert book.asof == event.ref()
                    assert len(book.bids) == len(book.asks) == 20
                    assert str(book.bids[0].price) == "60000.0"
                    assert book.bids[-1].price == Decimal("59981.0")
                    assert book.asks[-1].price == Decimal("60119.0")
                    assert all(
                        level.quantity == Decimal("0.12345") for level in book.bids
                    )
                    assert all(
                        level.quantity == Decimal("0.23456") for level in book.asks
                    )
                    assert book.quality.integrity == "valid"
                    assert book.quality.coverage.subscribed_depth == 20
                assert feed.capture_complete and not feed._fault.is_set()
                assert _eligibility(feed, 8 * _SECOND).eligible
        finally:
            release.set()
            if producer is not None:
                await asyncio.gather(producer, return_exceptions=True)

    asyncio.run(scenario())


def test_oversized_snapshot_waits_for_worker_and_publication_does_not_reset_age(
    monkeypatch, display_book_executor
):
    async def scenario():
        feed = _feed(display_book_executor=display_book_executor)
        await feed._process(_frame(feed, _snapshot(), _SECOND))
        original = feed.book
        loop = asyncio.get_running_loop()
        submitted = asyncio.Event()
        dispatch = loop.run_in_executor

        def observe_dispatch(*args):
            work = dispatch(*args)
            submitted.set()
            return work

        pending = None
        try:
            async with _occupied_workers():
                monkeypatch.setattr(loop, "run_in_executor", observe_dispatch)
                payload = _snapshot(stamp=_STAMP + 1)
                payload += b" " * (4097 - len(payload))
                frame = _frame(feed, payload, 2 * _SECOND)
                pending = asyncio.create_task(feed._process(frame))
                await asyncio.wait_for(submitted.wait(), timeout=2)
                assert not pending.done()
                assert feed.book is original
                assert feed._pending_ordinal == frame.ingest_ordinal
                assert _eligibility(feed, 6 * _SECOND).eligible
                assert _eligibility(feed, 6 * _SECOND + 1).reasons == ("stale",)
            await pending
            # Processing an old receipt later cannot make that receipt current.
            assert feed.book.asof.receive_mono_ns == 2 * _SECOND
            assert feed.book.quality.last_healthy_observation_mono_ns == 2 * _SECOND
            assert feed.book.quality.last_book_change_mono_ns == _SECOND
            assert _eligibility(feed, 8 * _SECOND).reasons == ("stale",)
            assert feed.last_processing.ingest_ordinal == frame.ingest_ordinal
            assert feed.last_processing.receive_mono_ns == 2 * _SECOND
            assert feed.last_processing.decode_start_mono_ns >= (
                feed.last_processing.queue_exit_mono_ns
            )
        finally:
            if pending is not None:
                await asyncio.gather(pending, return_exceptions=True)

    asyncio.run(scenario())


def test_quiet_l2_ages_independently_of_trades_bbo_and_pongs(display_book_executor):
    async def scenario():
        feed = _feed(display_book_executor=display_book_executor)
        await feed._process(_frame(feed, _snapshot(), _SECOND))
        original = feed.book
        trade_events = []
        trades = FeedSupervisor(
            feed.adapter,
            feed.instrument,
            SubscriptionKey.for_instrument(feed.instrument, channel="trades"),
            boundary=feed.boundary,
            callbacks=FeedCallbacks(events=trade_events.extend),
        )
        trades._start_epoch(False)
        quotes = QuoteProtocol((feed.instrument,))
        for index, now in enumerate((2 * _SECOND, 6 * _SECOND + 1, 8 * _SECOND)):
            trade = _encode(
                {
                    "channel": "trades",
                    "data": [
                        {
                            "coin": "BTC",
                            "side": "B",
                            "px": "60000.0",
                            "sz": "0.12345",
                            "time": _STAMP + index,
                            "tid": index + 1,
                            "hash": "0x0",
                            "users": ["authored-buyer", "authored-seller"],
                        }
                    ],
                }
            )
            await trades._process(_frame(trades, trade, now))
            (quote,) = quotes.decode(
                _encode(
                    {
                        "channel": "bbo",
                        "data": {
                            "coin": "BTC",
                            "time": _STAMP + index,
                            "bbo": [
                                {"px": "60000.0", "sz": "0.12345", "n": 1},
                                {"px": "60100.0", "sz": "0.23456", "n": 2},
                            ],
                        },
                    }
                )
            )
            assert quote.lane == "touch" and quote.channel == "bbo"
            assert quote.exchange_ns == (_STAMP + index) * 1_000_000
            assert quote.values["bid"] == "60000.0"
            await feed._process(_frame(feed, b'{"channel":"pong"}', now))
            assert trades._valid and trades.lifecycle == "live"
            assert isinstance(trade_events[-1].payload, Trade)
            assert trade_events[-1].receive_mono_ns == now
            assert feed.book.bids is original.bids
            assert feed.book.asks is original.asks
            assert feed.book.asof == original.asof
            assert feed.book.revision == original.revision
            assert feed.book.quality.last_transport_mono_ns == now
            assert feed.book.quality.last_book_observation_mono_ns == _SECOND
            assert feed.book.quality.last_healthy_observation_mono_ns == _SECOND
            assert feed.book.quality.last_book_change_mono_ns == _SECOND
            assert _eligibility(feed, now).reasons == (
                () if now <= 6 * _SECOND else ("stale",)
            )
        # A new source observation can carry unchanged levels. Neither exchange
        # wall time nor receive wall time is the monotonic freshness origin.
        await feed._process(_frame(feed, _snapshot(stamp=_STAMP + 3), 9 * _SECOND))
        assert feed.book.asof.exchange_event_wall_ns == (_STAMP + 3) * 1_000_000
        assert feed.book.asof.receive_wall_ns == 10 * _SECOND
        assert feed.book.asof.receive_mono_ns == 9 * _SECOND
        assert feed.book.revision == original.revision + 1
        assert feed.book.bids == original.bids and feed.book.asks == original.asks
        assert feed.book.quality.last_book_change_mono_ns == _SECOND
        assert feed.book.quality.last_healthy_observation_mono_ns == 9 * _SECOND
        assert _eligibility(feed, 14 * _SECOND).eligible
        assert _eligibility(feed, 14 * _SECOND + 1).reasons == ("stale",)
        mismatch = evaluate(
            feed.book, feed.instrument, "comparison", ClockReading("other-clock", 1)
        )
        assert mismatch.reasons == ("clock_mismatch",)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "case,expected_display",
    [
        ("ordinary", False),
        ("slow20", True),
        ("fast5", True),
        ("byte_boundary", True),
        ("oversized", False),
        ("large_cap", False),
        ("large_depth", False),
        ("unbounded_depth", False),
        ("buffered", False),
        ("custom", False),
    ],
)
def test_hyperliquid_dispatch_bounds_and_context(
    monkeypatch, display_book_executor, case, expected_display
):
    marker = ContextVar("hyperliquid-dispatch-context")

    async def scenario():
        feed = _feed(
            display_book_executor=(
                None if case == "ordinary" else display_book_executor
            ),
            fast=case == "fast5",
        )
        if case == "large_cap":
            feed.reducer.max_levels = 51
        elif case == "large_depth":
            feed.reducer.effective_depth = 51
        elif case == "unbounded_depth":
            feed.reducer.effective_depth = None
        elif case == "buffered":
            feed.reducer.buffered_events = decode_frame(
                feed.adapter,
                feed.instrument,
                feed.key,
                _frame(feed, _snapshot(), _SECOND),
                feed.segment_id,
                feed.source_mode,
            )
        elif case == "custom":

            class CustomReducer(HyperliquidBookReducer):
                pass

            feed.reducer = CustomReducer(
                feed.instrument,
                feed.key,
                capabilities=feed.adapter.capabilities(feed.instrument, feed.key),
                epoch=feed.epoch,
                segment_id=feed.segment_id,
                max_levels=20,
                effective_depth=20,
                price_validator=validate_price,
            )
        # Controls exercise dispatch even for nonstandard retained configurations,
        # without falsely claiming those configurations accept a slow20 snapshot.
        payload = b'{"channel":"pong"}'
        if case in ("byte_boundary", "oversized"):
            size = 4096 if case == "byte_boundary" else 4097
            payload += b" " * (size - len(payload))
        observed = []
        decode = feed.adapter.decode
        owner = threading.get_ident()

        def observe(frame, instrument, key):
            observed.append((threading.get_ident(), marker.get()))
            return decode(frame, instrument, key)

        submitted = []
        loop = asyncio.get_running_loop()
        dispatch = loop.run_in_executor

        def observe_dispatch(executor, *args):
            submitted.append(executor)
            return dispatch(executor, *args)

        monkeypatch.setattr(feed.adapter, "decode", observe)
        monkeypatch.setattr(loop, "run_in_executor", observe_dispatch)
        token = marker.set("owner-context")
        try:
            await feed._process(_frame(feed, payload, 2 * _SECOND))
        finally:
            marker.reset(token)
        assert len(observed) == 1
        assert observed[0][0] != owner
        assert observed[0][1] == "owner-context"
        assert submitted == [display_book_executor if expected_display else None]
        assert feed.processed_frames == 1
        assert not feed._fault.is_set()

    asyncio.run(scenario())


@pytest.mark.parametrize("oversized", [False, True], ids=["bounded", "oversized"])
def test_cancellation_joins_worker_before_recording_abandoned_input(
    monkeypatch, display_book_executor, oversized
):
    async def scenario():
        delivered = []
        feed = _feed(
            display_book_executor=display_book_executor,
            callbacks=FeedCallbacks(events=delivered.extend),
        )
        await feed._process(_frame(feed, _snapshot(), _SECOND))
        original = feed.book
        loop = asyncio.get_running_loop()
        owner = threading.get_ident()
        entered = asyncio.Event()
        release = threading.Event()
        finished = threading.Event()
        decode_reduce = feed._decode_reduce

        def hold_decode_reduce(frame):
            assert threading.get_ident() != owner
            loop.call_soon_threadsafe(entered.set)
            release.wait()
            try:
                return decode_reduce(frame)
            finally:
                finished.set()

        monkeypatch.setattr(feed, "_decode_reduce", hold_decode_reduce)
        pending = None
        try:
            payload = _snapshot(stamp=_STAMP + 1)
            if oversized:
                payload += b" " * (4097 - len(payload))
            frame = _frame(feed, payload, 2 * _SECOND)
            pending = asyncio.create_task(feed._process(frame))
            await asyncio.wait_for(entered.wait(), timeout=2)
            for _ in range(2):
                pending.cancel()
                await asyncio.sleep(0)
                assert not pending.done()
                assert not finished.is_set()
                assert feed.book is original
                assert feed._pending_ordinal == frame.ingest_ordinal
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await pending
            assert finished.is_set()
            assert feed.book is original
            assert feed.processed_frames == 1
            assert not any(
                isinstance(event.payload, BookUpdate)
                and event.ingest_ordinal == frame.ingest_ordinal
                for event in delivered
            )
            # Session cleanup can now safely invalidate the joined reducer and
            # account for the source frame whose normalization was abandoned.
            feed._gap("authored_cancelled")
            gap = delivered[-1].payload
            assert isinstance(gap, Gap)
            assert gap.first_missing_ordinal == frame.ingest_ordinal
            assert gap.last_missing_ordinal == frame.ingest_ordinal
            assert gap.capture_lost
            assert not feed.capture_complete
            assert feed._pending_ordinal is None
        finally:
            release.set()
            if pending is not None:
                await asyncio.gather(pending, return_exceptions=True)

    asyncio.run(scenario())


def test_display_required_sink_failure_retains_loss_and_invalidates_book(
    display_book_executor,
):
    async def scenario():
        delivered = []

        def reject_book(events):
            delivered.extend(events)
            if any(isinstance(event.payload, BookUpdate) for event in events):
                raise SinkOverflow("authored required sink full")

        feed = _feed(
            display_book_executor=display_book_executor,
            callbacks=FeedCallbacks(events=reject_book),
        )
        frame = _frame(feed, _snapshot(), _SECOND)
        with pytest.raises(FeedFault, match="event_sink_failed"):
            await feed._process(frame)
        assert not feed.capture_complete
        assert feed._first_missing_ordinal == frame.ingest_ordinal
        assert feed._last_missing_ordinal == frame.ingest_ordinal
        assert feed._fault.is_set()
        assert feed.book.quality.integrity == "invalid"
        assert not feed.book.quality.capture_complete
        assert feed.book.quality.reason_codes == ("event_sink_failed",)
        assert any(
            isinstance(event.payload, Gap) and event.payload.capture_lost
            for event in delivered
        )

    asyncio.run(scenario())
