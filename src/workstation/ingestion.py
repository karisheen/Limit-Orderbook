"""Single-owner asynchronous ingestion, independent of rendering and recording.

Callbacks are synchronous, nonblocking enqueue boundaries. Required event sinks
must raise SinkOverflow rather than discard events; recorder/raw sink failures
mark capture incomplete. Bounded small frames decode/reduce inline; other CPU
work is serialized off the asyncio loop, and cancellation joins that work before
releasing ownership.
"""

import asyncio
from collections import OrderedDict
from concurrent.futures import Executor
from contextvars import copy_context
from dataclasses import dataclass, replace
import random
import time
from typing import Callable, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from websockets.exceptions import InvalidStatus

from .adapters.base import (
    Adapter,
    DecodeResult,
    DecodedEvent,
    TransportRequest,
    validate_public_endpoint,
    wrap_decoded,
)
from .adapters.hyperliquid import HyperliquidBookReducer
from .book import Book, BookReducer, RecoveryRequest, Reduction
from .events import (
    BookUpdate,
    Control,
    EventEnvelope,
    Gap,
    RawFrame,
    SegmentId,
    SessionId,
    StreamId,
    SubscriptionKey,
    Trade,
)
from .instruments import Instrument
from .ownership import join_owned
from .precision import MAX_MARKET_DATA_BYTES
from .quality import SourceMode
from .transport import (
    PublicTransportError,
    PublicWebSocketConnect,
    fetch_public,
    retry_after_seconds,
)


# Bound inline work by input size AND retained reducer state. Small depth-capped
# books otherwise spend more time handing each frame to/from a worker than
# decoding it, allowing buffered native bursts to outrun their consumer.
# These are service bounds only: larger/deeper inputs still run in a worker.
_INLINE_FRAME_BYTES = 4096
_INLINE_BOOK_DEPTH = 50


class SinkOverflow(RuntimeError):
    """A required consumer could not retain its input; never an allowed drop."""


class FeedFault(RuntimeError):
    pass


def _failure_reason(exc: Exception) -> str:
    """Only typed protocol faults may supply bounded machine-readable reasons."""
    if isinstance(exc, (FeedFault, PublicTransportError)):
        reason = exc.args[0] if isinstance(exc, FeedFault) and exc.args else None
        if isinstance(exc, PublicTransportError):
            reason = exc.reason
        if (
            isinstance(reason, str)
            and 0 < len(reason) <= 480
            and all(c.isascii() and (c.isalnum() or c in "_:-.") for c in reason)
        ):
            return reason
        return "invalid_failure_reason"
    if isinstance(exc, SinkOverflow):
        return "sink_overflow"
    if isinstance(exc, OSError):
        return "network_error"
    return "unexpected_failure"


def _failure_detail(exc: Exception) -> str:
    try:
        detail = str(exc)
    except Exception:
        detail = "exception detail unavailable"
    return "".join(c if c.isprintable() else " " for c in detail[:4096])


@dataclass(frozen=True)
class SupervisorConfig:
    queue_count: int = 512
    queue_bytes: int = 64 * 1024 * 1024
    ack_timeout: float = 10
    snapshot_timeout: float = 20
    valid_data_timeout: float = 30
    silence_timeout: float = 30
    heartbeat_interval: float = 20
    poll_interval: float = 2
    ws_recovery_interval: float = 30
    backoff_base: float = 0.5
    backoff_max: float = 30
    circuit_failures: int = 6
    circuit_cooldown: float = 60
    ws_failures_before_rest: int = 2
    dedup_capacity: int = 50_000
    session_lifetime: float = 23 * 60 * 60
    stop_drain_timeout: float = 5

    def __post_init__(self):
        for name, value in vars(self).items():
            if (
                not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not 0 < value < float("inf")
            ):
                raise ValueError(f"invalid supervisor bound: {name}")
        for name in (
            "queue_count",
            "queue_bytes",
            "circuit_failures",
            "ws_failures_before_rest",
            "dedup_capacity",
        ):
            if type(getattr(self, name)) is not int:
                raise ValueError(f"{name} must be an integer")


class ReceiveBoundary:
    """Session-global ordinals, assigned synchronously before enqueue or decode."""

    def __init__(self, session_id: SessionId | None = None):
        self.session_id = session_id or SessionId(str(uuid4()))
        self.clock_id = str(uuid4())
        self.ordinal = 0

    def frame(
        self,
        stream_id: StreamId,
        connection_id: str,
        epoch: int,
        transport: str,
        endpoint: str,
        payload: bytes,
    ) -> RawFrame:
        self.ordinal += 1
        return RawFrame(
            self.session_id,
            stream_id,
            connection_id,
            epoch,
            self.clock_id,
            self.ordinal,
            time.time_ns(),
            time.monotonic_ns(),
            transport,
            endpoint,
            payload,
        )


@dataclass(frozen=True)
class ProcessingObservation:
    """Actual local stages for one source frame, all in the named clock origin."""

    clock_id: str
    ingest_ordinal: int
    receive_mono_ns: int
    queue_exit_mono_ns: int
    decode_start_mono_ns: int
    decode_end_mono_ns: int
    validation_end_mono_ns: int
    normalized_mono_ns: int
    publish_mono_ns: int


@dataclass
class FeedCallbacks:
    raw: Callable[[RawFrame], None] | None = None
    events: Callable[[tuple[EventEnvelope, ...]], None] | None = None
    book: Callable[[Book], None] | None = None
    diagnostic: Callable[[str], None] | None = None
    processed: Callable[[tuple[EventEnvelope, ...], Book | None], None] | None = None


