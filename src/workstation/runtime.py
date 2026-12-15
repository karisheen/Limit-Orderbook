"""Bounded per-client analytical owners over one shared live registry.

Every replay reader, cursor and observer belongs to one dedicated worker thread.
The event loop owns lifecycle locks and pacing, never SQLite or heavy seek work.
"""

import asyncio
from collections import Counter, OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, nullcontext
from dataclasses import fields, is_dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from functools import lru_cache, partial
from hashlib import sha256
import json
import os
from pathlib import Path
from sys import getsizeof
import time
from tempfile import TemporaryDirectory
from typing import (
    AsyncIterator,
    Callable,
    Hashable,
    Iterable,
    ParamSpec,
    NotRequired,
    TypeAlias,
    TypeVar,
    TypedDict,
    TYPE_CHECKING,
    cast,
)
from uuid import uuid4

from .alerts import AlertEngine
from .analytics import AnalyticsEngine, AnalyticsSnapshot
from .book import Book
from .candles import CandleService, session_candles
from .context import ContextEngine
from .capture_service import CaptureService, is_synthetic_recording
from .demo import demo_source
from .demo_memory import MemoryReplaySource
from .events import ClientId, EventEnvelope, Gap, StreamId, SubscriptionKey
from .instruments import Instrument, native_order_constraints
from .journal import JournalStore
from .market_presentation import (
    AdmittedTradeHistory,
    live_market_snapshot,
    market_data,
)
from .market_readiness import MarketReadiness, market_readiness
from .navigation import Navigation
from .ownership import join_owned
from .paper import PaperEngine, PaperError, PaperStore
from .positioning import PositioningHistory, positioning_series
from .precision import DERIVED_DECIMAL_POLICY, canonical_decimal, decimal
from .quality import ClockReading, EligibilityPolicy, evaluate
from .recording import (
    RecordedBatch,
    RecordingError,
    RecordingReader,
    SessionManifest,
    StreamSpec,
)
from .replay import ReplayClock, ReplayPacer, ReplaySession, ReplaySource
from .subscriptions import SubscriptionLease, SubscriptionRegistry, SubscriptionStatus
from .transport import PublicTransportError
from .visuals import VisualHistory, grouped_ladder, proposal_risk
from .wire import dumps

if TYPE_CHECKING:
    from .display_profile import DisplayProfile


CaptureIdentity: TypeAlias = tuple[int, int, int, int, int, int]
LiveDelivery: TypeAlias = tuple[tuple[EventEnvelope, ...], tuple[Book, ...], int, int]
P = ParamSpec("P")
R = TypeVar("R")
FRAME_BOOK_LEVELS = 100
FRAME_PROFILE_LEVELS = 200
FRAME_DISPLAY_EVIDENCE = 100
LIVE_QUEUE_BYTES = 128 * 1024 * 1024
PEER_QUEUE_COUNT = 32
PEER_QUEUE_BYTES = 16 * 1024 * 1024
CATALOG_CACHE_BYTES = 64 * 1024 * 1024
CATALOG_CACHE_SCOPES = 8

# Exact native diagnostics only: syntactically code-like provider/exception text
# is still untrusted. These affect disclosure, never measured feed eligibility.
_DISPLAY_STATUS_REASONS = frozenset(
    {
        "",
        "none",
        "starting",
        "blocked",
        "unsupported",
        "rate_limited",
        "server_error",
        "network_error",
        "circuit_open",
        "ws_closed",
        "ws_unsupported",
        "ws_recovery_probe",
        "ack_timeout",
        "valid_snapshot_timeout",
        "transport_silence",
        "valid_data_stalled",
        "planned_session_rotation",
        "heartbeat_send_failed",
        "bootstrap_snapshot_unavailable",
        "rest_channel_unsupported",
        "rest_snapshot_timeout",
        "rest_no_valid_data",
        "rest_snapshot_fallback",
        "checksum_mismatch",
        "checksum_missing",
        "checksum_calculator_missing",
        "sequence_gap",
        "sequence_validator_missing",
        "snapshot_required",
        "subscription_depth_mismatch",
        "duplicate_snapshot_price",
        "invalid_snapshot_quantity",
        "book_capacity_exceeded",
        "empty_side",
        "crossed_or_locked",
        "invalid_book",
        "awaiting_protocol_sync",
        "wrong_subscription",
        "wrong_segment",
        "mixed_transaction",
        "unordered_transaction",
        "obsolete_epoch",
        "unannounced_epoch",
        "obsolete_ordinal",
        "unannounced_stream_change",
        "unannounced_source_change",
        "clock_regression",
        "capture_overflow",
        "required_queue_overflow",
        "sink_overflow",
        "event_sink_failed",
        "book_sink_failed",
        "processed_sink_failed",
        "invalid_failure_reason",
        "unexpected_failure",
        "invalid_ws_endpoint",
        "invalid_subscription_transport",
        "owner_stopped",
        "shutdown_slow",
        "shutdown_drain_timeout",
        "shutdown_drain_cancelled",
        "subscription_rejected",
        "venue_not_online",
        "hyperliquid_error",
        "server_shutdown",
        "subscription_rejected:subscription_rejected",
        "subscription_rejected:venue_not_online",
        "subscription_rejected:hyperliquid_error",
        "decode:invalid_message",
        "decode:invalid_kraken_message",
        "decode:invalid_coinbase_message",
        "decode:invalid_hyperliquid_message",
    }
    | {
        prefix + reason
        for prefix in ("ws_receive:", "snapshot:", "rest:", "rest:snapshot:")
        for reason in (
            "blocked",
            "unsupported",
            "rate_limited",
            "server_error",
            "network_error",
            "circuit_open",
            "unexpected_failure",
            "invalid_failure_reason",
        )
    }
)


class _LiveBookBudget:
    """Count immutable objects retained by queued AND in-flight deliveries.

    Reducer deltas share unchanged Levels and sometimes whole side tuples.
    Identities are safe here: admitted delivery references keep every counted
    object alive until release. Counters themselves do not retain market data.
    Fixed object charges cover bounded native Decimals and counter entries;
    dictionary allocation is charged separately, including unreclaimed slots.
    """

    def __init__(self) -> None:
        self.books: dict[int, int] = {}
        self.sides: dict[int, int] = {}
        self.levels: Counter[int] = Counter()
        self.bytes = 0

    def _tables_size(self) -> int:
        return getsizeof(self.books) + getsizeof(self.sides) + getsizeof(self.levels)

    def retain(self, books: tuple[Book, ...]) -> int:
        before = self._tables_size()
        added = 0
        for book in books:
            identity = id(book)
            count = self.books.get(identity, 0)
            self.books[identity] = count + 1
            if count:
                continue
            added += 4096
            for side in (book.bids, book.asks):
                identity = id(side)
                count = self.sides.get(identity, 0)
                self.sides[identity] = count + 1
                if count:
                    continue
                added += 256 + 8 * len(side)
                # Accumulate every occurrence in C without copying the side or
                # retaining market objects. Only new identities add a charge.
                prior_levels = len(self.levels)
                self.levels.update(map(id, side))
                added += 640 * (len(self.levels) - prior_levels)
        added += self._tables_size() - before
        self.bytes += added
        return added

    def release(self, books: tuple[Book, ...], *, compact: bool = False) -> int:
        before = self._tables_size()
        removed = 0
        # Bypass Counter's Python __delitem__/__missing__ hooks in this hot loop.
        # Missing/nonpositive references still fail the ownership invariant.
        levels = self.levels
        level_get = levels.get
        level_set = levels.__setitem__
        level_del = dict.__delitem__
        for book in books:
            identity = id(book)
            count = self.books[identity] - 1
            if count:
                self.books[identity] = count
                continue
            del self.books[identity]
            removed += 4096
            for side in (book.bids, book.asks):
                identity = id(side)
                count = self.sides[identity] - 1
                if count:
                    self.sides[identity] = count
                    continue
                del self.sides[identity]
                removed += 256 + 8 * len(side)
                for level in side:
                    identity = id(level)
                    count = level_get(identity, 0)
                    if count <= 0:
                        # Counter's missing-key zero must not hide an
                        # unbalanced release by creating a negative refcount.
                        raise KeyError(identity)
                    count -= 1
                    if count:
                        level_set(identity, count)
                    else:
                        level_del(levels, identity)
                        removed += 640
        for counts in (self.books, self.sides, self.levels):
            if not counts:
                counts.clear()
        if compact:
            # Rejected admissions must not leave their table growth behind.
            self.books = dict(self.books)
            self.sides = dict(self.sides)
            self.levels = Counter(self.levels)
        removed += before - self._tables_size()
        self.bytes -= removed
        return removed


class ClientTelemetry(TypedDict):
    queue_depth: int
    queue_highwater: int
    queue_highwater_bytes: int
    coalesced: int
    overflows: int
    ack_expired: int
    observer_duration_ms: float | None
    queue_wait_ms: float | None
    publish_to_ack_upper_bound_ms: float | None
    browser_receive_to_paint_ms: float | None


class SessionHealth(TypedDict):
    ready: bool
    reasons: list[str]


class SourceStatus(TypedDict):
    id: str
    mode: str
    label: str
    status: str
    synthetic: bool
    recording: bool
    duration_ns: str | None
    streams: int
    reasons: list[str]
    directory_state: NotRequired[str]
    display_only: NotRequired[bool]
    display_primary: NotRequired[str]
    perpfinder: NotRequired[bool]
    on_demand: NotRequired[bool]


@lru_cache(maxsize=128)
def _dto_field_names(kind):
    return tuple(field.name for field in fields(kind))


def dto(value):
    """Exact HTTP JSON; immutable provenance is converted once per call."""
    return _dto_value(value, {})


def _dto_value(value, memo):
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, Decimal):
        return canonical_decimal(value, policy=DERIVED_DECIMAL_POLICY)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return value
    if is_dataclass(value):
        identity = id(value)
        prior = memo.get(identity)
        if prior is not None:
            return prior
        result = {
            name: _dto_value(getattr(value, name), memo)
            for name in _dto_field_names(cast(Hashable, type(value)))
        }
        memo[identity] = result
        return result
    if isinstance(value, dict):
        return {str(key): _dto_value(item, memo) for key, item in value.items()}
    if isinstance(value, (tuple, list, set, frozenset)):
        return [_dto_value(item, memo) for item in value]
    raise TypeError(f"unsupported terminal DTO: {type(value).__name__}")


def _book_presentation(book: Book | None):
    if book is None:
        return None
    result = {
        field.name: dto(getattr(book, field.name))
        for field in fields(book)
        if field.name not in ("bids", "asks")
    }
    result["bids"] = dto(book.bids[:FRAME_BOOK_LEVELS])
    result["asks"] = dto(book.asks[:FRAME_BOOK_LEVELS])
    result["presentation"] = {
        "depth_limit": FRAME_BOOK_LEVELS,
        "bids_omitted": max(0, len(book.bids) - FRAME_BOOK_LEVELS),
        "asks_omitted": max(0, len(book.asks) - FRAME_BOOK_LEVELS),
    }
    return result


def _analytics_presentation(analytics: AnalyticsSnapshot | None):
    if analytics is None:
        return None
    result = {
        field.name: dto(getattr(analytics, field.name))
        for field in fields(analytics)
        if field.name not in ("profile", "display_evidence")
    }
    result["profile"] = dto(analytics.profile[:FRAME_PROFILE_LEVELS])
    result["display_evidence"] = dto(
        analytics.display_evidence[:FRAME_DISPLAY_EVIDENCE]
    )
    result["presentation"] = {
        "profile_limit": FRAME_PROFILE_LEVELS,
        "profile_omitted": max(0, len(analytics.profile) - FRAME_PROFILE_LEVELS),
        "evidence_limit": FRAME_DISPLAY_EVIDENCE,
        "evidence_omitted": max(
            0, len(analytics.display_evidence) - FRAME_DISPLAY_EVIDENCE
        ),
    }
    return result


def _input_clock(value):
    return (
        None
        if value is None
        else ClockReading(
            value.clock_id,
            int(value.mono_ns),
            None if value.wall_ns is None else int(value.wall_ns),
        )
    )


