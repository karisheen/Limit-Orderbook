"""Bounded synthetic ingress schedules; queue limits exclude one processing frame."""

import asyncio
from dataclasses import dataclass, field
from decimal import Decimal
import os
import threading

import pytest

from src.workstation.adapters.base import DecodedEvent, DecodeResult
from src.workstation.events import BookUpdate, Control, Gap, LevelChange
from src.workstation.ingestion import FeedCallbacks, SupervisorConfig
from test_workstation_ingestion import FixtureAdapter, supervisor


HORIZONS = range(1, 7) if os.environ.get("PHASE3_DEEP") == "1" else range(1, 4)
WAIT = 3


async def reached(event):
    await asyncio.wait_for(event.wait(), WAIT)


async def loop_barrier():
    """Run ready cancellation callbacks without a timer or polling loop."""
    event = asyncio.Event()
    asyncio.get_running_loop().call_soon(event.set)
    await reached(event)


class Socket:
    """The reader owns a real cancellable receive, but no external transport."""

    def __init__(self):
        self.inbox: asyncio.Queue[bytes] = asyncio.Queue()
        self.entered = asyncio.Event()
        self.reading = asyncio.Event()
        self.closed = False
        self.reader = None

    async def __aenter__(self):
        self.entered.set()
        return self

    async def __aexit__(self, *args):
        self.closed = True

    def __aiter__(self):
        return self

    async def __anext__(self):
        self.reader = asyncio.current_task()
        self.reading.set()
        return await self.inbox.get()

    async def send(self, body):
        assert body == '{"subscribe":true}'


class GatedAdapter(FixtureAdapter):
    def __init__(self):
        super().__init__(snapshot=False)
        self.loop = asyncio.get_running_loop()
        self.entered = asyncio.Event()
        self.release = threading.Event()
        self.exited = threading.Event()

    def decode(self, frame, instrument, key):
        if frame.payload == b"1":
            self.loop.call_soon_threadsafe(self.entered.set)
            try:
                if not self.release.wait(WAIT):
                    raise AssertionError("decode gate was not released")
            finally:
                self.exited.set()
        quantity = Decimal(frame.payload.decode().strip())
        return DecodeResult(
            events=(
                DecodedEvent(
                    BookUpdate(
                        "snapshot",
                        (
                            LevelChange("bid", Decimal("99"), quantity),
                            LevelChange("ask", Decimal("101"), quantity + 1),
                        ),
                    )
                ),
            )
        )


@dataclass
class InputLedger:
    """Expected admission and delivery use authored bytes, never adapter output."""

    count: int
    byte_limit: int
    next_ordinal: int = 1
    queued: list = field(default_factory=list)
    processing: tuple | None = None
    received: list = field(default_factory=list)
    retained: list = field(default_factory=list)
    delivered: list = field(default_factory=list)
    lost: list = field(default_factory=list)
    complete: bool = True
    fault: str = ""
    high_count: int = 0
    high_bytes: int = 0

    def local(self):
        self.next_ordinal += 1

    def offer(self, payload, *, raw_failure=False):
        item = (self.next_ordinal, payload)
        self.next_ordinal += 1
        self.received.append(item)
        if not raw_failure:
            self.retained.append(item)
        refused = (
            len(self.queued) == self.count
            or sum(len(p) for _, p in self.queued) + len(payload) > self.byte_limit
        )
        if raw_failure or refused:
            self.complete = False
            self.lost.append(item[0])
            self.fault = (
                "capture_overflow" if raw_failure else "required_queue_overflow"
            )
            self.local()  # Immediate out-of-band fault, before the worker joins.
        else:
            self.queued.append(item)
            self.high_count = max(self.high_count, len(self.queued))
            self.high_bytes = max(self.high_bytes, sum(len(p) for _, p in self.queued))

    def dispatch(self):
        assert self.processing is None
        self.processing = self.queued.pop(0)

    def finish(self, drain):
        remaining = ([self.processing] if self.processing else []) + self.queued
        if drain:
            self.delivered.extend(remaining)
        else:
            self.lost.extend(ordinal for ordinal, _ in remaining)
            self.complete = False
        self.processing = None
        self.queued.clear()
        self.local()  # Joined owner's loss/stop boundary.
        if self.fault:
            self.local()  # Fault recovery boundary is followed by final shutdown.

    def check(self, feed, raw, captured, events):
        assert [(f.ingest_ordinal, f.payload) for f in raw] == self.received, (
            "receive order"
        )
        assert [(f.ingest_ordinal, f.payload) for f in captured] == self.retained, (
            "raw retention"
        )
        assert [
            (f.ingest_ordinal, f.payload) for f in feed.queue._queue
        ] == self.queued, "queued frames"
        assert feed.queued_bytes == sum(len(p) for _, p in self.queued), "queued bytes"
        assert feed.queue.qsize() <= self.count
        assert feed.queued_bytes <= self.byte_limit
        assert feed.queue_highwater_count == self.high_count
        assert feed.queue_highwater_bytes == self.high_bytes
        assert feed._pending_ordinal == (
            self.processing[0] if self.processing else None
        )
        assert feed.capture_complete is self.complete, "capture completeness"
        actual = [e for e in events if isinstance(e.payload, BookUpdate)]
        assert feed.processed_frames == len(self.delivered), "completed frames"
        expected = [
            (ordinal, int(payload.strip())) for ordinal, payload in self.delivered
        ]
        assert [
            (e.ingest_ordinal, int(e.payload.changes[0].quantity)) for e in actual
        ] == expected, "ordered deliveries"
        by_ordinal = {f.ingest_ordinal: f for f in raw}
        for event, (_, quantity) in zip(actual, expected):
            assert event.event_index == 0
            assert [(c.side, c.price, c.quantity) for c in event.payload.changes] == [
                ("bid", Decimal("99"), Decimal(quantity)),
                ("ask", Decimal("101"), Decimal(quantity + 1)),
            ]
            assert event.raw_ref == by_ordinal[event.ingest_ordinal].ref()