def make_snapshot_reducer(
    adapter: Adapter,
    instrument: Instrument,
    key: SubscriptionKey,
    *,
    epoch: int = 0,
    segment_id: str = "initial",
    poll_interval: float | None = None,
) -> BookReducer:
    """Validate REST snapshots without claiming the adapter's WS continuity evidence."""
    prototype = adapter.new_reducer(instrument, key)
    reducer = BookReducer(
        instrument,
        key,
        capabilities=replace(
            prototype.capabilities,
            deltas=False,
            exact_event_flow=False,
            sequence_scope=None,
            checksum_scope=None,
        ),
        epoch=epoch,
        segment_id=segment_id,
        price_validator=prototype.price_validator,
        truncate_depth=prototype.truncate_depth,
        effective_depth=prototype.effective_depth,
        max_levels=prototype.max_levels,
        strategy_id=f"{prototype.strategy_id}:rest-snapshot-v1",
        adapter_revision=prototype.adapter_revision,
        config_hash=prototype.config_hash,
    )
    reducer.quality = replace(
        reducer.quality,
        coverage=replace(
            prototype.quality.coverage,
            expected_cadence_ns=(
                None if poll_interval is None else int(poll_interval * 1_000_000_000)
            ),
        ),
    )
    return reducer


def decode_frame(
    adapter: Adapter,
    instrument: Instrument,
    key: SubscriptionKey,
    frame: RawFrame,
    segment_id: SegmentId,
    source_mode: SourceMode,
) -> tuple[EventEnvelope, ...]:
    """The pure decode boundary shared by live ingestion and raw replay."""
    decoded = (
        DecodeResult(controls=(Control("heartbeat", "ws_pong"),))
        if frame.transport == "local" and frame.endpoint_id == "ws_pong"
        else adapter.decode(frame, instrument, key)
    )
    if decoded.error:
        raise FeedFault(f"decode:{decoded.error.code}")
    return wrap_decoded(frame, instrument, key, decoded, segment_id, source_mode)


def normalize_events(
    events: tuple[EventEnvelope, ...],
    accepted_events: tuple[EventEnvelope, ...],
    dedup: OrderedDict[tuple[str, str, str, str], None],
    dedup_capacity: int,
    *,
    recovery: RecoveryRequest | None = None,
    recorded_events: tuple[EventEnvelope, ...] | None = None,
) -> tuple[EventEnvelope, ...]:
    """Overlay checked evidence without losing rejected/staged source inputs."""
    normalized = []
    accepted = iter(accepted_events)
    accepted_event = next(accepted, None)
    if recorded_events is not None and len(recorded_events) != len(events):
        raise ValueError("recorded transaction length differs from source")
    for index, event in enumerate(events):
        if accepted_event is not None and accepted_event.order_key == event.order_key:
            admitted = True
            event = accepted_event
            accepted_event = next(accepted, None)
        else:
            admitted = False
        payload = event.payload
        if isinstance(payload, Trade):
            recorded = None if recorded_events is None else recorded_events[index]
            if (
                recorded is not None
                and isinstance(recorded.payload, Control)
                and recorded.payload.reason_code == "duplicate_trade"
            ):
                recorded_duplicate = True
                if recorded.payload.detail != payload.dedup_key[:4096]:
                    raise ValueError("recorded duplicate identity differs from source")
            else:
                recorded_duplicate = False
            if (
                event.key.venue == "coinbase"
                and event.key.api_family == "advanced-trade"
                and (not admitted or recovery is not None)
            ):
                # Rejections may retain original events in Reduction.events.
                # Keep native sequence/provenance, but never train trade dedup.
                # Older explicit duplicate exclusions remain replayable evidence.
                normalized.append(
                    replace(
                        event,
                        payload=Control(
                            "ack",
                            "duplicate_trade"
                            if recorded_duplicate
                            else "unaccepted_trade_sequence",
                            payload.dedup_key[:4096],
                        ),
                    )
                )
                continue
            identity = (
                event.key.venue,
                event.key.api_family,
                str(event.key.instrument_id),
                payload.dedup_key,
            )
            # Scoped captures cannot infer evictions caused by unrecorded
            # streams. Actual delivered exclusion annotations are evidence.
            duplicate = (
                recorded_duplicate if recorded is not None else identity in dedup
            )
            if duplicate:
                event = replace(
                    event,
                    payload=Control("ack", "duplicate_trade", payload.dedup_key[:4096]),
                )
            else:
                if recorded_events is not None:
                    dedup.pop(identity, None)
                dedup[identity] = None
                if len(dedup) > dedup_capacity:
                    dedup.popitem(last=False)
        normalized.append(event)
    return tuple(normalized)


async def _fetch_snapshot(request: TransportRequest) -> bytes:
    # The supervisor owns retries. Nested transport retries can be cancelled by
    # a bootstrap timeout before their Retry-After reaches the channel owner.
    return await fetch_public(request, attempts=1)