def _input_fees(value):
    from .costs import FeeSchedule

    if value.fee_bps is None:
        return FeeSchedule(asset_id=value.fee_asset_id)
    date = datetime.strptime(value.fee_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    with localcontext() as context:
        context.prec = 80
        return FeeSchedule(
            rate=decimal(value.fee_bps) / Decimal(10000),
            asset_id=value.fee_asset_id,
            provenance=value.fee_provenance,
            asof_wall_ns=int(date.timestamp()) * 1_000_000_000,
            assumed=True,
        )


def _input_fx(values):
    from .costs import FXRate

    return tuple(
        FXRate(
            item.base_asset_id,
            item.quote_asset_id,
            decimal(item.bid, positive=True),
            decimal(item.ask, positive=True),
            _input_clock(item.asof),
            item.source,
            None
            if item.conversion_fee_rate is None
            else decimal(item.conversion_fee_rate),
            item.assumed,
        )
        for item in values
    )


def _alert_summary(evaluation):
    detail_fields = (
        "references",
        "metric",
        "prints",
        "displayed",
        "pair",
        "trade_evidence",
        "book_evidence",
    )
    result = {
        field.name: dto(getattr(evaluation, field.name))
        for field in fields(evaluation)
        if field.name not in detail_fields
    }
    result["evidence_available"] = any(
        getattr(evaluation, name) for name in detail_fields
    )
    return result


def _paper_run_presentation(run):
    if run is None:
        return None
    result = {
        field.name: dto(getattr(run, field.name))
        for field in fields(run)
        if field.name != "instruments"
    }
    result["instrument_metadata"] = [
        {
            "instrument_id": str(item.instrument_id),
            "metadata_version": item.metadata_version,
        }
        for item in run.instruments
    ]
    return result


def _paper_presentation(snapshot, request):
    result = {
        field.name: dto(getattr(snapshot, field.name))
        for field in fields(snapshot)
        if field.name
        not in ("run", "orders", "fills", "funding_payments", "liquidations")
    }
    result["run"] = _paper_run_presentation(snapshot.run)
    result["orders"] = dto(snapshot.orders[-request.orders_limit :])
    fills = []
    for fill in snapshot.fills[-request.fills_limit :]:
        item = {
            field.name: dto(getattr(fill, field.name))
            for field in fields(fill)
            if field.name != "consumed_levels"
        }
        item["consumed_levels"] = dto(fill.consumed_levels[:20])
        item["consumed_levels_omitted"] = max(0, len(fill.consumed_levels) - 20)
        fills.append(item)
    result["fills"] = fills
    result["presentation"] = {
        "orders_limit": request.orders_limit,
        "orders_total": len(snapshot.orders),
        "orders_omitted": max(0, len(snapshot.orders) - request.orders_limit),
        "fills_limit": request.fills_limit,
        "fills_total": len(snapshot.fills),
        "fills_omitted": max(0, len(snapshot.fills) - request.fills_limit),
        "fill_levels_limit": 20,
    }
    for name in ("funding_payments", "liquidations"):
        records = getattr(snapshot, name)
        limit = getattr(request, name + "_limit")
        result[name] = dto(records[-limit:])
        result["presentation"].update(
            {
                name + "_limit": limit,
                name + "_total": len(records),
                name + "_omitted": max(0, len(records) - limit),
            }
        )
    return result


class RuntimeFailure(Exception):
    def __init__(self, status: int, detail: str):
        self.status, self.detail = status, detail
        super().__init__(detail)


def capture_identity(path: Path) -> CaptureIdentity:
    """Pin both directory and manifest identity, including in-place rewrites."""
    directory, manifest = path.stat(), (path / "manifest.json").stat()
    return (
        directory.st_dev,
        directory.st_ino,
        manifest.st_dev,
        manifest.st_ino,
        manifest.st_size,
        manifest.st_mtime_ns,
    )


class ClientSession:
    def __init__(self, runtime: "TerminalRuntime", mode: str, source_id: str) -> None:
        self.runtime, self.mode, self.source_id = runtime, mode, source_id
        self.id = uuid4().hex
        self.generation = 1
        self.instrument_id: str | None = None
        self.key: SubscriptionKey | None = None
        self.status = "loading"
        self.error: str | None = None
        self.lock = asyncio.Lock()
        self.actions = asyncio.Lock()
        self.active_requests = 0
        self.active_work = 0
        self.health_evidence: tuple[
            Book | None, Instrument | None, ClockReading | None
        ] = (None, None, None)
        self.reader_identity: CaptureIdentity | None = None
        self.executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="terminal-" + self.id[:8]
        )
        self.replay: ReplaySession | None = None
        self._navigation: Navigation | None = None
        self.reader: RecordingReader | ReplaySource | None = None
        self.engine: AnalyticsEngine | None = None
        self.visuals: VisualHistory | None = None
        self.trade_history = AdmittedTradeHistory(())
        self.positioning = PositioningHistory((), self.trade_history)
        self.context: ContextEngine | None = None
        self.alerts: AlertEngine | None = None
        self.paper: PaperEngine | None = None
        self.paper_store: PaperStore | None = None
        self.journal: JournalStore | None = None
        self.source_identity = ""
        self.streams: tuple[StreamSpec, ...] = ()
        self.live_books: tuple[Book, ...] = ()
        self.live_clock = ReplayClock()
        self.delivery = 0
        self.history: deque[RecordedBatch] = deque()
        self.history_sizes: deque[int] = deque()
        self.history_bytes = 0
        self.history_floor = 1
        self.history_floor_event = -1
        self.play_task: asyncio.Task[None] | None = None
        self.live_task: asyncio.Task[None] | None = None
        self.live_queue: asyncio.Queue[LiveDelivery] = asyncio.Queue(maxsize=256)
        self.live_bytes = 0
        self.live_inflight = 0
        self.live_book_budget = _LiveBookBudget()
        self.live_loss: tuple[str, ClockReading | None] | None = None
        self.live_loss_task: asyncio.Task[None] | None = None
        self.live_keys: frozenset[SubscriptionKey] = frozenset()
        self.live_stream_ids: frozenset[StreamId] = frozenset()
        self.live_stream_keys: dict[StreamId, SubscriptionKey] = {}
        self.primary_keys: frozenset[SubscriptionKey] = frozenset()
        self.paper_keys: frozenset[SubscriptionKey] = frozenset()
        self.peers: dict[tuple[str, str], tuple[ClientId, tuple[StreamSpec, ...]]] = {}
        self.peer_failures: dict[SubscriptionKey, str] = {}
        self.peer_settled: set[SubscriptionKey] = set()
        self.peer_loss_frontiers: dict[SubscriptionKey, tuple[int, ClockReading]] = {}
        self.peer_departure: tuple[int, frozenset[SubscriptionKey]] | None = None
        self.live_admitted = 0
        self.live_processed = 0
        self.removing_stream_ids: frozenset[StreamId] = frozenset()
        self.peer_count = 0
        self.peer_bytes = 0
        self.peer_book_budget = _LiveBookBudget()
        self.readiness: list[MarketReadiness] = []
        self.live_counts: Counter[SubscriptionKey] = Counter()
        self.last_offered: dict[StreamId, int] = {}
        self.retired_frontiers: dict[StreamId, int] = {}
        self.readiness_statuses: dict[SubscriptionKey, SubscriptionStatus] = {}
        self.unsubscribe: Callable[[], None] | None = None
        self.socket_attached = False
        self.presentation_changed = asyncio.Event()
        self.closed = False
        self._close_task: asyncio.Task[None] | None = None
        self.last_access = time.monotonic()
        self.pending_acks: OrderedDict[str, int] = OrderedDict()
        self.pending_views: OrderedDict[str, tuple[int, int]] = OrderedDict()
        self.frame_sequence = 0
        self.last_presentation: tuple[tuple[int, str | None, str], int] | None = None
        self.completed_view: (
            tuple[
                int,
                str | None,
                str,
                str,
                tuple[dict | None, dict | None, dict | None, SessionHealth],
            ]
            | None
        ) = None
        self.telemetry: ClientTelemetry = {
            "queue_depth": 0,
            "queue_highwater": 0,
            "queue_highwater_bytes": 0,
            "coalesced": 0,
            "overflows": 0,
            "ack_expired": 0,
            "observer_duration_ms": None,
            "queue_wait_ms": None,
            "publish_to_ack_upper_bound_ms": None,
            "browser_receive_to_paint_ms": None,
        }

    @asynccontextmanager
    async def activity(self) -> AsyncIterator[None]:
        self.active_requests += 1
        try:
            yield
        finally:
            self.active_requests -= 1
            self.last_access = time.monotonic()

    def _owned_call(self, fn: Callable[[], R], closing: bool) -> R:
        if isinstance(self.reader, RecordingReader) and not closing:
            try:
                if capture_identity(self.reader.path) != self.reader_identity:
                    raise ValueError("managed capture identity changed")
            except (OSError, ValueError) as exc:
                raise RuntimeFailure(
                    503,
                    "managed capture unavailable"
                    if self.runtime.display is not None
                    else "managed capture unavailable: " + str(exc),
                ) from exc
        result = fn()
        if not closing and not (self.replay is not None and self.replay.failed):
            books = self.replay.books() if self.replay else self.live_books
            book = next((item for item in books if item.key == self.key), None)
            instrument = next(
                (spec.instrument for spec in self.streams if spec.key == self.key), None
            )
            now = self.replay.clock.reading if self.replay else self.live_clock.reading
            self.health_evidence = (book, instrument, now)
        return result

    async def work(self, fn: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
        # Join cancellation before releasing reader/observer ownership.
        self.active_work += 1
        try:
            future = asyncio.get_running_loop().run_in_executor(
                self.executor,
                self._owned_call,
                partial(fn, *args, **kwargs),
                fn == self._close_worker,
            )
            return await join_owned(future)
        except RuntimeFailure as exc:
            if exc.status == 503 and self.mode == "replay":
                self.status, self.error = "unavailable", exc.detail
                self.runtime.sources[self.source_id].update(
                    {"status": "unavailable", "reasons": [exc.detail]}
                )
            raise
        finally:
            self.active_work -= 1

    def _error_detail(self, fallback: str) -> str:
        if self.error is None:
            return fallback
        return "session unavailable" if self.runtime.display is not None else self.error

    def health(self) -> SessionHealth:
        """Read immutable completed-owner evidence; never publish or touch access."""
        reason = self.runtime._display_denial(self.mode, self.instrument_id)
        if reason is not None:
            return {"ready": False, "reasons": [reason]}
        if self.closed or self.status in ("loading", "seeking", "unavailable", "error"):
            return {"ready": False, "reasons": [self._error_detail(self.status)]}
        if self.replay is not None and self.replay.failed:
            return {"ready": False, "reasons": ["replay_failed"]}
        book, instrument, now = self.health_evidence
        if book is None or instrument is None or now is None:
            return {"ready": False, "reasons": ["no_validated_book"]}
        if self.mode == "live":
            now = ClockReading(now.clock_id, time.monotonic_ns(), time.time_ns())
        eligibility = evaluate(book, instrument, "display", now, EligibilityPolicy())
        return {"ready": eligibility.eligible, "reasons": list(eligibility.reasons)}

    def check(self, generation: str | None = None) -> None:
        self.last_access = time.monotonic()
        if self.closed:
            raise RuntimeFailure(404, "session closed")
        if generation is not None and str(self.generation) != generation:
            raise RuntimeFailure(409, "obsolete session generation")
        self.runtime._require_display_live(self.mode)
        if self.status in ("seeking", "loading"):
            raise RuntimeFailure(409, self.status)
        if self.status in ("unavailable", "error"):
            raise RuntimeFailure(503, self._error_detail(self.status))
        if self.replay is not None and self.replay.failed:
            raise RuntimeFailure(503, "failed replay requires explicit seek or reset")

    def check_candles(self, generation: str, source: str) -> None:
        self.runtime._require_display_live(self.mode, (self.instrument_id,))
        if source != "venue_ohlcv":
            self.check(generation)
            return
        # External ticker history needs a stable pin, not a healthy collector.
        self.last_access = time.monotonic()
        if self.closed:
            raise RuntimeFailure(404, "session closed")
        if str(self.generation) != generation:
            raise RuntimeFailure(409, "obsolete session generation")
        if self.status in ("seeking", "loading"):
            raise RuntimeFailure(409, self.status)
        if not self.source_identity:
            raise RuntimeFailure(409, "candle source unavailable")

    def _initialize_consumers(self) -> None:
        if self.engine is None or not self.source_identity:
            raise RuntimeError("consumer source and analytics must be initialized")
        self.context = ContextEngine(self.streams)
        self.alerts = AlertEngine(self.streams, self.engine)
        if self.runtime.display is not None:
            paper_path = journal_path = Path(":memory:")
        else:
            assert self.runtime.state_dir is not None
            paper_path = self.runtime.state_dir / "paper.sqlite3"
            journal_path = self.runtime.state_dir / "journal.sqlite3"
        self.paper_store = PaperStore(paper_path)
        self.journal = JournalStore(journal_path)
        self.paper = PaperEngine(self.streams, self.paper_store, self.source_identity)

    def _observers(
        self,
    ) -> tuple[
        VisualHistory,
        AdmittedTradeHistory,
        PositioningHistory,
        ContextEngine,
        AlertEngine,
        PaperEngine,
    ]:
        if (
            self.visuals is None
            or self.context is None
            or self.alerts is None
            or self.paper is None
        ):
            raise RuntimeError("session consumers have not been initialized")
        # Positioning projects through the trade history's clock of this delivery.
        return (
            self.visuals,
            self.trade_history,
            self.positioning,
            self.context,
            self.alerts,
            self.paper,
        )

    def _initialize_replay(
        self,
        source: Path | ReplaySource,
        expected_capture: tuple[SessionManifest, CaptureIdentity] | None = None,
        instrument_id: str | None = None,
    ) -> None:
        if isinstance(source, Path):
            try:
                self.reader = RecordingReader(source)
                self.reader_identity = capture_identity(source)
                if expected_capture != (self.reader.manifest, self.reader_identity):
                    raise ValueError(
                        "capture differs from its verified catalog identity"
                    )
            except Exception as exc:
                if isinstance(self.reader, RecordingReader):
                    self.reader.close()
                self.reader = None
                raise RuntimeFailure(
                    503,
                    "managed capture unavailable"
                    if self.runtime.display is not None
                    else "managed capture unavailable: " + str(exc),
                ) from exc
        else:
            self.reader = source
        streams = (
            self.reader.manifest.streams
            if isinstance(self.reader, RecordingReader)
            else self.reader.descriptor.streams
        )
        self.streams = streams
        self.engine = AnalyticsEngine(streams)
        self.trade_history = AdmittedTradeHistory(streams, self.engine)
        self.positioning = PositioningHistory(streams, self.trade_history)
        if isinstance(self.reader, RecordingReader):
            manifest_hash = sha256(
                (self.reader.path / "manifest.json").read_bytes()
            ).hexdigest()
            self.source_identity = (
                "recording:" + self.reader.manifest.session_id + ":" + manifest_hash
            )
        else:
            self.source_identity = (
                "demo:" + sha256(dumps(self.reader.descriptor)).hexdigest()
            )
        # Select before the first delivery. Bootstrapping an unselected observer
        # and seeking the same prefix a second time paid for every callback twice.
        if instrument_id is None:
            candidates = [spec for spec in streams if spec.key.channel == "book"]
            preferred = next(
                (
                    spec
                    for spec in candidates
                    if spec.instrument.venue == "coinbase"
                    and spec.instrument.base.ticker == "BTC"
                ),
                candidates[0],
            )
            instrument_id = str(preferred.instrument.instrument_id)
        self.choose(instrument_id)
        self.visuals = VisualHistory(
            self.engine, self.key, source_identity=self.source_identity
        )
        self._initialize_consumers()
        self.replay = ReplaySession(self.reader, observers=self._observers())
        self._navigation = Navigation(self)
        # Deliver the entire bootstrap and first scenario second, not a reduced
        # fixture. No data later than this cursor can enter analytics/history.
        first = None
        for _ in range(512):
            delay = self.replay.next_delay_ns()
            if delay is None:
                break
            if (
                first is not None
                and self.replay.clock.virtual_mono_ns - first >= 1_000_000_000
            ):
                break
            self.replay.step()
            if first is None:
                first = self.replay.clock.virtual_mono_ns
        self.status = "paused"

    def _retain_live_observation(self, keys: frozenset[SubscriptionKey]) -> None:
        # The old consumer is joined and its backlog retired. Settle its loss
        # fences before advancing Paper, then retire the generation's filters
        # before the new primary's queued bootstrap can start consuming.
        self._settle_peer_boundaries()
        self.peer_failures.clear()
        self.peer_settled.clear()
        self.peer_loss_frontiers.clear()
        departed = frozenset(spec.key for spec in self.streams if spec.key not in keys)
        if departed and self.paper is not None:
            self.paper.observation_gap(
                "observation_departure",
                affected_keys=departed,
                at=self.live_clock.reading,
            )
        if self.paper is not None and self.paper.frozen_reason is None:
            # Stop observing departed books at ownership cutover, not after the
            # asynchronous collector replacement has waited for network cleanup.
            # Retained subscriptions keep their existing causal book evidence.
            try:
                self.paper.replace_streams(
                    tuple(spec for spec in self.streams if spec.key in keys),
                    books=(),
                    now=self._command_now(),
                )
            except PaperError as error:
                if str(error) != "funding_catchup_limit":
                    raise
                self.paper.freeze(str(error))

    def _initialize_live(
        self,
        streams: tuple[StreamSpec, ...],
        instrument_id: str,
        baseline: tuple[Book, ...],
        clock_id: str,
    ) -> None:
        self.streams = streams
        self.choose(instrument_id)
        self.primary_keys = frozenset(
            spec.key
            for spec in streams
            if str(spec.instrument.instrument_id) == instrument_id
            and spec.key.channel in ("book", "trades")
        )
        self.paper_keys = self.primary_keys
        self.engine = AnalyticsEngine(streams)
        self.trade_history = AdmittedTradeHistory(streams, self.engine)
        self.positioning = PositioningHistory(streams, self.trade_history)
        self.live_books = baseline
        self.live_clock.observe_frontier(
            ClockReading(clock_id, time.monotonic_ns(), time.time_ns())
        )
        now = self.live_clock.reading
        assert now is not None
        if self.paper is None:
            # Establish the native source fence before constructing its observer.
            self.source_identity = (
                "live:" + sha256(dumps((clock_id, self.id))).hexdigest()
            )
        self.visuals = VisualHistory(
            self.engine, self.key, source_identity=self.source_identity
        )
        self.visuals.initialize_books(baseline)
        if self.paper is None:
            self._initialize_consumers()
            assert self.paper is not None
            self.paper.initialize_books(baseline, now)
        else:
            assert self.alerts is not None
            self.context = ContextEngine(streams)
            self.alerts.replace_streams(streams, self.engine)
            if self.paper.frozen_reason is None:
                try:
                    self.paper.replace_streams(streams, books=baseline, now=now)
                except PaperError as error:
                    if str(error) != "funding_catchup_limit":
                        raise
                    self.paper.freeze(str(error))
        self.history.clear()
        self.history_sizes.clear()
        self.history_bytes = 0
        self.history_floor = self.delivery + 1
        self.history_floor_event = -1

    def choose(self, instrument_id: str) -> None:
        books = [
            spec
            for spec in self.streams
            if spec.key.channel == "book"
            and str(spec.instrument.instrument_id) == instrument_id
        ]
        if len(books) != 1:
            raise RuntimeFailure(
                422, "instrument has no unique book reconstruction key"
            )
        if self.replay is not None:
            self._seek(self.replay.cursor.delivery_index, books[0].key)
        self.instrument_id = instrument_id
        self.key = books[0].key
        self.pending_views.clear()

    def _seek(self, target: int, selection: SubscriptionKey | None = None) -> None:
        key = selection or self.key
        assert self._navigation is not None and key is not None
        try:
            self._navigation.seek(self, key, target, selecting=selection is not None)
        except (RecordingError, OSError) as exc:
            self._navigation.clear()
            raise RuntimeFailure(
                503, "managed capture unavailable: " + str(exc)
            ) from exc

    def _replace_live_streams(
        self, streams: tuple[StreamSpec, ...], baseline: tuple[Book, ...] = ()
    ) -> None:
        """Change optional scope without resetting the primary observation period."""
        assert self.engine is not None and self.context is not None
        assert self.alerts is not None
        self._settle_peer_boundaries()
        self.streams = streams
        departed = self.paper_keys - {spec.key for spec in streams}
        if departed and self.paper is not None:
            self.paper.retire_observations(
                frozenset(departed),
                reason="observation_departure",
                at=self.live_clock.reading,
            )
            self.paper_keys -= departed
        self.engine.replace_streams(streams, baseline_books=baseline)
        self.trade_history.replace_streams(streams)
        self.positioning.replace_streams(streams)
        self.context.replace_streams(streams)
        self.alerts.replace_streams(streams, self.engine)
        keys = {spec.key for spec in streams if spec.key not in self.peer_failures}
        self.live_books = tuple(book for book in self.live_books if book.key in keys)
        if baseline:
            self._initialize_peer_books(baseline)

    def _settle_peer_boundaries(self) -> None:
        failed = {
            key
            for key in set(self.peer_failures) - self.peer_settled
            if self.peer_loss_frontiers[key][0] <= self.live_processed
        }
        if failed:
            for key in failed:
                reason = self.peer_failures[key]
                for observer in (
                    self.engine,
                    self.trade_history,
                    self.positioning,
                    self.context,
                ):
                    if observer is not None:
                        observer.invalidate_streams((key,), reason)
            self.live_books = tuple(
                book for book in self.live_books if book.key not in failed
            )
            if self.paper is not None:
                for key in failed:
                    self.paper.retire_observations(
                        frozenset((key,)),
                        reason="analytical_peer_loss",
                        at=self.peer_loss_frontiers[key][1],
                    )
                self.paper_keys -= failed
            self.peer_settled.update(failed)
        departure = self.peer_departure
        if departure is not None and departure[0] <= self.live_processed:
            if self.paper is not None:
                self.paper.retire_observations(
                    departure[1],
                    reason="observation_departure",
                    at=self.live_clock.reading,
                )
            self.paper_keys -= departure[1]
            self.peer_departure = None

    def _prepare_paper_command(self) -> None:
        self.runtime._require_writable()
        if self.mode != "live":
            return
        self._settle_peer_boundaries()
        if (
            set(self.peer_failures) - self.peer_settled
            or self.peer_departure is not None
            or (self.live_loss is not None and self.live_processed < self.live_admitted)
        ):
            raise RuntimeFailure(409, "paper observation prefix is pending")
        if self.live_loss is not None:
            self._freeze_live_loss(self.live_loss)

    def _readiness(
        self,
        books: tuple[Book, ...],
        now: ClockReading | None,
        *,
        statuses: dict[SubscriptionKey, SubscriptionStatus] | None = None,
    ) -> list[MarketReadiness]:
        statuses = self.readiness_statuses if statuses is None else statuses
        rows = market_readiness(
            self.instrument_id,
            self.streams,
            books,
            self.engine,
            now,
            status_by_key=statuses if self.mode == "live" else None,
        )
        redacted_reasons = (
            {
                status.reason
                for status in statuses.values()
                if status.reason not in _DISPLAY_STATUS_REASONS
            }
            if self.runtime.display is not None and self.mode == "live"
            else None
        )
        for row in rows:
            for channel, channel_row in (
                ("book", row["book"]),
                ("trades", row["trades"]),
            ):
                failures = [
                    reason
                    for key, reason in self.peer_failures.items()
                    if str(key.instrument_id) == row["instrument_id"]
                    and key.channel == channel
                ]
                if failures:
                    channel_row["state"] = "incomplete"
                    channel_row["eligible"] = False
                    channel_row["reasons"] = sorted(
                        set(channel_row["reasons"] + failures)
                    )
                if redacted_reasons and not redacted_reasons.isdisjoint(
                    channel_row["reasons"]
                ):
                    # Readiness state and eligibility above use the original
                    # evidence; only the outward diagnostic text is redacted.
                    channel_row["reasons"] = [
                        "feed_unavailable" if reason in redacted_reasons else reason
                        for reason in channel_row["reasons"]
                    ]
        return rows

    def _initialize_peer_books(self, books: tuple[Book, ...]) -> None:
        # A joined owned book is a current baseline, not reconstructed history.
        current = {book.key: book for book in self.live_books}
        current.update(
            (book.key, book) for book in books if book.key not in self.peer_failures
        )
        self.live_books = tuple(current.values())

    def _view(self, display_reason: str | None = None):
        if self.mode == "live":
            self._settle_peer_boundaries()
        books = self.replay.books() if self.replay is not None else self.live_books
        now = (
            self.replay.clock.reading
            if self.replay is not None
            else self.live_clock.reading
        )
        if self.mode == "live" and now is not None:
            now = ClockReading(now.clock_id, time.monotonic_ns(), time.time_ns())
        self.readiness = self._readiness(books, now)
        selected = (
            next((book for book in books if book.key == self.key), None)
            if display_reason is None
            else None
        )
        analytics = (
            self.engine.snapshot(self.instrument_id, now, key=self.key)
            if display_reason is None
            and self.engine is not None
            and now is not None
            and self.instrument_id
            else None
        )
        reasons = [display_reason or "no_validated_book"]
        ready = False
        if selected is not None and now is not None:
            instrument = next(
                spec.instrument for spec in self.streams if spec.key == self.key
            )
            eligibility = evaluate(
                selected, instrument, "display", now=now, policy=EligibilityPolicy()
            )
            ready, reasons = eligibility.eligible, list(eligibility.reasons)
        replay = None
        if self.replay is not None:
            total = self.replay.total_deliveries
            replay = {
                "cursor": dto(self.replay.cursor),
                "speed": str(self.replay.clock.speed),
                "status": self.status,
                "total_deliveries": str(total),
            }
        health: SessionHealth = {"ready": ready, "reasons": reasons}
        return (
            _book_presentation(selected),
            _analytics_presentation(analytics),
            replay,
            health,
        )

    async def frame(self):
        async with self.activity():
            return await self._frame()

    async def _frame(self):
        if self.replay is not None and self.replay.failed:
            self.status, self.error = "error", str(self.replay.failure)
            self.completed_view = None
        self.last_access = time.monotonic()
        presentation_status = None
        health: SessionHealth
        readiness = None
        display_reason = self.runtime._display_denial(self.mode)
        # Revocation is a presentation boundary, not a new analytics observation.
        # Keep the local session and ACK channel usable without evaluating its
        # retained book or reviving a completed presentation.
        if display_reason is not None:
            self.completed_view = None
            book, analytics, replay, health = (
                None,
                None,
                None,
                {"ready": False, "reasons": [display_reason]},
            )
        # Loading/seeking frames must not leak a partially recomputed observer.
        elif self.status in ("loading", "seeking", "unavailable", "error"):
            book, analytics, replay, health = (
                None,
                None,
                None,
                {"ready": False, "reasons": [self._error_detail(self.status)]},
            )
        else:
            try:
                await asyncio.wait_for(self.lock.acquire(), timeout=0.05)
            except TimeoutError:
                # A queued seek/query must not park WS liveness behind its work.
                presentation_status = (
                    self.status
                    if self.status in ("seeking", "unavailable", "error")
                    else "loading"
                )
                book, analytics, replay, health = (
                    None,
                    None,
                    None,
                    {"ready": False, "reasons": [self._error_detail("owner_busy")]},
                )
                cached = self.completed_view
                if (
                    self.status not in ("loading", "seeking", "unavailable", "error")
                    and cached is not None
                    and cached[:4]
                    == (
                        self.generation,
                        self.instrument_id,
                        self.source_id,
                        self.source_identity,
                    )
                ):
                    # One completed DTO, never a partially advancing observer.
                    # Retained evidence is diagnostic until ownership is free.
                    book, analytics, replay, _ = cached[4]
                    presentation_status = self.status
                    health = {
                        "ready": False,
                        "reasons": ["owner_busy", "last_completed_presentation"],
                    }
            else:
                try:
                    if self.closed:
                        raise RuntimeFailure(404, "session closed")
                    display_reason = self.runtime._display_denial(self.mode)
                    if display_reason is not None:
                        self.completed_view = None
                        book, analytics, replay, health = (
                            None,
                            None,
                            None,
                            {"ready": False, "reasons": [display_reason]},
                        )
                    elif self.status in ("loading", "seeking", "unavailable", "error"):
                        book, analytics, replay, health = (
                            None,
                            None,
                            None,
                            {
                                "ready": False,
                                "reasons": [self._error_detail(self.status)],
                            },
                        )
                    else:
                        view_identity = (
                            self.generation,
                            self.instrument_id,
                            self.source_id,
                            self.source_identity,
                        )
                        if self.mode == "live" and self.runtime.registry is not None:
                            self.readiness_statuses = {
                                status.key: status
                                for status in self.runtime.registry.snapshot()
                                if self.live_stream_keys.get(status.stream_id)
                                == status.key
                            }
                        display_reason = self.runtime._display_denial(
                            self.mode, self.instrument_id
                        )
                        book, analytics, replay, health = (
                            await self.work(self._view, display_reason)
                            if display_reason is not None
                            else await self.work(self._view)
                        )
                        readiness = self.readiness
                        if self.closed:
                            raise RuntimeFailure(404, "session closed")
                        if (
                            self.status
                            in ("loading", "seeking", "unavailable", "error")
                            or view_identity
                            != (
                                self.generation,
                                self.instrument_id,
                                self.source_id,
                                self.source_identity,
                            )
                            or self.replay is not None
                            and self.replay.failed
                        ):
                            self.completed_view = None
                            readiness = None
                            book, analytics, replay, health = (
                                None,
                                None,
                                None,
                                {
                                    "ready": False,
                                    "reasons": [self._error_detail(self.status)],
                                },
                            )
                        else:
                            self.completed_view = (
                                self.generation,
                                self.instrument_id,
                                self.source_id,
                                self.source_identity,
                                (book, analytics, replay, health),
                            )
                finally:
                    self.lock.release()
        display = self.runtime.display if self.mode == "live" else None
        monitor = display.monitor.snapshot(self.id) if display is not None else None
        budget = display.transport.status() if display is not None else None
        if display is not None:
            # Recheck after the owner await: a deadline or a provider denial can
            # arrive while a frame is being computed or a cached view is read.
            display_reason = self.runtime._display_denial(
                self.mode, self.instrument_id, budget=budget
            )
            if display_reason is not None:
                self.completed_view = None
                book = analytics = replay = None
                health = {"ready": False, "reasons": [display_reason]}
        self.frame_sequence += 1
        frame_id = str(self.frame_sequence)
        stamp = time.monotonic_ns()
        self.pending_acks[frame_id] = stamp
        while len(self.pending_acks) > 64:
            self.pending_acks.popitem(last=False)
            self.telemetry["ack_expired"] += 1
        if book is not None:
            identity = (self.generation, self.instrument_id, book["connection_epoch"])
            revision = int(book["revision"])
            if (
                self.last_presentation is not None
                and self.last_presentation[0] == identity
            ):
                self.telemetry["coalesced"] += max(
                    0, revision - self.last_presentation[1] - 1
                )
            self.last_presentation = (identity, revision)
        selected = next(
            (
                spec.instrument
                for spec in self.streams
                if str(spec.instrument.instrument_id) == self.instrument_id
                and spec.key.channel == "book"
            ),
            None,
        )
        if readiness is None:
            readiness = market_readiness(
                self.instrument_id, self.streams, (), None, None
            )
            for row in readiness:
                for channel_row in (row["book"], row["trades"]):
                    channel_row["state"] = "unavailable"
                    channel_row["eligible"] = False
                    channel_row["reasons"] = list(health["reasons"])
        if display is not None:
            for row in readiness:
                reason = self.runtime._display_denial(
                    self.mode, row["instrument_id"], budget=budget
                )
                if reason is not None:
                    for channel in ("book", "trades"):
                        row[channel] = {
                            "state": "unavailable",
                            "eligible": False,
                            "age_ns": None,
                            "last_observed_mono_ns": None,
                            "clock_id": None,
                            "reasons": [reason],
                        }
            assert monitor is not None
            for row in monitor["rows"]:
                reason = self.runtime._display_denial(
                    self.mode, row["instrument_id"], budget=budget
                )
                if reason is not None:
                    row.update(
                        state="unavailable", reason=reason, touch=None, context=None
                    )
        ingestion = []
        if self.mode == "live" and self.runtime.registry is not None:
            # Sample operational clocks on the loop, independently of the
            # analytical lock and its last completed view. Readiness still uses
            # its own causal cut; these counters never qualify retained depth.
            for status in self.runtime.registry.snapshot():
                if self.live_stream_keys.get(status.stream_id) != status.key:
                    continue
                if (
                    display is not None
                    and self.runtime._display_denial(
                        self.mode, str(status.key.instrument_id), budget=budget
                    )
                    is not None
                ):
                    continue
                item = dto(status)
                item["analytical_queue_depth"] = str(
                    self.live_counts.get(status.key, 0)
                )
                if (
                    display is not None
                    and item["reason"] not in _DISPLAY_STATUS_REASONS
                ):
                    item["reason"] = "feed_unavailable"
                ingestion.append(item)
        return {
            "version": "1",
            "type": "frame",
            "frame_id": frame_id,
            "session_id": self.id,
            "generation": str(self.generation),
            "status": presentation_status or self.status,
            "selection": {
                "instrument_id": self.instrument_id,
                "metadata_status": selected.metadata_status if selected else None,
                "metadata_version": selected.metadata_version if selected else None,
                "comparison_ids": sorted(
                    identity for scope, identity in self.peers if scope == "market"
                ),
                "context_ids": sorted(
                    identity for scope, identity in self.peers if scope == "context"
                ),
            },
            "source": self.runtime.source(self.source_id),
            "book": book,
            "analytics": analytics,
            "replay": replay,
            "health": health,
            "market_readiness": readiness,
            "telemetry": {
                **self.telemetry,
                "published_mono_ns": str(stamp),
                "ingestion": ingestion,
            },
            "error": self._error_detail("session unavailable")
            if self.error is not None
            else None,
            **(
                {
                    "monitor": monitor,
                    "budget": budget,
                }
                if self.runtime.display is not None and self.mode == "live"
                else {}
            ),
        }

    def ack(self, frame_id: str, browser_ms: float) -> None:
        stamp = self.pending_acks.pop(frame_id, None)
        if stamp is None:
            return
        self.telemetry["publish_to_ack_upper_bound_ms"] = (
            time.monotonic_ns() - stamp
        ) / 1_000_000
        self.telemetry["browser_receive_to_paint_ms"] = browser_ms

    async def stop_play(self) -> None:
        task, self.play_task = self.play_task, None
        try:
            if task is not None:
                task.cancel()
                await join_owned(asyncio.gather(task, return_exceptions=True))
            if self.replay is not None and not self.closed:
                await self.work(self.replay.pause)
        finally:
            if self.replay is not None and self.replay.failed:
                self.status, self.error = "error", str(self.replay.failure)
                self.completed_view = None
            elif self.status == "playing":
                self.status = "paused"

    async def _play(self) -> None:
        replay = self.replay
        if replay is None:
            raise RuntimeError("replay playback requires a replay session")
        loop = asyncio.get_running_loop()
        pacer = ReplayPacer(loop.time(), replay.clock.speed)
        try:
            while not self.closed and self.status == "playing":
                async with self.lock:
                    delay = await self.work(replay.next_delay_ns)
                if delay is None:
                    self.status = "ended"
                    break
                pacer.advance(delay)
                remaining = pacer.remaining(loop.time())
                if remaining:
                    await asyncio.sleep(remaining)
                async with self.lock:
                    started = time.monotonic_ns()
                    await self.work(replay.step)
                    self.telemetry["observer_duration_ms"] = (
                        time.monotonic_ns() - started
                    ) / 1_000_000
                await asyncio.sleep(0)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.status, self.error = (
                (
                    "unavailable"
                    if isinstance(exc, RuntimeFailure) and exc.status == 503
                    else "error"
                ),
                str(exc),
            )

    async def control(self, generation, action, count=1, speed="1", delivery_index="0"):
        if action in ("seek", "reset"):
            if self.closed or str(self.generation) != generation:
                raise RuntimeFailure(409, "obsolete session generation")
            if self.status in ("loading", "seeking"):
                raise RuntimeFailure(409, self.status)
        else:
            self.check(generation)
        if self.replay is None:
            raise RuntimeFailure(409, "live sources have no replay cursor")
        was_playing = self.status == "playing"
        if action == "seek":
            total = self.replay.total_deliveries
            if not 0 <= int(delivery_index) <= total:
                raise RuntimeFailure(422, "seek target beyond source deliveries")
        # Pacing is stopped before acquiring the owner lock (never deadlock a
        # playback task waiting for that same lock).
        await self.stop_play()
        async with self.lock:
            if self.closed or str(self.generation) != generation:
                raise RuntimeFailure(409, "obsolete session generation")
            if action not in ("seek", "reset"):
                self.check(generation)
            if action in ("seek", "reset"):
                self.status = "seeking"
                self.generation += 1
                self.pending_acks.clear()
                self.pending_views.clear()
                self.completed_view = None
                try:
                    await self.work(
                        self._seek,
                        0 if action == "reset" else int(delivery_index),
                    )
                except BaseException as exc:
                    self.status, self.error = (
                        (
                            "unavailable"
                            if isinstance(exc, RuntimeFailure) and exc.status == 503
                            else "error"
                        ),
                        str(exc),
                    )
                    raise
            elif action == "step":
                try:
                    await self.work(self.replay.step, count)
                except BaseException as exc:
                    self.status, self.error = (
                        "error",
                        str(exc) or "replay step cancelled",
                    )
                    self.completed_view = None
                    raise
            elif action == "speed":
                await self.work(self.replay.set_speed, decimal(speed, positive=True))
            self.status = "paused"
            self.error = None
            if action == "play" or action == "speed" and was_playing:
                self.status = "playing"
                self.play_task = asyncio.create_task(self._play())
        return await self.frame()

    def affected_keys(self, events: tuple[EventEnvelope, ...]) -> set[SubscriptionKey]:
        affected = {event.key for event in events}
        for event in events:
            if isinstance(event.payload, Gap):
                affected.update(
                    self.live_stream_keys[stream_id]
                    for stream_id in event.payload.affected_streams
                    if stream_id in self.live_stream_keys
                )
        return affected

    def offer(self, events: tuple[EventEnvelope, ...], books: tuple[Book, ...]) -> None:
        if self.closed or self.status in ("unavailable", "error") or not events:
            return
        selected = tuple(
            event
            for event in events
            if event.stream_id in self.live_stream_ids
            and event.key not in self.peer_failures
            and event.stream_id not in self.removing_stream_ids
        )
        if not selected:
            return
        self._enqueue_live(selected, books)

    def _enqueue_live(
        self, selected: tuple[EventEnvelope, ...], books: tuple[Book, ...]
    ) -> None:
        # Immutable batch + atomic post-reduction books from the registry only.
        affected = self.affected_keys(selected)
        changed_books = tuple(book for book in books if book.key in affected)
        # Admission is synchronous: failed reservations roll back before any
        # consumer can observe them. Shared native depth is retained, not copied
        # or discounted according to a guessed delta size.
        event_bytes = len(repr(selected))
        self.last_offered[selected[0].stream_id] = selected[0].ingest_ordinal
        peer = selected[0].key not in self.primary_keys
        peer_book_bytes = self.peer_book_budget.retain(changed_books) if peer else 0
        if peer and (
            self.peer_count >= PEER_QUEUE_COUNT
            or self.peer_bytes + event_bytes + peer_book_bytes > PEER_QUEUE_BYTES
            or self.live_queue.qsize() + self.live_inflight >= PEER_QUEUE_COUNT
            or self.live_bytes + event_bytes + peer_book_bytes > PEER_QUEUE_BYTES
        ):
            self.peer_bytes += peer_book_bytes - self.peer_book_budget.release(
                changed_books, compact=True
            )
            self.peer_loss_frontiers[selected[0].key] = (
                self.live_admitted,
                ClockReading(
                    selected[0].clock_id,
                    selected[0].receive_mono_ns,
                    selected[0].receive_wall_ns,
                ),
            )
            self.peer_failures[selected[0].key] = "analytical_queue_overflow"
            self.telemetry["overflows"] += 1
            return
        book_bytes = self.live_book_budget.retain(changed_books)
        size = event_bytes + book_bytes
        if (
            self.live_queue.qsize() + self.live_inflight >= self.live_queue.maxsize
            or self.live_bytes + size > LIVE_QUEUE_BYTES
        ):
            removed = self.live_book_budget.release(changed_books, compact=True)
            self.live_bytes += book_bytes - removed
            if peer:
                self.peer_bytes += peer_book_bytes - self.peer_book_budget.release(
                    changed_books, compact=True
                )
                self.peer_loss_frontiers[selected[0].key] = (
                    self.live_admitted,
                    ClockReading(
                        selected[0].clock_id,
                        selected[0].receive_mono_ns,
                        selected[0].receive_wall_ns,
                    ),
                )
                self.peer_failures[selected[0].key] = "analytical_queue_overflow"
                self.telemetry["overflows"] += 1
                return
            self.telemetry["overflows"] += 1
            self.status, self.error = (
                "unavailable",
                "analytical_queue_overflow: reselect to establish fresh history",
            )
            self.live_loss = (
                "analytical_queue_overflow",
                ClockReading(
                    selected[0].clock_id,
                    selected[0].receive_mono_ns,
                    selected[0].receive_wall_ns,
                ),
            )
            self.completed_view = None
            if self.live_queue.empty() and not self.live_inflight:
                self.live_loss_task = asyncio.create_task(
                    self._settle_empty_live_loss()
                )
            return
        self.live_bytes += size
        self.live_admitted += 1
        self.live_counts[selected[0].key] += 1
        if peer:
            self.peer_count += 1
            self.peer_bytes += event_bytes + peer_book_bytes
        self.telemetry["queue_highwater_bytes"] = max(
            self.telemetry["queue_highwater_bytes"], self.live_bytes
        )
        self.live_queue.put_nowait(
            (selected, changed_books, time.monotonic_ns(), event_bytes)
        )
        depth = self.live_queue.qsize() + self.live_inflight
        self.telemetry["queue_depth"] = depth
        self.telemetry["queue_highwater"] = max(
            self.telemetry["queue_highwater"], depth
        )

    def _apply_live(
        self,
        events: tuple[EventEnvelope, ...],
        books: tuple[Book, ...],
        event_bytes: int,
    ) -> None:
        if self.engine is None:
            raise RuntimeError("live observer has not been initialized")
        self.delivery += 1
        batch = RecordedBatch(self.delivery, events)
        self.live_clock.advance(events[0])
        affected = self.affected_keys(events)
        if books or any(key.channel == "book" for key in affected):
            current = {book.key: book for book in self.live_books}
            supplied = frozenset(book.key for book in books)
            for key in affected:
                if key.channel == "book" and key not in supplied:
                    current.pop(key, None)
            current.update((book.key, book) for book in books)
            self.live_books = tuple(current.values())
        observers: tuple[
            VisualHistory
            | AdmittedTradeHistory
            | PositioningHistory
            | ContextEngine
            | AlertEngine
            | PaperEngine,
            ...,
        ] = self._observers()
        if events[0].key not in self.primary_keys:
            # Paper consumes the complete native transaction even if an optional
            # analytical observer fails afterwards; loss fences its next input.
            observers = (observers[-1], *observers[:-1])
        for observer in observers:
            if isinstance(observer, PaperEngine):
                if observer.frozen_reason is not None:
                    continue
                try:
                    observer.on_batch(
                        batch
                        if events[0].key in self.paper_keys
                        else RecordedBatch(batch.delivery_index, ()),
                        self.live_books
                        if self.paper_keys == self.live_keys
                        else tuple(
                            book
                            for book in self.live_books
                            if book.key in self.paper_keys
                        ),
                        self.live_clock,
                    )
                except PaperError as error:
                    if str(error) != "funding_catchup_limit":
                        raise
                    observer.freeze(str(error))
            else:
                observer.on_batch(batch, self.live_books, self.live_clock)
        size = event_bytes
        while self.history and (
            len(self.history) >= 4096 or self.history_bytes + size > 8 * 1024 * 1024
        ):
            removed = self.history.popleft()
            self.history_floor = removed.delivery_index + 1
            self.history_floor_event = len(removed.events) - 1
            self.history_bytes -= self.history_sizes.popleft()
        if size <= 8 * 1024 * 1024:
            self.history.append(batch)
            self.history_sizes.append(size)
            self.history_bytes += size
        else:
            self.history_floor = self.delivery + 1
            self.history_floor_event = len(events) - 1
        self.trade_history.prune_through(
            self.history_floor - 1, self.history_floor_event
        )

    def _take_live_batch(
        self, first: LiveDelivery, limit: int = 128
    ) -> list[LiveDelivery]:
        # Drain already-admitted work; never wait to fill a batch. Larger busy
        # turns amortize loop/executor handoffs without expanding the 256-item
        # queued-plus-in-flight bound or merging canonical transactions.
        batch = [first]
        for _ in range(1, limit):
            try:
                batch.append(self.live_queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        self.live_inflight = len(batch)
        self.telemetry["queue_depth"] = self.live_queue.qsize() + self.live_inflight
        return batch

    def _release_live_batch(self, batch: list[LiveDelivery]) -> None:
        for events, books, _queued, event_bytes in batch:
            self.live_counts[events[0].key] -= 1
            if not self.live_counts[events[0].key]:
                del self.live_counts[events[0].key]
                self.retired_frontiers.pop(events[0].stream_id, None)
            if events[0].key not in self.primary_keys:
                self.peer_count -= 1
                self.peer_bytes -= event_bytes + self.peer_book_budget.release(books)
        if self.live_queue.empty():
            # This joined batch owns every outstanding reservation. Discard the
            # identity tables together instead of walking full native depth for
            # every intermediate book merely to decrement all counts to zero.
            # Admission and release both run on the loop without an await, so a
            # producer cannot acquire a reservation during this reset.
            self.live_book_budget = _LiveBookBudget()
            self.live_bytes = 0
        else:
            self.live_bytes -= sum(
                event_bytes + self.live_book_budget.release(books)
                for _events, books, _queued, event_bytes in batch
            )
        batch.clear()
        self.live_inflight = 0
        self.telemetry["queue_depth"] = self.live_queue.qsize()

    def _clear_live_queue(self) -> None:
        # The lifecycle caller has joined the worker before abandoning history.
        if self.live_inflight:
            raise RuntimeError("cannot clear in-flight live ownership")
        self.live_queue = asyncio.Queue(maxsize=256)
        self.live_book_budget = _LiveBookBudget()
        self.live_bytes = 0
        self.peer_count = 0
        self.peer_bytes = 0
        self.peer_book_budget = _LiveBookBudget()
        self.live_counts.clear()
        self.last_offered.clear()
        self.retired_frontiers.clear()
        self.live_processed = self.live_admitted
        self.telemetry["queue_depth"] = 0

    def _apply_live_batch(
        self, batch: list[LiveDelivery], bootstrap: bool = False
    ) -> None:
        for events, books, _queued, event_bytes in batch:
            self._settle_peer_boundaries()
            try:
                if bootstrap or any(
                    event.stream_id not in self.live_stream_ids
                    or event.ingest_ordinal
                    <= self.retired_frontiers.get(event.stream_id, -1)
                    for event in events
                ):
                    original_count = len(events)
                    events = tuple(
                        event
                        for event in events
                        if event.stream_id in self.live_stream_ids
                        and event.ingest_ordinal
                        > self.retired_frontiers.get(event.stream_id, -1)
                    )
                    if len(events) != original_count:
                        event_bytes = len(repr(events))
                    affected = self.affected_keys(events)
                    books = tuple(book for book in books if book.key in affected)
                if events and events[0].key not in self.peer_settled:
                    try:
                        self._apply_live(events, books, event_bytes)
                    except Exception:
                        if events[0].key in self.primary_keys:
                            raise
                        self.peer_failures[events[0].key] = (
                            "analytical_observer_failure"
                        )
                        self.peer_loss_frontiers[events[0].key] = (
                            self.live_processed,
                            ClockReading(
                                events[0].clock_id,
                                events[0].receive_mono_ns,
                                events[0].receive_wall_ns,
                            ),
                        )
            finally:
                self.live_processed += 1
            self._settle_peer_boundaries()

    async def _settle_empty_live_loss(self) -> None:
        async with self.lock:
            await self._finish_live_loss()

    def _freeze_live_loss(self, loss: tuple[str, ClockReading | None]) -> None:
        if self.paper is not None:
            self.paper.observation_gap(loss[0], at=loss[1])

    async def _finish_live_loss(self) -> None:
        # Coordinator evidence is loop-owned; Paper only runs on its owner.
        loss = self.live_loss
        if loss is not None:
            await self.work(self._freeze_live_loss, loss)
            if self.live_loss is loss:
                self.live_loss = None

    async def _consume_live_batch(
        self, batch: list[LiveDelivery], bootstrap: bool
    ) -> None:
        try:
            async with nullcontext() if bootstrap else self.lock:
                # Overflow closes admission, not its proven complete prefix.
                if self.status == "error":
                    await self.work(
                        self._freeze_live_loss,
                        ("analytical_observer_failure", self.live_clock.reading),
                    )
                    return
                self.telemetry["queue_wait_ms"] = (
                    time.monotonic_ns() - batch[0][2]
                ) / 1_000_000
                start = time.monotonic_ns()
                await self.work(self._apply_live_batch, batch, bootstrap)
                self.telemetry["observer_duration_ms"] = (
                    time.monotonic_ns() - start
                ) / 1_000_000
                if self.live_queue.empty():
                    await self._finish_live_loss()
        finally:
            self._release_live_batch(batch)
        if (
            set(self.peer_failures) - self.peer_settled
            or self.peer_departure is not None
        ):
            async with nullcontext() if bootstrap else self.lock:
                await self.work(self._settle_peer_boundaries)

    async def consume_live(self, *, bootstrap: bool = False) -> None:
        # Keep one drain task for the consumer lifetime. A task per batch adds a
        # dispatch turn and a shield-completion round trip before the next batch
        # can reach its worker, even when both the queue and lock are ready.
        stopping = False
        waiting = True
        failed: Exception | None = None

        async def drain() -> None:
            nonlocal waiting, failed
            try:
                while not stopping:
                    waiting = True
                    first = await self.live_queue.get()
                    waiting = False
                    batch = (
                        self._take_live_batch(first, 32)
                        if bootstrap
                        else self._take_live_batch(first)
                    )
                    await self._consume_live_batch(batch, bootstrap)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.status, self.error = "error", str(exc)
                failed = exc
                async with self.lock:
                    await self.work(
                        self._freeze_live_loss,
                        ("analytical_observer_failure", self.live_clock.reading),
                    )

        task = asyncio.create_task(drain())
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as cancelled:
            stopping = True
            # Only the empty-queue wait is interruptible. Once detached, the
            # complete batch owns its lock wait, worker and loss-boundary freeze.
            # No await separates the queue get from clearing `waiting`.
            if waiting:
                task.cancel()
            try:
                await join_owned(task)
            except asyncio.CancelledError as joined:
                # Repeated waiter cancellation can be raised after the drain
                # has already recorded and handled its observer failure.
                cause = joined.__cause__
                raise cancelled from (cause if cause is not None else failed)
            except BaseException as failure:
                raise cancelled from failure
            if failed is not None:
                raise cancelled from failed
            raise

    def _history(self, start, end, limit):
        self.runtime._require_writable()
        cursor = self.replay.cursor.delivery_index if self.replay else self.delivery
        requested_end = min(end, cursor)
        end = min(requested_end, max(1, start) + 9999)
        events: list[dict[str, object]] = []
        response_bytes = 0
        range_truncated = end < requested_end or bool(
            self.replay is None and max(1, start) < self.history_floor
        )
        truncated = False
        if end >= max(1, start):
            if self.replay is not None and self.reader is None:
                raise RuntimeError("replay reader is unavailable")
            batches = (
                self.reader.iter_batches(
                    start_delivery=max(1, start), stop_delivery=end
                )
                if self.replay is not None and self.reader is not None
                else (
                    batch
                    for batch in self.history
                    if max(1, start) <= batch.delivery_index <= end
                )
            )
            try:
                for batch in batches:
                    for event in batch.events:
                        if str(event.key.instrument_id) != self.instrument_id:
                            continue
                        if len(events) == limit:
                            truncated = True
                            break
                        encoded = dto(event)
                        response_bytes += len(repr(encoded))
                        if response_bytes > 4 * 1024 * 1024:
                            truncated = True
                            break
                        events.append(encoded)
                    if truncated:
                        break
            finally:
                close = getattr(batches, "close", None)
                if close:
                    close()
        return {
            "generation": str(self.generation),
            "cursor": str(cursor),
            "events": events,
            "truncated": truncated or range_truncated,
        }

    def _candle_input(
        self, interval, limit, instrument_ids=(), source="session_trades"
    ):
        instrument = next(
            (spec.instrument for spec in self.streams if spec.key == self.key), None
        )
        if instrument is None:
            raise RuntimeFailure(409, "candle source unavailable")
        primary = str(instrument.instrument_id)
        requested = tuple(instrument_ids) or (primary,)
        if (
            len(requested) > 16
            or len(set(requested)) != len(requested)
            or primary not in requested
        ):
            raise RuntimeFailure(
                422, "candle cohort must include the primary without duplicates"
            )
        pinned = {}
        for spec in self.streams:
            if self.mode == "live" and spec.key.channel not in ("book", "trades"):
                continue
            item = spec.instrument
            if spec.key.channel == "book" or str(item.instrument_id) not in pinned:
                pinned[str(item.instrument_id)] = item
        allowed = {
            str(item.instrument_id)
            for item in pinned.values()
            if item.base.asset_id == instrument.base.asset_id
            and item.market_type == instrument.market_type
            and (
                item.quote.asset_id == instrument.quote.asset_id
                or (
                    item.quote.asset_id in ("USD", "USDT", "USDC")
                    and instrument.quote.asset_id in ("USD", "USDT", "USDC")
                )
            )
        }
        if not set(requested) <= allowed:
            raise RuntimeFailure(
                422, "candle cohort is not an active pinned native cohort"
            )
        cohort = (
            instrument,
            *(pinned[key] for key in sorted(set(requested) - {primary})),
        )
        if source == "venue_ohlcv" and len(cohort) != 1:
            raise RuntimeFailure(
                422, "venue history requires an exact primary instrument"
            )
        if source not in ("session_trades", "venue_ohlcv"):
            raise RuntimeFailure(422, "unsupported candle source")
        identity = (
            self.mode,
            self.source_id,
            self.source_identity,
            self.key,
            instrument,
        )
        local = (
            session_candles(
                self.trade_history, instrument, interval, limit, cohort=cohort
            )
            if source == "session_trades"
            else None
        )
        return identity, instrument, local

    def _visual_snapshot(self):
        if self.visuals is None:
            raise RuntimeFailure(409, "visualization observer unavailable")
        return self.visuals.query_snapshot()

    def _publish_visualization(self, snapshot, result):
        if self.visuals is None or not self.visuals.accept_query(snapshot):
            raise RuntimeFailure(409, "visualization source changed during query")
        published = time.monotonic_ns()
        view_id = uuid4().hex
        while self.pending_views and (
            len(self.pending_views) >= 64
            or published - next(iter(self.pending_views.values()))[1] > 60_000_000_000
        ):
            self.pending_views.popitem(last=False)
        self.pending_views[view_id] = (self.generation, published)
        result.update(view_id=view_id, published_mono_ns=str(published))
        return result

    def _visual_ack(self, request):
        pending = self.pending_views.pop(request.view_id, None)
        now = time.monotonic_ns()
        if pending is None or pending[0] != self.generation:
            raise RuntimeFailure(409, "unknown or obsolete visualization publication")
        elapsed = now - pending[1]
        if elapsed > 60_000_000_000:
            raise RuntimeFailure(409, "visualization publication expired")
        return {
            "publish_to_ack_upper_bound_ms": elapsed / 1_000_000,
            "browser_receive_to_paint_ms": request.browser_receive_to_paint_ms,
        }

    def _visual_evidence(self):
        books = self.replay.books() if self.replay else self.live_books
        book = next((item for item in books if item.key == self.key), None)
        instrument = next(
            spec.instrument for spec in self.streams if spec.key == self.key
        )
        now = self.replay.clock.reading if self.replay else self.live_clock.reading
        if self.mode == "live" and now is not None:
            now = ClockReading(now.clock_id, time.monotonic_ns(), time.time_ns())
        elif (
            self.replay
            and self.replay.clock.source_reading is not None
            and now is not None
        ):
            now = ClockReading(
                now.clock_id, now.mono_ns, self.replay.clock.source_reading.wall_ns
            )
        return book, instrument, now

    def _ladder(self, request):
        book, instrument, now = self._visual_evidence()
        return grouped_ladder(book, instrument, now, request, str(self.generation))

    def _proposal_risk(self, request):
        _, instrument, now = self._visual_evidence()
        return proposal_risk(instrument, now, request, str(self.generation))

    def _costs(self, request):
        from .costs import (
            FeeSchedule,
            FXRate,
            InventoryBalance,
            PairEstimate,
            StressAssumptions,
            ComparisonEntry,
            compare_matrix,
            walk_book,
        )

        books = self.replay.books() if self.replay else self.live_books
        now = self.replay.clock.reading if self.replay else self.live_clock.reading
        if self.mode == "live" and now is not None:
            now = ClockReading(now.clock_id, time.monotonic_ns(), time.time_ns())
        selected = next((book for book in books if book.key == self.key), None)
        if selected is None or now is None:
            return {
                "version": "1",
                "generation": str(self.generation),
                "estimate": None,
                "matrix": [],
                "reasons": ["no_validated_book"],
            }
        instrument = next(
            spec.instrument for spec in self.streams if spec.key == self.key
        )
        fees = FeeSchedule()

        def clock(value):
            return (
                None
                if value is None
                else ClockReading(
                    value.clock_id,
                    int(value.mono_ns),
                    None if value.wall_ns is None else int(value.wall_ns),
                )
            )

        fx_rates = tuple(
            FXRate(
                item.base_asset_id,
                item.quote_asset_id,
                decimal(item.bid, positive=True),
                decimal(item.ask, positive=True),
                clock(item.asof),
                item.source,
                None
                if item.conversion_fee_rate is None
                else decimal(item.conversion_fee_rate),
                item.assumed,
            )
            for item in request.fx_rates
        )
        inventory = tuple(
            InventoryBalance(
                item.venue,
                item.asset_id,
                decimal(item.available),
                item.provenance,
                clock(item.asof),
            )
            for item in request.inventory
        )
        with localcontext() as context:
            context.prec = 80
            if request.fee_bps is not None:
                date = datetime.strptime(request.fee_date, "%Y-%m-%d").replace(
                    tzinfo=timezone.utc
                )
                fees = FeeSchedule(
                    rate=decimal(request.fee_bps) / Decimal(10_000),
                    provenance=request.fee_provenance,
                    asof_wall_ns=int(date.timestamp()) * 1_000_000_000,
                    assumed=True,
                )
            estimate = walk_book(
                selected,
                instrument,
                request.side,
                base_quantity=None
                if request.base_quantity is None
                else decimal(request.base_quantity, positive=True),
                quote_budget=None
                if request.quote_budget is None
                else decimal(request.quote_budget, positive=True),
                fees=fees,
                policy=EligibilityPolicy(),
                now=now,
            )
            quantity = (
                decimal(request.base_quantity, positive=True)
                if request.base_quantity
                else estimate.filled_base_quantity
            )
            pairs: tuple[PairEstimate, ...] = ()
            if quantity is not None and quantity > 0:
                entries = []
                instruments = {
                    spec.key: spec.instrument
                    for spec in self.streams
                    if spec.key.channel == "book"
                }
                for book in books:
                    other = instruments.get(book.key)
                    if (
                        other is not None
                        and other.base.asset_id == instrument.base.asset_id
                    ):
                        entries.append(ComparisonEntry(book, other, fees))
                matrix = compare_matrix(
                    tuple(entries),
                    base_quantity=quantity,
                    policy=EligibilityPolicy(),
                    now=now,
                    numeraire=request.numeraire,
                    fx_rates=fx_rates,
                    inventory=inventory,
                    stress=StressAssumptions(
                        latency_bps=decimal(request.latency_bps),
                        rebalance_cost=decimal(request.rebalance_quote),
                    ),
                )
                pairs = matrix.pairs
        return {
            "version": "1",
            "generation": str(self.generation),
            "estimate": dto(estimate),
            "matrix": dto(pairs),
            "reasons": [],
        }

    def _delivery_index(self) -> int:
        return self.replay.cursor.delivery_index if self.replay else self.delivery

    def _consumer_result(self, **payload):
        return {
            "version": "1",
            "session_id": self.id,
            "generation": str(self.generation),
            "source_identity": self.source_identity,
            "delivery_index": str(self._delivery_index()),
            **payload,
        }

    def _now(self) -> ClockReading | None:
        if self.replay is not None:
            return self.replay.clock.reading
        previous = self.live_clock.reading
        if previous is not None:
            self.live_clock.observe_frontier(
                ClockReading(previous.clock_id, time.monotonic_ns(), time.time_ns())
            )
        return self.live_clock.reading

    def _command_now(self) -> ClockReading:
        now = self._now()
        if now is None:
            raise RuntimeFailure(
                409, "deliver a source observation before authoring a command"
            )
        return now

    def _book_spec(self, instrument_id: str | None = None) -> StreamSpec:
        identifier = self.instrument_id if instrument_id is None else instrument_id
        matches = [
            spec
            for spec in self.streams
            if spec.key.channel == "book"
            and str(spec.instrument.instrument_id) == identifier
        ]
        if len(matches) != 1:
            raise RuntimeFailure(
                422, "instrument has no unique currently observed book key"
            )
        return matches[0]

    def _alerts_query(self, request):
        from .alerts import ALERT_KINDS, alert_unit

        assert self.alerts is not None
        snapshot = self.alerts.snapshot()
        events = [
            {
                **{
                    field.name: dto(getattr(event, field.name))
                    for field in fields(event)
                    if field.name != "evaluation"
                },
                "evaluation": _alert_summary(event.evaluation),
            }
            for event in snapshot.events[-request.event_limit :]
        ]
        instrument = self._book_spec().instrument
        return self._consumer_result(
            snapshot={
                "rules": dto(snapshot.rules),
                "evaluations": [_alert_summary(item) for item in snapshot.evaluations],
                "events": events,
                "delivery_index": str(snapshot.delivery_index),
                "now": dto(snapshot.now),
                "dropped_events": str(snapshot.dropped_events),
                "reasons": dto(snapshot.reasons),
            },
            kinds=[
                {"kind": kind, "unit": alert_unit(instrument, kind)}
                for kind in ALERT_KINDS
            ],
            evaluation_scope="last_delivered_batch",
            presentation={
                "event_limit": request.event_limit,
                "events_omitted": max(0, len(snapshot.events) - request.event_limit),
            },
        )

    def _alert_put(self, request):
        from .alerts import AlertRule, alert_unit
        from .costs import StressAssumptions

        assert self.alerts is not None
        spec = self._book_spec(request.instrument_id)
        sell = (
            None
            if request.sell_instrument_id is None
            else self._book_spec(request.sell_instrument_id)
        )
        rule = AlertRule(
            rule_id=request.rule_id or uuid4().hex,
            key=spec.key,
            kind=request.kind,
            direction=request.direction,
            threshold=decimal(request.threshold),
            rearm_threshold=decimal(request.rearm_threshold),
            unit=alert_unit(spec.instrument, request.kind),
            window_ns=int(request.window_ns),
            cooldown_ns=int(request.cooldown_ns),
            depth_side=request.depth_side,
            depth_bps=decimal(request.depth_bps, positive=True),
            sell_key=None if sell is None else sell.key,
            base_quantity=None
            if request.base_quantity is None
            else decimal(request.base_quantity, positive=True),
            buy_fees=_input_fees(request.buy_fees),
            sell_fees=_input_fees(request.sell_fees),
            stress=StressAssumptions(
                latency_bps=decimal(request.latency_bps),
                rebalance_cost=decimal(request.rebalance_quote),
            ),
        )
        self.alerts.put_rule(rule, delivery_index=self._delivery_index())
        return self._alerts_query(request)

    def _alert_remove(self, request):
        assert self.alerts is not None
        self.alerts.remove_rule(request.rule_id, delivery_index=self._delivery_index())
        return self._alerts_query(request)

    def _alert_evidence(self, request):
        assert self.alerts is not None
        snapshot = self.alerts.snapshot()
        if request.event_id is not None:
            evaluation = next(
                (
                    item.evaluation
                    for item in snapshot.events
                    if str(item.event_id) == request.event_id
                ),
                None,
            )
        else:
            evaluation = next(
                (
                    item
                    for item in snapshot.evaluations
                    if item.rule.rule_id == request.rule_id
                ),
                None,
            )
        if evaluation is None:
            raise RuntimeFailure(
                404, "alert evidence is absent from this retained prefix"
            )
        return self._consumer_result(evaluation=dto(evaluation))

    def _context_query(self, request):
        assert self.context is not None
        snapshot = self.context.snapshot(
            str(self._book_spec().instrument.instrument_id),
            books=self.replay.books() if self.replay else self.live_books,
            now=self._now(),
            fx_rates=_input_fx(request.fx_rates),
            context_ids=tuple(
                str(spec.instrument.instrument_id)
                for spec in self.streams
                if self.mode == "live" and spec.key.channel == "context"
            ),
        )
        return self._consumer_result(snapshot=dto(snapshot))

    def _positioning_query(self, request):
        instrument = next(
            (spec.instrument for spec in self.streams if spec.key == self.key), None
        )
        if instrument is None:
            raise RuntimeFailure(409, "positioning source unavailable")
        return self._consumer_result(
            **positioning_series(
                self.positioning, instrument, request.interval, request.limit
            )
        )

    def _paper_capability(self):
        from .perpetual import economics_reason

        instrument = next(
            (spec.instrument for spec in self.streams if spec.key == self.key),
            None,
        )
        if instrument is None:
            return {
                "instrument_id": None,
                "metadata_version": None,
                "market_type": None,
                "quantity_unit": None,
                "settlement_asset_id": None,
                "supported": False,
                "reasons": ["no_pinned_primary"],
                "native_order_constraints": None,
            }
        reasons = []
        if instrument.metadata_status != "verified":
            reasons.append("instrument_metadata_unverified")
        if instrument.market_type == "perpetual":
            reason = economics_reason(instrument)
            if reason is not None:
                reasons.append(reason)
        elif (
            instrument.market_type != "spot"
            or instrument.quantity_unit != "base"
            or instrument.inverse
            or instrument.contract_multiplier != 1
            or (
                instrument.settlement is not None
                and instrument.settlement.asset_id != instrument.quote.asset_id
            )
        ):
            reasons.append("unsupported_perpetual_or_contract_economics")
        return {
            "instrument_id": str(instrument.instrument_id),
            "metadata_version": instrument.metadata_version,
            "market_type": instrument.market_type,
            "quantity_unit": instrument.quantity_unit,
            "settlement_asset_id": str(
                (instrument.settlement or instrument.quote).asset_id
            ),
            "supported": not reasons,
            "reasons": list(dict.fromkeys(reasons)),
            "native_order_constraints": dto(native_order_constraints(instrument)),
        }

    def _paper_query(self, request):
        assert self.paper is not None
        self._prepare_paper_command()
        now = self._now()
        if self.mode == "live" and now is not None and self.paper.frozen_reason is None:
            try:
                self.paper.advance_time(now)
            except PaperError as error:
                if str(error) != "funding_catchup_limit":
                    raise
                self.paper.freeze(str(error))
        return self._consumer_result(
            capability=self._paper_capability(),
            snapshot=_paper_presentation(self.paper.snapshot(now), request),
        )

    def _paper_configure(self, request):
        from .costs import InventoryBalance
        from .paper import PaperConfig, PaperFee
        from .perpetual import PaperFundingEvent, PaperFundingModel, PaperRiskModel

        assert self.paper is not None
        self._prepare_paper_command()
        config = PaperConfig(
            balances=tuple(
                InventoryBalance(
                    item.venue,
                    item.asset_id,
                    decimal(item.available),
                    item.provenance,
                    _input_clock(item.asof),
                )
                for item in request.balances
            ),
            fees=tuple(
                PaperFee(item.instrument_id, _input_fees(item)) for item in request.fees
            ),
            risk_models=tuple(
                PaperRiskModel(
                    item.instrument_id,
                    decimal(item.leverage, positive=True),
                    decimal(item.maintenance_margin_rate, nonnegative=True),
                    decimal(item.liquidation_fee_rate, nonnegative=True),
                    item.provenance,
                    int(item.asof_wall_ns),
                )
                for item in request.risk_models
            ),
            funding_models=tuple(
                PaperFundingModel(
                    instrument_id=item.instrument_id,
                    mode=item.mode,
                    provenance=item.provenance,
                    asof_wall_ns=int(item.asof_wall_ns),
                    rate=None if item.rate is None else decimal(item.rate),
                    interval_ns=None
                    if item.interval_ns is None
                    else int(item.interval_ns),
                    first_wall_ns=None
                    if item.first_wall_ns is None
                    else int(item.first_wall_ns),
                    events=tuple(
                        PaperFundingEvent(int(event.wall_ns), decimal(event.rate))
                        for event in item.events
                    ),
                )
                for item in request.funding_models
            ),
            feed_latency_ns=int(request.feed_latency_ns),
            decision_latency_ns=int(request.decision_latency_ns),
            order_latency_ns=int(request.order_latency_ns),
        )
        self.paper.configure(
            config,
            now=self._command_now(),
            delivery_index=self._delivery_index(),
            books=self.replay.books() if self.replay else self.live_books,
            streams=tuple(
                spec for spec in self.streams if spec.key not in self.peer_failures
            )
            if self.mode == "live"
            else self.streams,
        )
        if self.mode == "live":
            self.paper_keys = frozenset(
                spec.key for spec in self.streams if spec.key not in self.peer_failures
            )
        return self._paper_query(request)

    def _paper_order(self, request):
        from .paper import PaperOrderRequest

        assert self.paper is not None
        self._prepare_paper_command()
        spec = self._book_spec(request.instrument_id)
        if self.mode == "live" and (
            spec.key not in self.paper_keys or spec.key in self.peer_failures
        ):
            raise RuntimeFailure(
                422, "paper book is not in the configured observed scope"
            )
        self.paper.submit(
            PaperOrderRequest(
                spec.instrument.instrument_id,
                request.side,
                decimal(request.quantity, positive=True),
                request.order_type,
                None
                if request.limit_price is None
                else decimal(request.limit_price, positive=True),
                reduce_only=request.reduce_only,
            ),
            now=self._command_now(),
            delivery_index=self._delivery_index(),
        )
        return self._paper_query(request)

    def _paper_cancel(self, request):
        assert self.paper is not None
        self._prepare_paper_command()
        self.paper.cancel(
            request.order_id,
            now=self._command_now(),
            delivery_index=self._delivery_index(),
        )
        return self._paper_query(request)

    def _paper_runs_response(self, runs):
        return self._consumer_result(
            capability=self._paper_capability(),
            runs=runs,
        )

    def _paper_archive(self, request):
        self.runtime._require_writable()
        assert self.paper_store is not None
        snapshot = self.paper_store.archived_snapshot(request.run_id)
        if snapshot is None:
            raise RuntimeFailure(404, "no archived accounting transition for this run")
        return self._consumer_result(
            archived=True,
            archive_scope="historical_accounting_not_current_replay_state",
            snapshot=_paper_presentation(snapshot, request),
        )

    def _paper_candidate(self, request) -> PaperEngine:
        self.runtime._require_writable()
        if self.replay is None:
            raise RuntimeFailure(
                422, "live histories cannot be resumed across session/source ownership"
            )
        assert self.paper_store is not None
        candidate = PaperEngine(
            self.streams,
            self.paper_store,
            self.source_identity,
            run_id=request.run_id,
            archive_enabled=False,
        )
        # Rebuild only the candidate against an independent projection. Failure
        # must not reset the active ledger, analytics, alerts, history or cursor.
        staged = ReplaySession(
            self.replay.reader,
            mode=self.replay.mode,
            observers=(candidate,),
            checkpoint_policy=self.replay.checkpoint_policy,
        )
        try:
            staged.seek_delivery(self.replay.cursor.delivery_index)
        finally:
            staged.close()
        self._check_paper_candidate(candidate)
        return candidate

    def _check_paper_candidate(self, candidate: PaperEngine) -> None:
        snapshot = candidate.snapshot(
            self.replay.clock.reading if self.replay else None
        )
        incomplete = {
            "paper_frozen",
            "not_configured",
            "stale_run_reload_required",
            "run_not_active_at_cursor",
            "run_source_clock_mismatch",
        }
        if (
            candidate.frozen_reason is not None
            or snapshot.delivery_index != self._delivery_index()
            or incomplete.intersection(snapshot.reasons)
        ):
            raise RuntimeFailure(422, "paper_resume_incomplete_accounting_prefix")

    def _resume_paper(self, candidate: PaperEngine) -> None:
        self.runtime._require_writable()
        assert self.replay is not None
        self._check_paper_candidate(candidate)
        # A failed durable write leaves the previous projection untouched.
        candidate.publish_archive()
        self.paper = candidate
        self.replay.observers = self._observers()
        # Retire the unconfigured owner and its cached cuts together.
        self._navigation = Navigation(self)
        self.generation += 1
        self.status, self.error = "paused", None
        self.pending_acks.clear()
        self.pending_views.clear()
        self.completed_view = None
        self.last_presentation = None

    def _journal_query(self, request):
        self.runtime._require_writable()
        assert self.journal is not None
        return self._consumer_result(
            entries=dto(
                self.journal.list(
                    source_id=None if request.all_sources else self.source_identity,
                    run_id=request.run_id,
                    limit=request.limit,
                )
            ),
            scope="all_manually_authored_sources"
            if request.all_sources
            else "current_source",
            limit=request.limit,
        )

    def _journal_put(self, request):
        from .journal import JournalEntry

        self.runtime._require_writable()
        assert self.journal is not None
        entry = None if request.entry is None else decimal(request.entry, positive=True)
        stop = None if request.stop is None else decimal(request.stop, positive=True)
        if request.entry_id is not None:
            previous = self.journal.get(request.entry_id)
            if previous is None:
                raise RuntimeFailure(404, "journal entry not found")
            if (request.run_id, request.order_id) != (
                previous.run_id,
                previous.order_id,
            ):
                raise RuntimeFailure(422, "journal provenance cannot be reassigned")
            authored = replace(
                previous,
                rationale=request.rationale,
                entry=entry,
                stop=stop,
                context=request.context,
            )
        else:
            spec, now = self._book_spec(), self._command_now()
            if request.run_id is not None or request.order_id is not None:
                assert self.paper is not None
                snapshot = self.paper.snapshot(now)
                if snapshot.run is None or snapshot.run.run_id != request.run_id:
                    raise RuntimeFailure(
                        422, "journal run must be active at this source prefix"
                    )
                if request.order_id is not None:
                    order = next(
                        (
                            item
                            for item in snapshot.orders
                            if item.order_id == request.order_id
                        ),
                        None,
                    )
                    if (
                        order is None
                        or order.request.instrument_id != spec.instrument.instrument_id
                    ):
                        raise RuntimeFailure(
                            422,
                            "journal order must match this instrument and visible prefix",
                        )
            authored = JournalEntry(
                uuid4().hex,
                self.source_identity,
                self.id,
                self._delivery_index(),
                now,
                spec.instrument.instrument_id,
                spec.instrument.venue,
                request.rationale,
                entry,
                stop,
                request.context,
                request.run_id,
                request.order_id,
            )
        return self._consumer_result(entry=dto(self.journal.put(authored)))

    def _close_worker(self) -> None:
        self._navigation = None
        if self.replay:
            self.replay.close()
        if isinstance(self.reader, RecordingReader):
            self.reader.close()
        self.pending_views.clear()
        self.trade_history.reset()
        self.positioning.reset()
        if self.visuals is not None:
            self.visuals.reset()
            self.visuals = None
        if self.paper_store is not None:
            self.paper_store.close()
            self.paper_store = None
        if self.journal is not None:
            self.journal.close()
            self.journal = None
        self.context = None
        self.alerts = None
        self.paper = None

    async def close(self) -> None:
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
        await join_owned(self._close_task)

    async def _close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            await self._close_owner()
        finally:
            try:
                if self.runtime.display is not None:
                    await self.runtime.display.monitor.release(self.id)
            finally:
                try:
                    async with self.lock:
                        await self.work(self._close_worker)
                finally:
                    self.executor.shutdown(wait=True, cancel_futures=True)
                    self.pending_acks.clear()

    async def _close_owner(self) -> None:
        if self.runtime.captures is not None:
            await self.runtime.captures.close_session(self.id)
        if self.unsubscribe:
            self.unsubscribe()
            self.unsubscribe = None
        await self.stop_play()
        if self.live_task:
            self.live_task.cancel()
            await join_owned(asyncio.gather(self.live_task, return_exceptions=True))
        if self.live_loss_task is not None:
            await join_owned(self.live_loss_task)
        if self.mode == "live" and self.runtime.registry is not None:
            await self.runtime.registry.release_client(ClientId(self.id))
            await self.runtime._release_peers(self)
        async with self.lock:
            if not self.live_queue.empty() and self.live_loss is None:
                self.live_loss = ("analytical_owner_closed", self.live_clock.reading)
            await self._finish_live_loss()
            self._clear_live_queue()


class TerminalRuntime:
    def __init__(
        self,
        *,
        captures: Iterable[str | Path] = (),
        registry: SubscriptionRegistry | None = None,
        enable_live: bool = False,
        max_sessions: int = 8,
        orphan_seconds: float = 60,
        state_dir: str | Path | None = None,
        display: "DisplayProfile | None" = None,
    ) -> None:
        if (
            max(
                int(os.environ.get("WEB_CONCURRENCY", "1")),
                int(os.environ.get("UVICORN_WORKERS", "1")),
            )
            != 1
        ):
            raise ValueError("terminal requires exactly one backend worker")
        if not 1 <= orphan_seconds <= 3600:
            raise ValueError("orphan timeout must be 1..3600 seconds")
        if not 1 <= max_sessions <= 32:
            raise ValueError("session limit must be 1..32")
        if display is not None and (
            enable_live or registry is not None or state_dir is not None
        ):
            raise ValueError(
                "display owns its registry and cannot use persistent state"
            )
        self.display = display
        self._temporary_state: TemporaryDirectory[str] | None = None
        self.state_dir: Path | None = None
        if display is None:
            if state_dir is None:
                self._temporary_state = TemporaryDirectory(prefix="orderbook-state-")
                self.state_dir = Path(self._temporary_state.name)
            else:
                self.state_dir = Path(state_dir).expanduser().resolve()
            self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.registry = display.registry if display is not None else registry
        self.owns_registry = display is None and registry is None
        self.enable_live = display is not None or enable_live or registry is not None
        self.max_sessions = (
            min(max_sessions, 4) if display is not None else max_sessions
        )
        self.orphan_seconds = orphan_seconds
        self.sessions: dict[str, ClientSession] = {}
        self.initializers: set[asyncio.Task[object]] = set()
        self.reservations = 0
        self.session_lock = asyncio.Lock()
        self._listing_refresh_task: asyncio.Task | None = None
        self.catalog_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="terminal-catalog"
        )
        self.visual_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="terminal-visual"
        )
        self.candle_service = CandleService()
        self.demo: ReplaySource | None = None
        self.demo_task: asyncio.Task[None] | None = None
        self._capture_task: asyncio.Task[None] | None = None
        self.metadata_task: asyncio.Task[None] | None = None
        self.demo_ready = asyncio.Event()
        self.reaper: asyncio.Task[None] | None = None
        self.capture_paths = tuple(
            Path(path).expanduser().resolve() for path in captures
        )
        self.sources: dict[str, SourceStatus] = {}
        self.capture_map: dict[str, Path] = {}
        self.capture_descriptors: dict[
            str, tuple[SessionManifest, CaptureIdentity]
        ] = {}
        self.instruments: dict[str, Instrument] = {}
        self.source_instruments: dict[str, tuple[Instrument, ...]] = {}
        self._catalog_cache: OrderedDict[Hashable, tuple[object, bytes, str]] = (
            OrderedDict()
        )
        self._catalog_cache_bytes = 0
        self._paper_history_store: PaperStore | None = None
        self.closed = False
        self._close_task: asyncio.Task[None] | None = None
        self.captures = CaptureService(self) if display is None else None

    def _display_denial(
        self,
        mode: str,
        instrument_id: str | None = None,
        *,
        budget: dict | None = None,
    ) -> str | None:
        if self.display is None or mode != "live":
            return None
        venue = instrument_id.split(":", 1)[0] if instrument_id else None
        return self.display.denial_reason(venue, budget=budget)

    def _require_display_live(
        self, mode: str, instrument_ids: Iterable[str | None] = ()
    ) -> None:
        if self.display is None or mode != "live":
            return
        budget = self.display.transport.status()
        reason = self._display_denial(mode, budget=budget)
        if reason is not None:
            raise RuntimeFailure(403, reason)
        for instrument_id in instrument_ids:
            reason = self._display_denial(mode, instrument_id, budget=budget)
            if reason is not None:
                raise RuntimeFailure(403, reason)

    def _require_writable(self) -> None:
        if self.display is not None:
            raise RuntimeFailure(403, "operation unavailable in display-only mode")

    def _research_query(self, request):
        from .research import ResearchStore

        self._require_writable()
        assert self.state_dir is not None
        store = ResearchStore(self.state_dir / "research.sqlite3")
        try:
            result = {
                "version": "1",
                "attempts": dto(store.list_attempts(request.limit)),
                "attempt": None,
                "report": None,
                "config": None,
                "source": None,
            }
            if request.attempt_id is not None:
                attempt = store.get_attempt(request.attempt_id)
                if attempt is None:
                    raise RuntimeFailure(404, "research attempt not found")
                result["attempt"] = dto(attempt)
                result["config"] = dto(store.get_config(request.attempt_id))
                result["source"] = dto(store.get_source(request.attempt_id))
                report = store.get_report(request.attempt_id)
                if report is not None:
                    presented = {
                        field.name: dto(getattr(report, field.name))
                        for field in fields(report)
                        if field.name != "trials"
                    }
                    presented["trials"] = dto(
                        report.trials[
                            request.trial_offset : request.trial_offset
                            + request.trial_limit
                        ]
                    )
                    presented["presentation"] = {
                        "trial_offset": request.trial_offset,
                        "trial_limit": request.trial_limit,
                        "trial_total": len(report.trials),
                    }
                    result["report"] = presented
            return result
        finally:
            store.close()

    def _catalog_response(self, instruments, sources, preferred_source_id, source_id):
        # Scope-local encoded snapshots avoid root/live startup cache thrashing.
        # This method and its bounded cache belong to the catalog worker only.
        # Readiness/reasons and the preferred source participate in validators.
        identity = (instruments, sources, preferred_source_id)
        cached = self._catalog_cache.get(source_id)
        if cached is not None and cached[0] == identity:
            self._catalog_cache.move_to_end(source_id)
            return cached[1], cached[2]
        encoded = json.dumps(
            {
                "version": "1",
                "instruments": dto(instruments),
                "sources": sources,
                "preferred_source_id": preferred_source_id,
            },
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
        etag = (
            '"' + sha256(repr(source_id).encode() + b"\0" + encoded).hexdigest() + '"'
        )
        previous = self._catalog_cache.pop(source_id, None)
        if previous is not None:
            self._catalog_cache_bytes -= len(previous[1])
        if len(encoded) <= CATALOG_CACHE_BYTES:
            while self._catalog_cache and (
                len(self._catalog_cache) >= CATALOG_CACHE_SCOPES
                or self._catalog_cache_bytes + len(encoded) > CATALOG_CACHE_BYTES
            ):
                _scope, evicted = self._catalog_cache.popitem(last=False)
                self._catalog_cache_bytes -= len(evicted[1])
            self._catalog_cache[source_id] = (identity, encoded, etag)
            self._catalog_cache_bytes += len(encoded)
        return encoded, etag

    def _paper_run_history(self, limit: int):
        self._require_writable()
        assert self.state_dir is not None
        # This connection and validated summary cache belong to the catalog
        # worker, never an analytical owner. Native owners create/migrate SQLite.
        if self._paper_history_store is None:
            self._paper_history_store = PaperStore(
                self.state_dir / "paper.sqlite3", read_only=True
            )
        return dto(self._paper_history_store.list_run_summaries(limit=limit))

    def _close_paper_history(self) -> None:
        if self._paper_history_store is not None:
            self._paper_history_store.close()
            self._paper_history_store = None

    async def paper_runs(self, request):
        self._require_writable()
        session = self.get(request.session_id)
        session.check(request.generation)
        async with session.activity(), session.actions:
            session.check(request.generation)
            # Historical decoding can be cold/slow. Fence selection and close,
            # but leave the analytical lock and worker free for every delivery.
            runs = await self._catalog_work(self._paper_run_history, request.limit)
            async with session.lock:
                session.check(request.generation)
                return await session.work(session._paper_runs_response, runs)

    async def _catalog_work(
        self, fn: Callable[P, R], *args: P.args, **kwargs: P.kwargs
    ) -> R:
        future = asyncio.get_running_loop().run_in_executor(
            self.catalog_executor, partial(fn, *args, **kwargs)
        )
        return await join_owned(future)

    async def _visual_work(
        self, fn: Callable[P, R], *args: P.args, **kwargs: P.kwargs
    ) -> R:
        # Per-session lifecycle actions admit at most one bounded snapshot each.
        future = asyncio.get_running_loop().run_in_executor(
            self.visual_executor, partial(fn, *args, **kwargs)
        )
        return await join_owned(future)

    def source(self, source_id: str) -> SourceStatus:
        source = self.sources.get(source_id)
        if source is None:
            raise RuntimeFailure(404, "unknown managed source ID")
        snapshot = source.copy()
        snapshot["reasons"] = list(source["reasons"])
        return snapshot

    async def start(self) -> None:
        try:
            if self.display is not None:
                await self.display.start()
            await self._start_sources()
        except BaseException:
            await self.close()
            raise

    async def _start_sources(self) -> None:
        if self.captures is not None:
            await self.captures.load()
        metadata = await self._catalog_work(demo_source)
        self.demo_id = metadata.session_id
        self.sources[self.demo_id] = {
            "id": self.demo_id,
            "mode": "demo",
            "label": f"Synthetic 180s / {len(metadata.streams)} streams (memory, not recording)",
            "status": "ready" if self.display is not None else "loading",
            "synthetic": True,
            "recording": False,
            "duration_ns": "180000000000",
            "streams": len(metadata.streams),
            "reasons": [],
        }
        if self.display is not None:
            self.sources[self.demo_id]["display_only"] = True
            self.sources[self.demo_id]["on_demand"] = True
            self.sources[self.demo_id]["label"] += " (on demand)"
        for spec in metadata.streams:
            self.instruments[str(spec.instrument.instrument_id)] = spec.instrument
        self.source_instruments[self.demo_id] = tuple(
            {
                str(spec.instrument.instrument_id): spec.instrument
                for spec in metadata.streams
            }.values()
        )
        if self.enable_live:
            self._start_live_source()
        if self.display is not None:
            # Discovery is read-only and independent of synthetic preparation.
            # Source readiness means selectable, not evidence of a running owner.
            self._capture_task = asyncio.create_task(self._load_captures())
        else:
            self.demo_task = asyncio.create_task(self._load_sources())
        self.reaper = asyncio.create_task(self._reap())

    def _capture_descriptor(
        self, path: Path
    ) -> tuple[SessionManifest, CaptureIdentity]:
        with RecordingReader(path) as reader:
            return reader.manifest, capture_identity(path)

    def _publish_live_catalog(self) -> None:
        if self.registry is None:
            return
        instruments = self.registry.catalog.instruments.list()
        if self.display is not None:
            # Replace only the volatile live projection. Offline source
            # descriptors and owner-pinned historical metadata stay untouched.
            previous = self.source_instruments.get("live", ())
            for instrument in previous:
                identity = str(instrument.instrument_id)
                if self.instruments.get(identity) is instrument:
                    self.instruments.pop(identity)
            for source_id, retained in self.source_instruments.items():
                if source_id != "live":
                    for instrument in retained:
                        self.instruments[str(instrument.instrument_id)] = instrument
        self.source_instruments["live"] = instruments
        for instrument in instruments:
            self.instruments[str(instrument.instrument_id)] = instrument
        self.sources["live"].update(
            {
                "status": "ready"
                if any(item.streamable for item in instruments)
                else "unavailable",
                "reasons": [
                    (
                        f"{status.venue}: {status.state}"
                        if self.display is not None
                        else f"{status.venue}: {status.state}: {status.detail}"
                    )
                    for status in self.registry.catalog.statuses.values()
                    if status.state != "available"
                ],
            }
        )
        if self.display is not None:
            try:
                self.display.resolve((self.display.primary,))
            except ValueError:
                self.sources["live"]["status"] = "unavailable"
                self.sources["live"]["directory_state"] = "unavailable"
                self.sources["live"]["reasons"].append("requested primary unavailable")
            else:
                self.sources["live"]["status"] = "ready"
                self.sources["live"]["directory_state"] = "ready"
        elif not self.owns_registry:
            self.sources["live"]["directory_state"] = (
                "ready"
                if any(
                    str(item.instrument_id) == "kraken:spot-v2:spot:BTC/USD"
                    and item.metadata_status == "verified"
                    for item in instruments
                )
                else "unavailable"
            )

    def _start_live_source(self) -> None:
        self.sources["live"] = {
            "id": "live",
            "mode": "live",
            "label": "Public live shared collector",
            "status": "loading",
            "synthetic": False,
            "recording": False,
            "duration_ns": None,
            "streams": 0,
            "reasons": [],
            "directory_state": "loading" if self.owns_registry else "ready",
        }
        if self.display is not None:
            self.sources["live"].update(
                {
                    "display_only": True,
                    "display_primary": self.display.primary,
                    **({"perpfinder": True} if self.display.perpfinder else {}),
                    "synthetic": self.display.synthetic,
                    "label": (
                        "Authored synthetic localhost display"
                        if self.display.synthetic
                        else "Operator-authorized personal live display"
                    ),
                }
            )
        try:
            if self.registry is None:
                self.registry = SubscriptionRegistry()
                self.registry.catalog.seed_streaming()
            self._publish_live_catalog()
            if self.owns_registry:
                self.metadata_task = asyncio.create_task(self._enrich_live_metadata())
        except Exception as exc:
            self.sources["live"].update(
                {
                    "status": "unavailable",
                    "directory_state": "unavailable",
                    "reasons": [
                        "live source unavailable"
                        if self.display is not None
                        else str(exc)
                    ],
                }
            )

    async def _enrich_live_metadata(self) -> None:
        assert self.registry is not None
        error = None
        try:
            await self.registry.catalog.discover_reference()
        except Exception as exc:
            error = f"Metadata enrichment failed: {exc}"
        finally:
            if not self.closed:
                # Discovery enriches catalogue versions, never the descriptors
                # pinned by an existing stream, session or durable recording.
                self._publish_live_catalog()
                self.sources["live"]["directory_state"] = (
                    "ready"
                    if any(
                        str(item.instrument_id) == "kraken:spot-v2:spot:BTC/USD"
                        and item.metadata_status == "verified"
                        for item in self.source_instruments.get("live", ())
                    )
                    else "unavailable"
                )
                if error is not None:
                    self.sources["live"]["reasons"].append(error)

    async def _load_demo(self) -> None:
        try:
            # Synthetic preparation owns no catalog cache, database or reader.
            # Keep it off the control-plane worker, but join its bounded thread
            # work before cancellation/close can retire this source loader.
            preparation = asyncio.create_task(
                asyncio.to_thread(MemoryReplaySource.demo)
            )
            demo = await join_owned(preparation)
            if self.display is not None and self.closed:
                raise RuntimeFailure(503, "runtime is closing")
            self.demo = demo
            self.sources[self.demo_id]["status"] = "ready"
            if self.display is not None:
                self.sources[self.demo_id].pop("on_demand", None)
                self.sources[self.demo_id]["label"] = self.sources[self.demo_id][
                    "label"
                ].removesuffix(" (on demand)")
        except asyncio.CancelledError:
            if self.display is not None:
                self.sources[self.demo_id].update(
                    {
                        "status": "unavailable",
                        "reasons": ["demo initialization cancelled"],
                    }
                )
            raise
        except Exception as exc:
            self.sources[self.demo_id].update(
                {
                    "status": "unavailable",
                    "reasons": [
                        "demo source unavailable"
                        if self.display is not None
                        else str(exc)
                    ],
                }
            )
        finally:
            self.demo_ready.set()

    async def _ensure_display_demo(self) -> None:
        if self.closed:
            raise RuntimeFailure(503, "runtime is closing")
        if self.demo_task is None:
            # Loop-owned publication precedes the first await: concurrent
            # admitted selections share exactly one preparation and its result.
            self.sources[self.demo_id]["status"] = "loading"
            self.demo_task = asyncio.create_task(self._load_demo())
        await join_owned(self.demo_task)
        if self.closed:
            raise RuntimeFailure(503, "runtime is closing")
        source = self.source(self.demo_id)
        if source["status"] != "ready" or self.demo is None:
            raise RuntimeFailure(503, "demo source is unavailable")

    async def _load_sources(self) -> None:
        # Ordinary runtimes retain their demo-first startup and completion task.
        await self._load_demo()
        await self._load_captures()

    async def _load_captures(self) -> None:
        for path in self.capture_paths:
            source_id = uuid4().hex
            source: SourceStatus = {
                "id": source_id,
                "mode": "replay",
                "label": path.name,
                "status": "loading",
                "synthetic": False,
                "recording": True,
                "duration_ns": None,
                "streams": 0,
                "reasons": [],
            }
            if self.display is not None:
                source["display_only"] = True
                source["label"] = "Read-only offline replay"
            self.sources[source_id] = source
            try:
                manifest, identity = await self._catalog_work(
                    self._capture_descriptor, path
                )
                self.capture_descriptors[source_id] = (manifest, identity)
                self.capture_map[source_id] = path
                source.update(
                    {
                        "status": "ready",
                        "streams": len(manifest.streams),
                        "synthetic": is_synthetic_recording(manifest),
                    }
                )
                instruments = {}
                for spec in manifest.streams:
                    instrument_id = str(spec.instrument.instrument_id)
                    if instrument_id not in instruments or spec.key.channel == "book":
                        instruments[instrument_id] = spec.instrument
                self.source_instruments[source_id] = tuple(instruments.values())
                self.instruments.update(instruments)
            except Exception as exc:
                source.update(
                    {
                        "status": "unavailable",
                        "reasons": [
                            "replay source unavailable"
                            if self.display is not None
                            else str(exc)
                        ],
                    }
                )

    async def refresh_listings(self, venue: str) -> dict[str, str | int]:
        display = self.display
        if display is None:
            raise RuntimeFailure(403, "display operation not allowed")
        if not isinstance(venue, str) or venue not in display.venues:
            raise RuntimeFailure(422, "invalid display venue")
        async with self.session_lock:
            if self.closed:
                raise RuntimeFailure(503, "runtime is closing")
            if (
                self._listing_refresh_task is not None
                or self.reservations
                or any(session.mode == "live" for session in self.sessions.values())
                or display._listings_owned()
            ):
                raise RuntimeFailure(409, "display listings require idle live owners")
            task = asyncio.create_task(display.refresh_listings(venue))
            self._listing_refresh_task = task
        try:
            return await join_owned(task)
        except PublicTransportError as exc:
            raise RuntimeFailure(
                429
                if exc.reason == "rate_limited"
                else 409
                if exc.reason == "discovery_in_progress"
                else 503,
                {
                    "rate_limited": "display listings throttled",
                    "discovery_in_progress": "display listings refresh in progress",
                    "metadata_capacity": "display listings capacity reached",
                    "metadata_invalid": "display listings metadata rejected",
                    "blocked": "display listings authority unavailable",
                    "expired": "display listings authority unavailable",
                    "exhausted": "display listings authority unavailable",
                    "closed": "display listings authority unavailable",
                }.get(exc.reason, "display listings unavailable"),
            ) from exc
        finally:
            self._publish_live_catalog()
            self._listing_refresh_task = None

    async def create(
        self,
        mode: str | None = None,
        source_id: str | None = None,
        instrument_id: str | None = None,
    ) -> ClientSession:
        mode = mode or ("live" if self.display is not None else "demo")
        self._require_display_live(mode, (instrument_id,))
        if self.display is not None and mode == "live" and instrument_id is None:
            instrument_id = self.display.primary
        source_id = source_id or (self.demo_id if mode == "demo" else "live")
        source = self.source(source_id)
        if source["mode"] != mode:
            raise RuntimeFailure(422, "source mode mismatch")
        on_demand_demo = self.display is not None and mode == "demo"
        if source["status"] == "loading" and mode == "demo" and not on_demand_demo:
            await self.demo_ready.wait()
            source = self.source(source_id)
        if source["status"] != "ready" and not (
            on_demand_demo and source["status"] == "loading"
        ):
            raise RuntimeFailure(503, "; ".join(source["reasons"]) or source["status"])
        async with self.session_lock:
            if mode == "live" and self._listing_refresh_task is not None:
                raise RuntimeFailure(409, "display listings refresh in progress")
            if (
                self.closed
                or len(self.sessions) + self.reservations >= self.max_sessions
            ):
                raise RuntimeFailure(503, "terminal session capacity reached")
            session = ClientSession(self, mode, source_id)
            initializer = asyncio.current_task()
            if initializer is None:
                raise RuntimeError("session initialization requires an asyncio task")
            self.initializers.add(initializer)
            self.reservations += 1
        try:
            async with session.actions:
                if on_demand_demo:
                    # Reserve capacity and register cancellation ownership before
                    # starting expensive work. A refused owner never builds it.
                    await self._ensure_display_demo()
                if mode == "live":
                    if not instrument_id:
                        raise RuntimeFailure(
                            422, "live requires an exact instrument ID"
                        )
                    await self._select_live(session, instrument_id)
                    if self.display is not None:
                        self._require_display_live(mode, (instrument_id,))
                        starters = tuple(
                            identity
                            for identity in self.display.starter_ids
                            if self._display_denial(mode, identity) is None
                        )
                        await self.display.monitor.replace(
                            session.id, self.display.resolve(starters)
                        )
                else:
                    source_reader = (
                        self.demo if mode == "demo" else self.capture_map[source_id]
                    )
                    if source_reader is None:
                        raise RuntimeFailure(503, "demo source is unavailable")
                    await session.work(
                        session._initialize_replay,
                        source_reader,
                        None if mode == "demo" else self.capture_descriptors[source_id],
                        instrument_id,
                    )
                async with self.session_lock:
                    if self.closed:
                        raise RuntimeFailure(503, "runtime is closing")
                    self._require_display_live(mode, (instrument_id,))
                    session.last_access = time.monotonic()
                    self.sessions[session.id] = session
            return session
        except BaseException:
            cleanup = asyncio.create_task(session.close())
            await join_owned(cleanup)
            raise
        finally:
            # Loop-owned counters retire without a cancellation point.
            self.initializers.discard(initializer)
            self.reservations -= 1

    def get(self, session_id: str) -> ClientSession:
        session = self.sessions.get(session_id)
        if session is None or session.closed:
            raise RuntimeFailure(404, "unknown session")
        session.last_access = time.monotonic()
        return session

    def _live_keys(self, instrument_id: str, scope: str = "market"):
        self._require_display_live("live", (instrument_id,))
        if self.registry is None:
            raise RuntimeFailure(503, "live registry is unavailable")
        catalog = self.registry.catalog
        if self.display is not None:
            try:
                (instrument,) = self.display.resolve((instrument_id,))
            except ValueError as exc:
                raise RuntimeFailure(422, "instrument unavailable for display") from exc
        else:
            instrument = catalog.instruments.get(instrument_id)
        if self.display is not None and instrument.api_family == "advanced-cde":
            raise RuntimeFailure(422, "Coinbase CDE is quote-only")
        if instrument.data_access in ("blocked", "unsupported"):
            raise ValueError("data_" + instrument.data_access)
        if not instrument.streamable:
            raise ValueError("product_" + instrument.status)
        adapter = catalog.adapter(instrument.venue)
        keys = frozenset(
            catalog.canonical_key(
                SubscriptionKey.for_instrument(instrument, channel=channel), instrument
            )
            for channel in (
                ("book", "trades") if scope == "market" else ("reference", "context")
            )
        )
        for key in keys:
            adapter.capabilities(instrument, key)
        return keys

    async def _release_peers(self, session):
        async def release():
            for identity, (client, _streams) in tuple(session.peers.items()):
                if self.registry is not None:
                    await self.registry.release_client(client)
                del session.peers[identity]

        await join_owned(asyncio.create_task(release()))

    async def _action_frame(
        self, session: ClientSession, instrument_ids: Iterable[str | None] = ()
    ):
        frame = await session.frame()
        self._require_display_live(session.mode, instrument_ids)
        return frame

    async def watch(
        self,
        session: ClientSession,
        generation: str,
        instrument_ids: list[str] | tuple[str, ...],
    ) -> dict[str, object]:
        if str(session.generation) != generation:
            raise RuntimeFailure(409, "obsolete session generation")
        session.check(generation)
        if self.sessions.get(session.id) is not session:
            raise RuntimeFailure(404, "unknown session")
        if self.display is None or session.mode != "live":
            raise RuntimeFailure(422, "quote watches require a live display session")
        if not isinstance(instrument_ids, (list, tuple)) or len(instrument_ids) > 48:
            raise RuntimeFailure(422, "invalid quote watch set")
        self._require_display_live(session.mode, instrument_ids)
        try:
            instruments = self.display.resolve(instrument_ids)
            await self.display.monitor.replace(session.id, instruments)
        except ValueError as exc:
            raise RuntimeFailure(422, "invalid quote watch set") from exc
        return await self._action_frame(session, instrument_ids)

    async def compare(
        self, session, generation, instrument_id, enabled, scope="market"
    ):
        session.check(generation)
        self._require_display_live(session.mode, (instrument_id,) if enabled else ())
        if session.mode != "live" or self.registry is None:
            raise RuntimeFailure(422, "comparisons require a live session")
        if scope not in ("market", "context"):
            raise RuntimeFailure(422, "invalid comparison scope")
        if scope == "market" and instrument_id == session.instrument_id:
            raise RuntimeFailure(422, "primary is not an optional comparison")
        identity = (scope, instrument_id)
        if enabled == (identity in session.peers):
            return await self._action_frame(
                session, (instrument_id,) if enabled else ()
            )
        if enabled and sum(item[0] == scope for item in session.peers) >= (
            1 if self.display is not None else 15 if scope == "market" else 8
        ):
            raise RuntimeFailure(429, "comparison capacity reached")
        keys = self._live_keys(instrument_id, scope) if enabled else frozenset()
        if enabled and (
            session.live_queue.qsize() + session.live_inflight >= PEER_QUEUE_COUNT
            or session.live_bytes >= PEER_QUEUE_BYTES
        ):
            raise RuntimeFailure(429, "comparison analytical headroom unavailable")
        registry = self.registry
        if not enabled:

            async def remove():
                client, departed = session.peers[identity]
                # Publish the exact admitted cut before filtering or yielding to
                # the in-flight owner. Later primary traffic must not advance
                # Paper against a departing peer's cached execution inputs.
                frontier = session.live_admitted
                removed = frozenset(spec.key for spec in departed)
                session.peer_departure = (frontier, removed)
                session.removing_stream_ids = frozenset(
                    spec.stream_id for spec in departed
                )
                if session.live_task is not None:
                    session.live_task.cancel()
                    await join_owned(
                        asyncio.gather(session.live_task, return_exceptions=True)
                    )
                try:
                    async with session.lock:
                        session.check(generation)
                        # Join only the prefix accepted before admission closed;
                        # later primary deliveries belong after the Paper cut.
                        while session.live_processed < frontier:
                            batch = session._take_live_batch(
                                session.live_queue.get_nowait(),
                                min(32, frontier - session.live_processed),
                            )
                            await session._consume_live_batch(batch, True)
                        streams = tuple(
                            spec for spec in session.streams if spec.key not in removed
                        )
                        await session.work(session._replace_live_streams, streams)
                        session.live_keys = frozenset(spec.key for spec in streams)
                        session.live_stream_ids = frozenset(
                            spec.stream_id for spec in streams
                        )
                        session.live_stream_keys = {
                            spec.stream_id: spec.key for spec in streams
                        }
                        for spec in departed:
                            session.last_offered.pop(spec.stream_id, None)
                            session.peer_failures.pop(spec.key, None)
                            session.peer_settled.discard(spec.key)
                            session.peer_loss_frontiers.pop(spec.key, None)
                        del session.peers[identity]
                finally:
                    session.removing_stream_ids = frozenset()
                    if session.status == "live" and not session.closed:
                        session.live_task = asyncio.create_task(session.consume_live())
                await registry.release_client(client)

            await join_owned(asyncio.create_task(remove()))
            return await self._action_frame(session)
        client = ClientId(session.id + "-" + uuid4().hex)

        async def initialize(leases):
            async with session.lock:
                session.check(generation)
                self._require_display_live(session.mode, (instrument_id,))
                added = tuple(registry.describe(lease) for lease in leases)
                streams = session.streams + added
                baseline = tuple(book for book in registry.books() if book.key in keys)
                # A shared hot worker is not gated by start_after_commit. Sample
                # its baseline and open the exact bounded admission fence in one
                # loop turn, before registration yields to the analytical worker.
                session.live_keys = frozenset(spec.key for spec in streams)
                session.live_stream_ids = frozenset(spec.stream_id for spec in streams)
                session.live_stream_keys = {
                    spec.stream_id: spec.key for spec in streams
                }
                await session.work(session._replace_live_streams, streams, baseline)
                session.peers[identity] = (client, added)

        try:
            # New workers cannot emit before analytical registration. Joining an
            # existing worker starts at its confirmed current baseline, never its
            # other owner's historical tape. No physical wait holds the owner lock.
            await join_owned(
                asyncio.create_task(
                    registry.replace(
                        client, keys, 1, on_commit=initialize, start_after_commit=True
                    )
                )
            )
        except BaseException:

            async def cleanup():
                async with session.lock:
                    streams = tuple(
                        spec for spec in session.streams if spec.key not in keys
                    )
                    await session.work(session._replace_live_streams, streams)
                    session.live_keys = frozenset(spec.key for spec in streams)
                    session.live_stream_ids = frozenset(
                        spec.stream_id for spec in streams
                    )
                    session.live_stream_keys = {
                        spec.stream_id: spec.key for spec in streams
                    }
                    session.peers.pop(identity, None)
                await registry.release_client(client)

            await join_owned(asyncio.create_task(cleanup()))
            raise
        return await self._action_frame(session, (instrument_id,))

    async def _select_live(self, session: ClientSession, instrument_id: str) -> None:
        if self.registry is None:
            raise RuntimeFailure(503, "live registry is unavailable")
        registry = self.registry
        keys = self._live_keys(instrument_id)
        session.primary_keys = keys
        session.paper_keys = keys
        session.live_keys = keys
        session.live_stream_keys = {}
        session.error = None
        session.status = "loading"

        def bootstrap(
            events: tuple[EventEnvelope, ...], books: tuple[Book, ...]
        ) -> None:
            if session.closed or session.status in ("unavailable", "error"):
                return
            selected = tuple(event for event in events if event.key in keys)
            if not selected:
                return
            session.live_stream_keys.update(
                (event.stream_id, event.key) for event in selected
            )
            session._enqueue_live(selected, books)

        # Subscribe and sample the already-completed boundary without an await.
        # This is not a pre-publication callback read or a deferred book sample.
        unsubscribe_bootstrap = registry.subscribe_processed(bootstrap)
        session.unsubscribe = unsubscribe_bootstrap
        baseline = tuple(book for book in self.registry.books() if book.key in keys)
        baseline_owners = {
            status.key: status.stream_id
            for status in self.registry.snapshot()
            if status.key in keys
        }
        session.live_stream_keys.update(
            (stream_id, key) for key, stream_id in baseline_owners.items()
        )
        bootstrap_task: asyncio.Task[None] | None = None

        async def initialize(leases: tuple[SubscriptionLease, ...]) -> None:
            nonlocal bootstrap_task
            self._require_display_live(session.mode, (instrument_id,))
            streams = tuple(registry.describe(lease) for lease in leases)
            session.live_stream_ids = frozenset(spec.stream_id for spec in streams)
            session.live_stream_keys = {spec.stream_id: spec.key for spec in streams}
            current_owners = {spec.key: spec.stream_id for spec in streams}
            owned_baseline = tuple(
                book
                for book in baseline
                if baseline_owners.get(book.key) == current_owners.get(book.key)
            )
            if session.status in ("unavailable", "error"):
                raise RuntimeFailure(
                    503, session._error_detail("live bootstrap unavailable")
                )
            await session.work(
                session._initialize_live,
                streams,
                instrument_id,
                owned_baseline,
                registry.clock_id,
            )
            if session.status in ("unavailable", "error"):
                raise RuntimeFailure(
                    503, session._error_detail("live bootstrap unavailable")
                )
            unsubscribe_bootstrap()
            session.unsubscribe = registry.subscribe_processed(session.offer)
            bootstrap_task = asyncio.create_task(session.consume_live(bootstrap=True))
            # Bootstrap delivery is already attached and draining while the last
            # peer collector closes, including a reselection of the same primary.
            await self._release_peers(session)

        try:
            await session._finish_live_loss()
            await session.work(session._retain_live_observation, keys)
            try:
                await join_owned(
                    asyncio.create_task(
                        registry.replace(
                            ClientId(session.id),
                            keys,
                            session.generation,
                            on_commit=initialize,
                        )
                    )
                )
            finally:
                if bootstrap_task is not None:
                    bootstrap_task.cancel()
                    await join_owned(
                        asyncio.gather(bootstrap_task, return_exceptions=True)
                    )
            if session.status in ("unavailable", "error"):
                raise RuntimeFailure(
                    503, session._error_detail("live bootstrap unavailable")
                )
            remaining = session.live_queue.qsize()
            while remaining:
                batch = session._take_live_batch(
                    session.live_queue.get_nowait(), min(32, remaining)
                )
                remaining -= len(batch)
                try:
                    session.telemetry["queue_wait_ms"] = (
                        time.monotonic_ns() - batch[0][2]
                    ) / 1_000_000
                    await session.work(session._apply_live_batch, batch, True)
                finally:
                    session._release_live_batch(batch)
            if session.status == "unavailable":
                raise RuntimeFailure(
                    503, session._error_detail("live bootstrap unavailable")
                )
            self._require_display_live(session.mode, (instrument_id,))
            session.telemetry["queue_depth"] = session.live_queue.qsize()
            session.status = "live"
            session.live_task = asyncio.create_task(session.consume_live())
        except BaseException:
            if session.unsubscribe is not None:
                session.unsubscribe()
                session.unsubscribe = None

            async def cleanup():
                await session.work(
                    session._freeze_live_loss,
                    session.live_loss
                    or ("analytical_selection_failed", session.live_clock.reading),
                )
                await registry.release_client(ClientId(session.id))

            await join_owned(asyncio.create_task(cleanup()))
            raise

    async def market_data(self, request):
        session = self.get(request.session_id)
        session.check(request.generation)
        self._require_display_live(session.mode, (session.instrument_id,))
        async with session.activity(), session.actions:
            async with session.lock:
                session.check(request.generation)
                self._require_display_live(session.mode, (session.instrument_id,))
                if session.mode != "live":
                    # Replay readers and their iterators remain thread-affine.
                    return await session.work(market_data, session, request)
                snapshot = await session.work(live_market_snapshot, session)
                if self.display is not None:
                    budget = self.display.transport.status()
                    self._require_display_live(session.mode, (session.instrument_id,))
                    if budget["blocked"]:
                        snapshot = replace(
                            snapshot,
                            streams=tuple(
                                spec
                                for spec in snapshot.streams
                                if self._display_denial(
                                    session.mode,
                                    str(spec.instrument.instrument_id),
                                    budget=budget,
                                )
                                is None
                            ),
                        )
            # One bounded frozen prefix per session action. Neither the native
            # owner nor its lock waits for paging, valuation, or DTO projection.
            result = await self._catalog_work(snapshot.query, request)
            async with session.lock:
                session.check(request.generation)
                self._require_display_live(
                    session.mode,
                    (str(spec.instrument.instrument_id) for spec in snapshot.streams),
                )
                return result

    async def recording_action(self, request, *, stop=False):
        self._require_writable()
        assert self.captures is not None
        session = self.get(request.session_id)
        # Lifecycle actions pin the selection/generation through attachment and
        # cancellation joining. Capture only reads that frozen selection; it
        # does not access the worker-owned observers. Never hold their lock over
        # recorder disk work or collector reconnect/drain: live delivery must
        # continue throughout both capture boundaries.
        async with session.activity(), session.actions:
            if stop:
                # A failed live feed must still be stoppable and durable.
                if session.closed or str(session.generation) != request.generation:
                    raise RuntimeFailure(409, "obsolete session generation")
            else:
                session.check(request.generation)
            operation = (
                self.captures.stop(session, request.id)
                if stop
                else self.captures.start(session, request.scope)
            )
            task = asyncio.create_task(operation)
            result = await join_owned(task)
            if str(session.generation) != request.generation:
                raise RuntimeFailure(409, "obsolete session generation")
            return result

    async def candles(self, request):
        if self.display is not None and any(
            identity.startswith("coinbase:advanced-cde:perpetual:")
            for identity in request.instrument_ids
        ):
            raise RuntimeFailure(422, "Coinbase CDE is quote-only")
        if self.display is not None and request.before_ns is not None:
            raise RuntimeFailure(422, "older venue history unavailable in display mode")
        session = self.get(request.session_id)
        session.check_candles(request.generation, request.source)
        if request.source == "venue_ohlcv" and session.mode != "live":
            raise RuntimeFailure(422, "venue history requires an exact live selection")
        if request.before_ns is not None and request.source != "venue_ohlcv":
            raise RuntimeFailure(422, "older history requires venue_ohlcv")
        async with session.activity():
            async with session.actions, session.lock:
                session.check_candles(request.generation, request.source)
                self._require_display_live(session.mode, request.instrument_ids)
                candle_input = partial(
                    session._candle_input,
                    request.interval,
                    request.limit,
                    request.instrument_ids,
                    request.source,
                )
                # Venue input reads only pinned immutable metadata under the
                # lifecycle locks, not the analytical worker or replay reader.
                # Observed candles still require that worker's ownership checks.
                identity, instrument, local = (
                    candle_input()
                    if request.source == "venue_ohlcv"
                    else await session.work(candle_input)
                )
            # No observer or lifecycle lock is held over public HTTP. Source
            # replacement and live book delivery remain independent of candles.
            if local is not None:
                result = local
            elif self.display is not None:
                try:
                    result = await self.display.venue_candles(
                        self.candle_service,
                        instrument,
                        request.interval,
                        request.limit,
                        before_ns=request.before_ns,
                    )
                except PublicTransportError as exc:
                    self._require_display_live(session.mode, (session.instrument_id,))
                    raise RuntimeFailure(503, "display_unavailable") from exc
            else:
                result = await self.candle_service.query(
                    instrument,
                    request.interval,
                    request.limit,
                    before_ns=request.before_ns,
                )
            async with session.actions, session.lock:
                session.check_candles(request.generation, request.source)
                self._require_display_live(session.mode, request.instrument_ids)
                current = next(
                    (
                        spec.instrument
                        for spec in session.streams
                        if spec.key == session.key
                    ),
                    None,
                )
                if identity != (
                    session.mode,
                    session.source_id,
                    session.source_identity,
                    session.key,
                    current,
                ):
                    raise RuntimeFailure(409, "candle source changed during query")
                return {
                    **result,
                    "session_id": session.id,
                    "generation": str(session.generation),
                    "source_identity": session.source_identity,
                }

    async def select(self, session, generation, instrument_id):
        if str(session.generation) != generation:
            raise RuntimeFailure(409, "obsolete session generation")
        self._require_display_live(session.mode, (instrument_id,))
        if session.closed or session.status in ("loading", "seeking"):
            raise RuntimeFailure(409, "session is not selectable")
        if session.replay is not None and session.replay.failed:
            raise RuntimeFailure(409, "failed replay requires explicit seek or reset")
        if session.mode == "live":
            if self.registry is None:
                raise RuntimeFailure(503, "live registry is unavailable")
            self._live_keys(instrument_id)
        elif (
            sum(
                spec.key.channel == "book"
                and str(spec.instrument.instrument_id) == instrument_id
                for spec in session.streams
            )
            != 1
        ):
            raise RuntimeFailure(
                422, "instrument has no unique book reconstruction key"
            )
        try:
            await session.stop_play()
            if session.live_task:
                session.live_task.cancel()
                await join_owned(
                    asyncio.gather(session.live_task, return_exceptions=True)
                )
            async with session.lock:
                session.generation += 1
                session.pending_acks.clear()
                session.pending_views.clear()
                session.completed_view = None
                if session.mode == "live":
                    # No await between retiring the old sink and installing the
                    # bootstrap sink. Any admitted backlog is an explicit gap,
                    # never silently reinterpreted as a complete current baseline.
                    if not session.live_queue.empty() and session.live_loss is None:
                        session.live_loss = (
                            "analytical_reselection_gap",
                            session.live_clock.reading,
                        )
                    if session.unsubscribe:
                        session.unsubscribe()
                        session.unsubscribe = None
                    session._clear_live_queue()
                    session.status = "loading"
                    await self._select_live(session, instrument_id)
                else:
                    session.status = "seeking"
                    await session.work(session.choose, instrument_id)
                    session.status = "paused"
                    session.error = None
        except BaseException as exc:
            session.status, session.error = "error", str(exc) or "selection cancelled"
            session.completed_view = None
            raise
        return await self._action_frame(session, (instrument_id,))

    async def remove(
        self, session_id: str, *, idle_before: float | None = None
    ) -> None:
        session = self.sessions.get(session_id)
        if session is None:
            return
        if idle_before is not None and (
            session.actions.locked()
            or session.lock.locked()
            or session.active_requests
            or session.active_work
        ):
            return
        async with session.actions:
            if idle_before is not None and (
                session.socket_attached
                or session.last_access >= idle_before
                or session.lock.locked()
                or session.active_requests
                or session.active_work
            ):
                return
            if self.sessions.get(session_id) is not session:
                return
            self.sessions.pop(session_id)
            cleanup = asyncio.create_task(session.close())
            await join_owned(cleanup)

    async def _reap(self) -> None:
        while True:
            await asyncio.sleep(min(10, self.orphan_seconds))
            cutoff = time.monotonic() - self.orphan_seconds
            for session in tuple(self.sessions.values()):
                if not session.socket_attached and session.last_access < cutoff:
                    await self.remove(session.id, idle_before=cutoff)

    async def close(self) -> None:
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
        await join_owned(self._close_task)

    async def _close(self) -> None:
        try:
            await self._close_runtime()
        finally:
            try:
                if self.display is not None:
                    await self.display.close()
            finally:
                self.catalog_executor.shutdown(wait=True, cancel_futures=True)
                self.visual_executor.shutdown(wait=True, cancel_futures=True)
                if self._temporary_state is not None:
                    self._temporary_state.cleanup()

    async def _close_runtime(self) -> None:
        self.closed = True
        if self._listing_refresh_task is not None:
            self._listing_refresh_task.cancel()
            await join_owned(
                asyncio.gather(self._listing_refresh_task, return_exceptions=True)
            )
        initializers = tuple(self.initializers)
        for task in initializers:
            task.cancel()
        await join_owned(asyncio.gather(*initializers, return_exceptions=True))
        if self.metadata_task:
            self.metadata_task.cancel()
            await join_owned(asyncio.gather(self.metadata_task, return_exceptions=True))
        if self.reaper:
            self.reaper.cancel()
            await join_owned(asyncio.gather(self.reaper, return_exceptions=True))
        if self.demo_task:
            self.demo_task.cancel()
            await join_owned(asyncio.gather(self.demo_task, return_exceptions=True))
        if self._capture_task:
            self._capture_task.cancel()
            await join_owned(asyncio.gather(self._capture_task, return_exceptions=True))
        results = await join_owned(
            asyncio.gather(
                *(self.remove(session_id) for session_id in tuple(self.sessions)),
                return_exceptions=self.display is not None,
            )
        )
        if self.captures is not None:
            await self.captures.close()
        if self.registry is not None and self.owns_registry:
            await self.registry.close()
        if self._paper_history_store is not None:
            await self._catalog_work(self._close_paper_history)
        for result in results:
            if isinstance(result, BaseException):
                raise result