async def exercise(horizon, bound, ending, *, charge_processing=False):
    # Each queued frame has a different byte size; the first processing frame
    # is deliberately outside BOTH ingress limits, unlike recorder admission.
    payloads = [str(n).encode() + b" " * (n - 1) for n in range(1, horizon + 2)]
    count = horizon if bound == "count" else horizon + 2
    byte_limit = sum(map(len, payloads[1:])) if bound == "bytes" else 100
    ledger = InputLedger(count, byte_limit)
    raw, captured, events = [], [], []
    delivery_plan = list(enumerate(payloads, start=2)) if ending == "stop" else []
    delivery_prefix = []
    observed = {p: asyncio.Event() for p in payloads + [b"8", b"9"]}
    delivered = asyncio.Event()
    fault_seen = asyncio.Event()
    adapter = GatedAdapter()
    sockets = [Socket(), Socket()]
    socket_iter = iter(sockets)

    def capture(frame):
        raw.append(frame)
        observed[frame.payload].set()
        if ending == "raw" and frame.payload == b"8":
            raise RuntimeError("synthetic required raw sink refusal")
        captured.append(frame)

    def publish(batch):
        events.extend(batch)
        for event in batch:
            if isinstance(event.payload, BookUpdate):
                delivery_prefix.append(
                    (event.ingest_ordinal, int(event.payload.changes[0].quantity))
                )
                assert delivery_prefix == [
                    (ordinal, int(payload.strip()))
                    for ordinal, payload in delivery_plan[: len(delivery_prefix)]
                ], "delivery prefix"
                delivered.set()
        if any(isinstance(e.payload, Gap) for e in batch):
            fault_seen.set()

    def diagnostic(reason):
        # Stop at the real owner's recovery boundary, before any retry/backoff.
        if reason in ("capture_overflow", "required_queue_overflow"):
            feed.request_stop()

    feed = supervisor(
        adapter=adapter,
        callbacks=FeedCallbacks(
            raw=capture,
            events=publish,
            diagnostic=diagnostic,
        ),
        config=SupervisorConfig(queue_count=count, queue_bytes=byte_limit),
        ws_connect=lambda *args, **kwargs: next(socket_iter),
    )
    if charge_processing:
        original = feed._receive

        def receive(payload, transport, endpoint, epoch):
            # Test-only mutant: incorrectly apply recorder-style in-flight charge.
            extra = 1 if feed._pending_ordinal is not None else 0
            feed.queued_bytes += extra
            try:
                original(payload, transport, endpoint, epoch)
            finally:
                feed.queued_bytes -= extra

        feed._receive = receive

    owner = asyncio.create_task(feed.run())
    try:
        await reached(sockets[0].reading)
        ledger.local()  # source_change D1 / ordinal 1
        ledger.check(feed, raw, captured, events)
        sockets[0].inbox.put_nowait(payloads[0])
        ledger.offer(payloads[0])
        await reached(adapter.entered)
        ledger.dispatch()
        ledger.check(feed, raw, captured, events)
        for payload in payloads[1:]:
            ledger.offer(payload)
            sockets[0].inbox.put_nowait(payload)
            await reached(observed[payload])
            ledger.check(feed, raw, captured, events)
        assert not feed._fault.is_set(), (
            "processing frame must not consume queue capacity"
        )
        assert feed.queue.qsize() + 1 == horizon + 1
        if ending in ("overflow", "raw"):
            ledger.offer(b"8", raw_failure=ending == "raw")
            sockets[0].inbox.put_nowait(b"8")
            await reached(fault_seen)
            ledger.check(feed, raw, captured, events)
            assert feed._fault_reason == ledger.fault
            assert not owner.done() and not sockets[0].closed
            assert events[-1].payload.capture_lost
            assert events[-1].payload.first_missing_ordinal is None
        elif ending == "stop":
            feed.request_stop()
            before = len(raw)
            feed._receive(b"9", "ws", "fixture", feed.epoch)
            assert len(raw) == before  # intake is quiescent before joining
        else:
            owner.cancel()
            await loop_barrier()
            owner.cancel()
            await loop_barrier()
            assert not owner.done() and not sockets[0].closed
            assert not adapter.exited.is_set()
            ledger.check(feed, raw, captured, events)
        adapter.release.set()
        result = await asyncio.wait_for(
            asyncio.gather(owner, return_exceptions=True), WAIT
        )
        if ending == "cancel":
            assert isinstance(result[0], asyncio.CancelledError)
        else:
            assert result == [None]
        ledger.finish(ending == "stop")
        ledger.check(feed, raw, captured, events)
        assert adapter.exited.is_set()
        reader = sockets[0].reader
        assert reader is not None
        assert sockets[0].closed and reader.done()
        assert not feed._producer_tasks and feed._session_task is None
        assert feed.lifecycle == "disconnected" and not feed._running
        gaps = [e for e in events if isinstance(e.payload, Gap)]
        known = [e.payload for e in gaps if e.payload.first_missing_ordinal is not None]
        if ledger.lost:
            assert len(known) == 1
            assert (known[0].first_missing_ordinal, known[0].last_missing_ordinal) == (
                min(ledger.lost),
                max(ledger.lost),
            )
            assert known[0].affected_streams == (feed.stream_id,)
            assert known[0].capture_lost and known[0].continuity_lost
        else:
            assert not known and all(not e.payload.capture_lost for e in gaps)
        assert events[-1].ingest_ordinal == ledger.next_ordinal - 1

        # A genuine new connection recovers validity, never retroactive completeness.
        old_epoch, old_connection = feed.epoch, feed.connection_id
        delivered.clear()
        owner = asyncio.create_task(feed.run())
        await reached(sockets[1].reading)
        ledger.local()
        assert feed.epoch == old_epoch + 1 and feed.connection_id != old_connection
        assert isinstance(events[-1].payload, Control)
        assert events[-1].payload.kind == "source_change"
        book_before_delivery = feed.book
        assert book_before_delivery is None and not feed._fault.is_set()
        ledger.check(feed, raw, captured, events)
        before = len(raw)
        feed._receive(b"9", "ws", "fixture", old_epoch)
        assert len(raw) == before
        ledger.fault = ""
        ledger.offer(b"9")
        delivery_plan.append((ledger.next_ordinal - 1, b"9"))
        sockets[1].inbox.put_nowait(b"9")
        await reached(delivered)
        ledger.delivered.extend(ledger.queued)
        ledger.queued.clear()
        ledger.check(feed, raw, captured, events)
        book = feed.book
        assert book is not None
        assert book.quality.integrity == "valid"
        assert book.quality.capture_complete is ledger.complete
        assert book.bids[0].quantity == 9 and book.asks[0].quantity == 10
        assert book.connection_epoch == old_epoch + 1
        feed.request_stop()
        await asyncio.wait_for(owner, WAIT)
        ledger.local()
        ledger.check(feed, raw, captured, events)
        assert events[-1].ingest_ordinal == ledger.next_ordinal - 1
        reader = sockets[1].reader
        assert reader is not None
        assert sockets[1].closed and reader.done()
        assert not feed._producer_tasks and feed._session_task is None
    finally:
        adapter.release.set()
        if not owner.done():
            feed.request_stop()
            owner.cancel()
        await asyncio.wait_for(asyncio.gather(owner, return_exceptions=True), WAIT)


@pytest.mark.parametrize("horizon", HORIZONS)
@pytest.mark.parametrize("bound", ["count", "bytes"])
@pytest.mark.parametrize("ending", ["stop", "overflow", "raw", "cancel"])
def test_required_input_prefix_ledger(horizon, bound, ending):
    asyncio.run(exercise(horizon, bound, ending))


def test_processing_charge_mutant_rejects_legal_two_frame_prefix():
    with pytest.raises(AssertionError, match="queued frames"):
        asyncio.run(exercise(1, "bytes", "stop", charge_processing=True))