class FeedSupervisor:
    def __init__(
        self,
        adapter: Adapter,
        instrument: Instrument,
        key: SubscriptionKey,
        *,
        boundary: ReceiveBoundary | None = None,
        stream_id: StreamId | None = None,
        callbacks: FeedCallbacks | None = None,
        config: SupervisorConfig | None = None,
        ws_connect=PublicWebSocketConnect,
        http_fetch=_fetch_snapshot,
        trade_dedup: OrderedDict[tuple[str, str, str, str], None] | None = None,
        retry_deadlines: dict[tuple[SubscriptionKey, str, str], float] | None = None,
        display_book_executor: Executor | None = None,
    ):
        if (key.venue, key.api_family, key.instrument_id) != (
            instrument.venue,
            instrument.api_family,
            instrument.instrument_id,
        ):
            raise ValueError("subscription identity mismatch")
        self.adapter, self.instrument, self.key = adapter, instrument, key
        self.boundary = boundary or ReceiveBoundary()
        self.stream_id = stream_id or StreamId(str(uuid4()))
        self.callbacks = callbacks or FeedCallbacks()
        self.config = config or SupervisorConfig()
        self.ws_connect, self.http_fetch = ws_connect, http_fetch
        self._display_book_executor = display_book_executor
        self.epoch = 0
        self.segment_id = SegmentId(str(uuid4()))
        self.connection_id = str(uuid4())
        self.source_mode: SourceMode = "ws_snapshot"
        self.lifecycle = "starting"
        self.reason = "starting"
        self.reducer = adapter.new_reducer(instrument, key)
        self.book: Book | None = None
        self.capture_complete = True
        self.queue: asyncio.Queue[RawFrame] = asyncio.Queue(self.config.queue_count)
        self.queued_bytes = 0
        self.queue_highwater_count = 0
        self.queue_highwater_bytes = 0
        self.processed_frames = 0
        self.last_processing: ProcessingObservation | None = None
        self.last_receive_mono_ns: int | None = None
        self._fault = asyncio.Event()
        self._fault_reason = ""
        self._first_missing_ordinal: int | None = None
        self._last_missing_ordinal: int | None = None
        self._pending_ordinal: int | None = None
        self.diagnostic_detail = ""
        self._http_retry_until = 0.0
        self._ws_retry_until = 0.0
        # The registry shares only future deadlines across explicit readmissions.
        # Terminal refusal itself belongs to this still-admitted channel owner.
        self._retry_deadlines = {} if retry_deadlines is None else retry_deadlines
        self._terminal_reason: str | None = None
        self.provider_http_status: int | None = None
        self._dedup: OrderedDict[tuple[str, str, str, str], None] = (
            OrderedDict() if trade_dedup is None else trade_dedup
        )
        self.duplicate_trades = 0
        self.last_transport = 0.0
        self.last_valid = 0.0
        self._acked = False
        self._valid = False
        self.reconnects = 0
        self._running = False
        self._stop_requested = False
        self._stop_event = asyncio.Event()
        self._session_task: asyncio.Task | None = None
        self._stop_deadline = 0.0
        self._stop_finish_reason: str | None = None
        self.shutdown_slow = False
        self._producer_tasks: list[asyncio.Task] = []

    def _retry_scope(
        self, transport: str, endpoint: str
    ) -> tuple[SubscriptionKey, str, str]:
        return self.key, transport, urlsplit(endpoint).netloc

    def _refresh_retry_deadlines(self) -> None:
        ws = self.adapter.ws_endpoint(self.instrument, self.key)
        rest = self.adapter.snapshot_request(self.instrument, self.key)
        self._ws_retry_until = (
            self._retry_deadlines.get(self._retry_scope("ws", ws), 0.0)
            if ws is not None
            else 0.0
        )
        self._http_retry_until = (
            self._retry_deadlines.get(self._retry_scope("http", rest.endpoint_id), 0.0)
            if rest is not None
            else 0.0
        )

    def _record_retry(self, transport: str, endpoint: str, delay: float) -> None:
        if delay <= 0:
            return
        scope = self._retry_scope(transport, endpoint)
        deadline = max(self._retry_deadlines.get(scope, 0.0), time.monotonic() + delay)
        self._retry_deadlines[scope] = deadline
        if transport == "ws":
            self._ws_retry_until = deadline
        else:
            self._http_retry_until = deadline

    def _record_provider_failure(
        self,
        exc: InvalidStatus | PublicTransportError,
        transport: Literal["ws", "http"],
        endpoint: str,
    ) -> str:
        """Latch provider policy in the receiving child, before yielding ownership."""
        status = (
            exc.response.status_code if isinstance(exc, InvalidStatus) else exc.status
        )
        self.provider_http_status = (
            status if type(status) is int and 100 <= status <= 599 else None
        )
        status = self.provider_http_status
        reason = _failure_reason(exc)
        if status in (401, 403, 451):
            reason = "blocked"
        elif status in (404, 410):
            reason = "unsupported"
        elif status == 429:
            reason = "rate_limited"
        elif status is not None and 500 <= status <= 599:
            reason = "server_error"
        if isinstance(exc, InvalidStatus):
            delay = max(
                (
                    retry_after_seconds(value)
                    for value in exc.response.headers.get_all("Retry-After")
                ),
                default=0,
            )
            self.diagnostic_detail = f"HTTP {status}"
        else:
            delay = exc.retry_after
            self.diagnostic_detail = _failure_detail(exc)
        if type(delay) in (int, float) and 0 < delay < float("inf"):
            self._record_retry(transport, endpoint, delay)
        if reason in ("blocked", "unsupported"):
            self._terminal_reason = reason
        return reason

    def retry_status(self, now: float) -> tuple[int | None, int | None]:
        deadline = max(self._ws_retry_until, self._http_retry_until)
        if deadline <= now:
            return None, None
        return int(deadline * 1_000_000_000), int((deadline - now) * 1_000_000_000)

    def request_stop(self) -> None:
        """Quiesce source intake before the owner is cancelled and joined.

        Already captured input remains required. The owner completes its active
        normalization and drains that bounded queue before publishing its boundary.
        """
        if not self._running or self._stop_requested:
            return
        self._stop_requested = True
        self._stop_event.set()
        if self._session_task is not None:
            self._session_task.cancel()
        self._stop_deadline = time.monotonic() + self.config.stop_drain_timeout
        self._stop_finish_reason = None
        self.shutdown_slow = False
        for task in self._producer_tasks:
            task.cancel()

    async def _drain_queued(self) -> None:
        while not self.queue.empty():
            if self._fault.is_set():
                raise FeedFault(self._fault_reason)
            frame = self.queue.get_nowait()
            self.queued_bytes -= len(frame.payload)
            await self._process(frame)

    async def _finish_required_input(self) -> str:
        """Finish capture while transport is open, before its close handshake."""
        if self._stop_finish_reason is not None:
            return self._stop_finish_reason
        reason = "owner_stopped"
        try:
            if self._stop_requested and not self._fault.is_set():
                remaining = self._stop_deadline - time.monotonic()
                if self._pending_ordinal is not None:
                    reason = "shutdown_pending_loss"
                    self.capture_complete = False
                elif not self.queue.empty():
                    if remaining <= 0:
                        reason = "shutdown_drain_timeout"
                        self.capture_complete = False
                    else:
                        try:
                            await asyncio.wait_for(self._drain_queued(), remaining)
                        except TimeoutError:
                            if (
                                self._pending_ordinal is not None
                                or not self.queue.empty()
                            ):
                                reason = "shutdown_drain_timeout"
                                self.capture_complete = False
                        except asyncio.CancelledError:
                            if (
                                self._pending_ordinal is not None
                                or not self.queue.empty()
                            ):
                                reason = "shutdown_drain_cancelled"
                                self.capture_complete = False
                            raise
                        except Exception as exc:
                            reason = _failure_reason(exc)
                            self.diagnostic_detail = _failure_detail(exc)
                            if (
                                self._pending_ordinal is not None
                                or not self.queue.empty()
                            ):
                                self.capture_complete = False
            elif self._fault.is_set():
                reason = self._fault_reason
        finally:
            self._stop_finish_reason = reason
        return reason

    async def _shutdown(self) -> None:
        """Publish one final boundary after required input and transport join."""
        reason = self._stop_finish_reason or "owner_stopped"
        try:
            reason = await self._finish_required_input()
        finally:
            self.shutdown_slow = (
                self._stop_requested and time.monotonic() >= self._stop_deadline
            )
            self._gap(self._stop_finish_reason or reason)
            self.lifecycle = "disconnected"
            self._running = False
            if self.shutdown_slow and self.capture_complete:
                self._diagnostic("shutdown_slow")
            self._stop_requested = False
            self._stop_deadline = 0.0
            self._stop_finish_reason = None

    def _diagnostic(self, reason: str) -> None:
        self.reason = reason
        if self.callbacks.diagnostic:
            try:
                self.callbacks.diagnostic(reason)
            except Exception as exc:
                # Diagnostics are observational, never a second owner-failure path.
                self.diagnostic_detail = _failure_detail(exc)

    def _emit_events(self, events: tuple[EventEnvelope, ...]) -> None:
        if self.callbacks.events and events:
            try:
                self.callbacks.events(events)
            except Exception as exc:
                self.capture_complete = False
                self.diagnostic_detail = _failure_detail(exc)
                for event in events:
                    self._record_loss(event.ingest_ordinal)
                raise FeedFault("event_sink_failed") from exc

    def _publish(self, book: Book | None) -> None:
        if book is None:
            return
        if not self.capture_complete:
            book = book._with_quality(replace(book.quality, capture_complete=False))
        self.book = book
        if self.callbacks.book:
            try:
                self.callbacks.book(book)
            except Exception as exc:
                self.diagnostic_detail = _failure_detail(exc)
                raise FeedFault("book_sink_failed") from exc

    def _deliver(
        self,
        events: tuple[EventEnvelope, ...],
        book: Book | None,
        *,
        process_start_ns: int | None = None,
        process_end_ns: int | None = None,
    ) -> int:
        """Publish one completed transaction to every consumer before propagating faults."""
        end_ns = time.monotonic_ns() if process_end_ns is None else process_end_ns
        published_ns = time.monotonic_ns()
        delivered = tuple(
            replace(
                event,
                process_start_mono_ns=(
                    event.process_start_mono_ns
                    if process_start_ns is None
                    else process_start_ns
                ),
                process_end_mono_ns=end_ns,
                publish_mono_ns=published_ns,
            )
            for event in events
        )
        failure: FeedFault | None = None
        try:
            self._emit_events(delivered)
        except FeedFault as exc:
            failure = exc
        try:
            self._publish(book)
        except FeedFault as exc:
            if failure is None:
                failure = exc
        if delivered and self.callbacks.processed:
            try:
                self.callbacks.processed(delivered, self.book)
            except Exception as exc:
                self.diagnostic_detail = _failure_detail(exc)
                if failure is None:
                    failure = FeedFault("processed_sink_failed")
        if failure is not None:
            self._set_fault(str(failure))
            raise failure
        return published_ns

    def _local(self, payload: Control | Gap) -> EventEnvelope:
        frame = self.boundary.frame(
            self.stream_id, self.connection_id, self.epoch, "local", "supervisor", b""
        )
        started_ns = time.monotonic_ns()
        event = wrap_decoded(
            frame,
            self.instrument,
            self.key,
            DecodeResult(events=(DecodedEvent(payload),)),
            self.segment_id,
            self.source_mode,
        )[0]
        return replace(event, process_start_mono_ns=started_ns)

    def _record_loss(self, ordinal: int) -> None:
        self.capture_complete = False
        if self._first_missing_ordinal is None:
            self._first_missing_ordinal = self._last_missing_ordinal = ordinal
        else:
            assert self._last_missing_ordinal is not None
            self._first_missing_ordinal = min(self._first_missing_ordinal, ordinal)
            self._last_missing_ordinal = max(self._last_missing_ordinal, ordinal)

    def _gap(self, reason: str) -> None:
        # Producers have been joined by the session before recovery. Every queued
        # frame discarded here is known lost normalization, not unknown history.
        while not self.queue.empty():
            self._record_loss(self.queue.get_nowait().ingest_ordinal)
        self.queued_bytes = 0
        if self._pending_ordinal is not None:
            self._record_loss(self._pending_ordinal)
            self._pending_ordinal = None
        if self._first_missing_ordinal is not None:
            self.capture_complete = False
        event = self._local(
            Gap(
                reason,
                first_missing_ordinal=self._first_missing_ordinal,
                last_missing_ordinal=self._last_missing_ordinal,
                capture_lost=not self.capture_complete,
                affected_streams=(self.stream_id,),
            )
        )
        self._first_missing_ordinal = self._last_missing_ordinal = None
        reduction = self.reducer.invalidate(event)
        self._valid = False
        self.lifecycle = "resynchronizing"
        # No failed callback may interrupt owner cleanup or the next recovery.
        try:
            self._deliver((event,), reduction.book)
        except FeedFault:
            pass
        self._diagnostic(reason)

    def _start_epoch(self, rest: bool) -> None:
        self.epoch += 1
        self.segment_id = SegmentId(str(uuid4()))
        self.connection_id = str(uuid4())
        capabilities = self.adapter.capabilities(self.instrument, self.key)
        self.source_mode = (
            "rest_snapshot"
            if rest
            else ("ws_delta" if capabilities.deltas else "ws_snapshot")
        )
        if rest:
            self.reducer = make_snapshot_reducer(
                self.adapter,
                self.instrument,
                self.key,
                epoch=self.epoch,
                segment_id=self.segment_id,
                poll_interval=self.config.poll_interval,
            )
        else:
            self.reducer = self.adapter.new_reducer(self.instrument, self.key)
            self.reducer.reset(self.epoch, self.segment_id)
        self.book = None
        self.reducer.quality = replace(
            self.reducer.quality, capture_complete=self.capture_complete
        )
        self.queue = asyncio.Queue(self.config.queue_count)
        self.queued_bytes = 0
        self._fault.clear()
        self._fault_reason = ""
        self.last_processing = None
        self.last_receive_mono_ns = None
        self.last_transport = self.last_valid = time.monotonic()
        self._acked = self._valid = False
        self.lifecycle = "waiting_snapshot"
        self._deliver(
            (
                self._local(
                    Control(
                        "source_change",
                        "rest_fallback" if rest else "ws_connect",
                        "capture_incomplete" if not self.capture_complete else "",
                    )
                ),
            ),
            None,
        )

    def _receive(
        self, payload: bytes, transport: str, endpoint: str, epoch: int
    ) -> None:
        if epoch != self.epoch or self._stop_requested:
            return
        frame = self.boundary.frame(
            self.stream_id, self.connection_id, epoch, transport, endpoint, payload
        )
        self.last_receive_mono_ns = frame.receive_mono_ns
        self.last_transport = time.monotonic()
        if self.callbacks.raw:
            try:
                self.callbacks.raw(frame)
            except Exception as exc:
                self.capture_complete = False
                self.diagnostic_detail = _failure_detail(exc)
                self._record_loss(frame.ingest_ordinal)
                self._set_fault("capture_overflow")
                return
        if self._fault.is_set():
            self._record_loss(frame.ingest_ordinal)
            return
        if (
            self.queue.full()
            or self.queued_bytes + len(payload) > self.config.queue_bytes
        ):
            self._record_loss(frame.ingest_ordinal)
            self._set_fault("required_queue_overflow")
            return
        self.queued_bytes += len(payload)
        self.queue.put_nowait(frame)
        self.queue_highwater_count = max(self.queue_highwater_count, self.queue.qsize())
        self.queue_highwater_bytes = max(self.queue_highwater_bytes, self.queued_bytes)

    def _set_fault(self, reason: str) -> None:
        if not self._fault.is_set():
            self._fault_reason = reason
            self._fault.set()
            self.lifecycle = "resynchronizing"
            invalid = self.book
            if invalid is not None:
                invalid = replace(
                    invalid,
                    quality=replace(
                        invalid.quality,
                        integrity="invalid",
                        lifecycle="resynchronizing",
                        continuous_since_ordinal=None,
                        reason_codes=(reason,),
                        capture_complete=self.capture_complete,
                    ),
                )
            # Publish operational loss immediately, without racing the reducer's
            # in-flight worker. Final cleanup still joins it and records the full
            # missing-ordinal range in a separate gap boundary.
            event = self._local(
                Gap(
                    reason,
                    capture_lost=not self.capture_complete,
                    affected_streams=(self.stream_id,),
                )
            )
            try:
                self._deliver((event,), invalid)
            except FeedFault:
                pass

    async def _reader(self, ws, endpoint: str, epoch: int) -> None:
        try:
            async for payload in ws:
                self._receive(
                    payload.encode("utf-8") if isinstance(payload, str) else payload,
                    "ws",
                    endpoint,
                    epoch,
                )
                if self._fault.is_set():
                    return
                # A buffered websocket receive may complete without suspending.
                # Give the consumer and completed decode workers a turn before
                # taking another frame; otherwise a finite socket burst can fill
                # the required queue while its consumer is runnable but starved.
                await asyncio.sleep(0)
            self._set_fault("ws_closed")
        except Exception as exc:
            self.diagnostic_detail = _failure_detail(exc)
            self._set_fault("ws_receive:" + _failure_reason(exc))

    async def _snapshot(self, request: TransportRequest, epoch: int) -> None:
        try:
            payload = await self.http_fetch(request)
            self._receive(payload, "rest", request.endpoint_id, epoch)
        except Exception as exc:
            if isinstance(exc, PublicTransportError):
                reason = self._record_provider_failure(exc, "http", request.endpoint_id)
            else:
                reason = _failure_reason(exc)
                self.diagnostic_detail = _failure_detail(exc)
            self._set_fault("snapshot:" + reason)

    async def _heartbeat(self, ws) -> None:
        body = {
            "hyperliquid": '{"method":"ping"}',
            "bybit": '{"op":"ping"}',
            "okx": "ping",
            "bitget": "ping",
        }.get(self.key.venue)
        protocol_ping = self.key.venue in ("binance-global", "deribit")
        if body is None and not protocol_ping:
            return
        while True:
            await asyncio.sleep(self.config.heartbeat_interval)
            try:
                if body is not None:
                    await ws.send(body)
                else:
                    pong = await ws.ping()
                    await asyncio.wait_for(pong, timeout=self.config.silence_timeout)
                    # Only an observed pong supplies evidence, not the timer or ping send.
                    # Queue it so the consumer remains the reducer's sole owner.
                    self._receive(b"", "local", "ws_pong", self.epoch)
            except Exception:
                self._set_fault("heartbeat_send_failed")
                return

    def _decode_reduce(
        self, frame: RawFrame
    ) -> tuple[tuple[EventEnvelope, ...], Reduction, tuple[int, int, int]]:
        started_ns = time.monotonic_ns()
        events = decode_frame(
            self.adapter,
            self.instrument,
            self.key,
            frame,
            self.segment_id,
            self.source_mode,
        )
        decoded_ns = time.monotonic_ns()
        reduction = self.reducer.apply(events)
        return events, reduction, (started_ns, decoded_ns, time.monotonic_ns())

    async def _process(self, frame: RawFrame) -> None:
        if frame.connection_epoch != self.epoch:
            self._diagnostic("obsolete_epoch")
            return
        self._pending_ordinal = frame.ingest_ordinal
        if self._fault.is_set():
            raise FeedFault(self._fault_reason)
        queue_exit_ns = time.monotonic_ns()
        inline = len(frame.payload) <= _INLINE_FRAME_BYTES and (
            self.key.channel == "trades"
            or (
                self.key.channel == "book"
                and type(self.reducer) is BookReducer
                and self.reducer.truncate_depth
                and self.reducer.effective_depth is not None
                and self.reducer.effective_depth <= _INLINE_BOOK_DEPTH
                and not self.reducer.buffered_events
                and (
                    self.reducer.book is None
                    or (
                        len(self.reducer.book.bids) <= _INLINE_BOOK_DEPTH
                        and len(self.reducer.book.asks) <= _INLINE_BOOK_DEPTH
                    )
                )
            )
        )
        interrupted = False
        if inline:
            events, reduction, stages = self._decode_reduce(frame)
        else:
            executor = None
            if (
                self._display_book_executor is not None
                and len(frame.payload) <= _INLINE_FRAME_BYTES
                and self.key.venue == "hyperliquid"
                and self.key.channel == "book"
                # HL rejects excess levels rather than truncating. Only this
                # exact reducer with bounded retained state uses the display
                # worker; ordinary ingestion and larger books remain unchanged.
                and type(self.reducer) is HyperliquidBookReducer
                and self.reducer.max_levels <= _INLINE_BOOK_DEPTH
                and self.reducer.effective_depth is not None
                and self.reducer.effective_depth <= _INLINE_BOOK_DEPTH
                and not self.reducer.buffered_events
                and (
                    self.reducer.book is None
                    or (
                        len(self.reducer.book.bids) <= _INLINE_BOOK_DEPTH
                        and len(self.reducer.book.asks) <= _INLINE_BOOK_DEPTH
                    )
                )
            ):
                executor = self._display_book_executor
            # Submit directly: a child Task around to_thread adds another ready
            # queue turn before dispatch and after completion for every frame.
            # Preserve to_thread's context propagation and keep the Future owned
            # through cancellation until the reducer has finished mutating.
            # Each serial consumer awaits its sole submission, bounding display
            # worker requests by the transport's admitted owners.
            work = asyncio.get_running_loop().run_in_executor(
                executor, copy_context().run, self._decode_reduce, frame
            )
            try:
                events, reduction, stages = await asyncio.shield(work)
            except asyncio.CancelledError:
                # Thread work cannot be forcibly stopped. Even repeated cancellation
                # must join it before releasing reducer ownership to another epoch.
                while not work.done():
                    try:
                        await asyncio.shield(work)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
                if not self._stop_requested or self._fault.is_set():
                    # Retrieve any decoder exception even when the output is lost.
                    if not work.cancelled():
                        work.exception()
                    raise
                events, reduction, stages = work.result()
                interrupted = True
        if self._fault.is_set():
            raise FeedFault(self._fault_reason)
        normalized = normalize_events(
            events,
            reduction.events,
            self._dedup,
            self.config.dedup_capacity,
            recovery=reduction.recovery,
        )
        accepted = iter(reduction.events)
        accepted_event = next(accepted, None)
        valid_other = False
        for event in normalized:
            payload = event.payload
            # Retained source inputs are not necessarily reducer-accepted evidence.
            # Merge by order, including reductions that release older staged input;
            # use the normalized payload so actual dedup annotations still veto.
            while (
                accepted_event is not None
                and accepted_event.order_key < event.order_key
            ):
                accepted_event = next(accepted, None)
            if (
                accepted_event is not None
                and accepted_event.order_key == event.order_key
            ):
                if (
                    self.key.channel != "book"
                    and not isinstance(payload, (Control, Gap))
                    and not (
                        isinstance(payload, Trade) and payload.is_subscription_history
                    )
                ):
                    valid_other = True
                accepted_event = next(accepted, None)
            if isinstance(payload, Control):
                if payload.kind == "rejection":
                    self.diagnostic_detail = payload.detail
                    self._set_fault(f"subscription_rejected:{payload.reason_code}")
                    raise FeedFault(self._fault_reason)
                if payload.kind == "ack" and payload.reason_code not in (
                    "duplicate_trade",
                    "unaccepted_trade_sequence",
                ):
                    self._acked = True
                if payload.reason_code == "duplicate_trade":
                    self.duplicate_trades += 1
        normalized_ns = time.monotonic_ns()
        # Source normalization is complete. Required sink failures record their
        # own loss; a later presentation failure is not abandoned raw input.
        self._pending_ordinal = None
        published_ns = self._deliver(
            normalized,
            reduction.book,
            process_start_ns=stages[0],
            process_end_ns=normalized_ns,
        )
        self.processed_frames += 1
        self.last_processing = ProcessingObservation(
            frame.clock_id,
            frame.ingest_ordinal,
            frame.receive_mono_ns,
            queue_exit_ns,
            *stages,
            normalized_ns,
            published_ns,
        )
        if reduction.recovery:
            self._set_fault(reduction.recovery.reason)
            raise FeedFault(reduction.recovery.reason)
        valid_book = (
            reduction.book is not None
            and reduction.book.quality.integrity == "valid"
            and any(isinstance(event.payload, BookUpdate) for event in reduction.events)
        )
        healthy_heartbeat = (
            self._valid
            and self.reducer.synchronized
            and reduction.book is not None
            and reduction.book.quality.integrity == "valid"
            and reduction.book.quality.source_mode == "ws_delta"
            and reduction.book.quality.capabilities.deltas
            and reduction.book.quality.capabilities.exact_event_flow
            and reduction.book.quality.continuous_since_ordinal is not None
            and any(
                isinstance(event.payload, Control) and event.payload.kind == "heartbeat"
                for event in reduction.events
            )
        )
        # A successfully established, event-driven trade subscription has no
        # promised inter-trade cadence. Pong evidence can keep its transport
        # operational; it never establishes fresh/complete analytical trade flow.
        quiet_trade_transport = (
            self._valid
            and self.key.channel == "trades"
            and any(
                isinstance(event.payload, Control) and event.payload.kind == "heartbeat"
                for event in reduction.events
            )
        )
        if valid_book or valid_other or healthy_heartbeat or quiet_trade_transport:
            self._valid = self._acked = True
            self.last_valid = time.monotonic()
            self.lifecycle = (
                "degraded" if self.source_mode == "rest_snapshot" else "live"
            )
        if interrupted:
            raise asyncio.CancelledError
        if inline:
            # A prefilled queue must not monopolize the loop or defer stop/fault
            # observation. Yield only after this atomic transaction is delivered.
            await asyncio.sleep(0)

    async def _consume(self, started: float, *, require_ack: bool) -> None:
        while True:
            if self._fault.is_set():
                raise FeedFault(self._fault_reason)
            now = time.monotonic()
            if (
                require_ack
                and not self._acked
                and now - started >= self.config.ack_timeout
            ):
                raise FeedFault("ack_timeout")
            if not self._valid and now - started >= self.config.snapshot_timeout:
                raise FeedFault("valid_snapshot_timeout")
            if now - self.last_transport >= self.config.silence_timeout:
                raise FeedFault("transport_silence")
            if self._valid and now - self.last_valid >= self.config.valid_data_timeout:
                raise FeedFault("valid_data_stalled")
            if now - started >= self.config.session_lifetime:
                raise FeedFault("planned_session_rotation")
            try:
                frame = self.queue.get_nowait()
            except asyncio.QueueEmpty:
                try:
                    async with asyncio.timeout(
                        min(
                            0.1,
                            self.config.ack_timeout,
                            self.config.snapshot_timeout,
                            self.config.silence_timeout,
                        )
                    ):
                        frame = await self.queue.get()
                except TimeoutError:
                    continue
            self.queued_bytes -= len(frame.payload)
            await self._process(frame)

    async def _ws_session(self) -> None:
        endpoint = self.adapter.ws_endpoint(self.instrument, self.key)
        if endpoint is None:
            raise FeedFault("ws_unsupported")
        try:
            validate_public_endpoint(endpoint, websocket=True)
        except ValueError as exc:
            raise FeedFault("invalid_ws_endpoint") from exc
        self._start_epoch(False)
        tasks: list[asyncio.Task] = []
        self._producer_tasks = tasks
        try:
            async with self.ws_connect(
                endpoint,
                max_size=MAX_MARKET_DATA_BYTES,
                max_queue=1,
                open_timeout=self.config.ack_timeout,
                ping_interval=self.config.heartbeat_interval,
                ping_timeout=self.config.silence_timeout,
                close_timeout=5,
            ) as ws:
                try:
                    # Preserve the adapter's exact endpoint and wire body.
                    tasks.append(
                        asyncio.create_task(self._reader(ws, endpoint, self.epoch))
                    )
                    requests = self.adapter.subscription_requests(
                        self.instrument, self.key
                    )
                    for request in requests:
                        if request.method != "WS" or request.endpoint_id != endpoint:
                            raise FeedFault("invalid_subscription_transport")
                        if request.body is not None:
                            await ws.send(request.body.decode("utf-8"))
                    tasks.append(asyncio.create_task(self._heartbeat(ws)))
                    if (
                        self.key.venue == "binance-global"
                        and self.instrument.market_type == "spot"
                        and self.key.channel == "book"
                        and self.adapter.capabilities(self.instrument, self.key).deltas
                    ):
                        snapshot = self.adapter.snapshot_request(
                            self.instrument, self.key
                        )
                        if snapshot is None:
                            raise FeedFault("bootstrap_snapshot_unavailable")
                        tasks.append(
                            asyncio.create_task(self._snapshot(snapshot, self.epoch))
                        )
                    await self._consume(time.monotonic(), require_ack=bool(requests))
                except Exception as exc:
                    # Invalidate before the socket close handshake can wait.
                    self._set_fault(_failure_reason(exc))
                    raise
                finally:
                    # Context exit may spend its entire close timeout waiting for
                    # the peer. Required capture work must finish BEFORE that
                    # handshake, not consume its budget waiting on socket close.
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    self._producer_tasks = []
                    if self._stop_requested:
                        await self._finish_required_input()
        except InvalidStatus as exc:
            reason = self._record_provider_failure(exc, "ws", endpoint)
            raise FeedFault(reason) from exc
        finally:
            # No producers exist when context entry fails. Otherwise the inner
            # finally already joined them before __aexit__ can await a close.
            self._producer_tasks = []

    async def _rest_session(self) -> None:
        request = self.adapter.snapshot_request(self.instrument, self.key)
        if request is None:
            raise FeedFault("rest_channel_unsupported")
        self._start_epoch(True)
        deadline = max(
            time.monotonic() + self.config.ws_recovery_interval, self._ws_retry_until
        )
        recover_ws = self.adapter.ws_endpoint(self.instrument, self.key) is not None
        while True:
            remaining = (
                deadline - time.monotonic()
                if recover_ws
                else self.config.snapshot_timeout
            )
            if remaining <= 0:
                self._gap("ws_recovery_probe")
                return
            try:
                await asyncio.wait_for(
                    self._snapshot(request, self.epoch),
                    timeout=min(self.config.snapshot_timeout, remaining),
                )
            except TimeoutError:
                if recover_ws and time.monotonic() >= deadline:
                    self._gap("ws_recovery_probe")
                    return
                raise FeedFault("rest_snapshot_timeout") from None
            if self._fault.is_set():
                raise FeedFault(self._fault_reason)
            frame = self.queue.get_nowait()
            self.queued_bytes -= len(frame.payload)
            await self._process(frame)
            if not self._valid:
                raise FeedFault("rest_no_valid_data")
            if recover_ws and time.monotonic() >= deadline:
                self._gap("ws_recovery_probe")
                return
            await self._cooldown(
                min(self.config.poll_interval, max(0, deadline - time.monotonic()))
                if recover_ws
                else self.config.poll_interval
            )

    async def _cooldown(self, delay: float) -> None:
        """Keep provider deadlines intact while allowing immediate owner release."""
        if delay <= 0 or self._stop_requested:
            return
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
        except TimeoutError:
            pass

    async def _terminal(self, reason: str) -> bool:
        code = reason.rsplit(":", 1)[-1]
        if code not in ("blocked", "unsupported", "rest_channel_unsupported"):
            return False
        self.lifecycle = "blocked" if code == "blocked" else "unsupported"
        self._terminal_reason = code
        if self.reason != code:
            self._diagnostic(code)
        # A denied admitted channel stays denied until its owner releases it.
        # Neither a timer nor a different transport grants new permission.
        await self._stop_event.wait()
        return True

    async def _session(self, *, rest: bool) -> None:
        task = asyncio.create_task(self._rest_session() if rest else self._ws_session())
        self._session_task = task
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            # Stop cancels the session directly; caller cancellation must also
            # stop it, but never cancel its already-running cleanup a second time.
            if not task.done() and not task.cancelling():
                task.cancel()
            await join_owned(asyncio.gather(task, return_exceptions=True))
            raise
        finally:
            self._session_task = None

    async def run(self) -> None:
        if self._running:
            raise RuntimeError("supervisor already running")
        self._running = True
        self._stop_event.clear()
        failures = 0
        try:
            self._refresh_retry_deadlines()
            while not self._stop_requested:
                if self._terminal_reason is not None:
                    await self._terminal(self._terminal_reason)
                    break
                pending = (
                    max(self._ws_retry_until, self._http_retry_until) - time.monotonic()
                )
                if pending > 0:
                    await self._cooldown(pending)
                if self._stop_requested:
                    break
                try:
                    ws_supported = (
                        self.adapter.ws_endpoint(self.instrument, self.key) is not None
                    )
                    await self._session(rest=not ws_supported)
                except asyncio.CancelledError:
                    owner = asyncio.current_task()
                    if (
                        self._stop_requested
                        and owner is not None
                        and not owner.cancelling()
                    ):
                        break
                    raise
                except Exception as exc:
                    failures = 1 if self._valid else failures + 1
                    reason = _failure_reason(exc)
                    if not isinstance(exc, FeedFault):
                        self.diagnostic_detail = _failure_detail(exc)
                    self._gap(reason)
                    if self._stop_requested or await self._terminal(reason):
                        break
                    self.reconnects += 1
                    if (
                        ws_supported
                        and failures >= self.config.ws_failures_before_rest
                        and self.adapter.snapshot_request(self.instrument, self.key)
                        is not None
                    ):
                        try:
                            # Delegated REST observation cannot bypass either
                            # transport's outstanding provider cooldown.
                            await self._cooldown(
                                max(self._http_retry_until, self._ws_retry_until)
                                - time.monotonic()
                            )
                            if self._stop_requested:
                                break
                            await self._session(rest=True)
                            failures = 0
                            continue
                        except asyncio.CancelledError:
                            owner = asyncio.current_task()
                            if (
                                self._stop_requested
                                and owner is not None
                                and not owner.cancelling()
                            ):
                                break
                            raise
                        except Exception as fallback_error:
                            fallback_reason = "rest:" + _failure_reason(fallback_error)
                            if not isinstance(fallback_error, FeedFault):
                                self.diagnostic_detail = _failure_detail(fallback_error)
                            self._gap(fallback_reason)
                            if self._stop_requested or await self._terminal(
                                fallback_reason
                            ):
                                break
                    if failures >= self.config.circuit_failures:
                        self.lifecycle = "disconnected"
                        self._diagnostic("circuit_open")
                        delay = self.config.circuit_cooldown
                        failures = 0
                    else:
                        delay = min(
                            self.config.backoff_max,
                            self.config.backoff_base * 2 ** min(failures - 1, 16),
                        ) * random.uniform(0.5, 1.5)
                    await self._cooldown(
                        max(
                            delay,
                            self._http_retry_until - time.monotonic(),
                            self._ws_retry_until - time.monotonic(),
                        )
                    )
        finally:
            await self._shutdown()
