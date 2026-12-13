"""Bounded, receive-time public-market analytics shared by live and replay."""

from __future__ import annotations

from bisect import bisect_right
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from hashlib import sha256
from typing import TYPE_CHECKING

from .book import Book
from .events import (
    BookUpdate,
    Control,
    EventEnvelope,
    EventEnvelopeRef,
    Gap,
    StreamId,
    SubscriptionKey,
    Trade,
)
from .instruments import Instrument
from .precision import (
    DECIMAL_CONTEXT,
    DERIVED_DECIMAL_POLICY,
    decimal,
    nonnegative_int,
    text,
)
from .quality import (
    ClockReading,
    Eligibility,
    EligibilityPolicy,
    Quality,
    TradeEvidence,
    evaluate,
    evaluate_trades,
)
from .wire import dumps, loads

if TYPE_CHECKING:
    from .recording import RecordedBatch, StreamSpec
    from .replay import ReplayClock

ZERO = Decimal(0)


@dataclass(frozen=True)
class AnalyticsConfig:
    window_ns: int = 60_000_000_000
    retention_ns: int = 300_000_000_000
    max_trades: int = 20_000
    max_book_samples: int = 20_000
    max_display_events: int = 20_000
    max_display_levels: int = 100
    max_references: int = 32
    tape_limit: int = 100
    depth_bps: tuple[Decimal, ...] = (Decimal(5), Decimal(10), Decimal(25), Decimal(50))
    persistence_ns: int = 5_000_000_000
    evidence_min_base: Decimal = Decimal("0.00000001")
    policy: EligibilityPolicy = EligibilityPolicy()

    def __post_init__(self):
        for name in (
            "window_ns",
            "retention_ns",
            "max_trades",
            "max_book_samples",
            "max_display_events",
            "max_display_levels",
            "max_references",
            "tape_limit",
            "persistence_ns",
        ):
            if nonnegative_int(getattr(self, name)) == 0:
                raise ValueError("analytics bounds must be positive")
        if self.retention_ns < self.window_ns or self.tape_limit > self.max_trades:
            raise ValueError("insufficient analytics retention")
        bands = tuple(decimal(v, positive=True) for v in self.depth_bps)
        if (
            not bands
            or len(bands) > 32
            or len(set(bands)) != len(bands)
            or max(bands) >= 10000
        ):
            raise ValueError("invalid depth bands")
        object.__setattr__(self, "depth_bps", bands)
        object.__setattr__(
            self, "evidence_min_base", decimal(self.evidence_min_base, positive=True)
        )


@dataclass(frozen=True)
class MetricWindow:
    start_mono_ns: int
    end_mono_ns: int
    clock_id: str
    definition: str = "receive_time_(start,end]"

    def __post_init__(self):
        nonnegative_int(self.start_mono_ns)
        nonnegative_int(self.end_mono_ns)
        if self.start_mono_ns > self.end_mono_ns:
            raise ValueError("inverted metric window")
        text(self.clock_id)
        text(self.definition)


@dataclass(frozen=True)
class MetricResult:
    name: str
    value: Decimal | None
    unit: str
    instrument_id: str
    venue: str
    asof: EventEnvelopeRef | None
    window: MetricWindow
    quality: Quality | TradeEvidence | None
    eligibility: Eligibility
    formula_version: str
    config_hash: str
    references: tuple[EventEnvelopeRef, ...] = ()
    trade_evidence: TradeEvidence | None = None
    trade_eligibility: Eligibility | None = None
    trade_references: tuple[EventEnvelopeRef, ...] = ()

    def __post_init__(self):
        if self.value is not None:
            object.__setattr__(
                self, "value", decimal(self.value, policy=DERIVED_DECIMAL_POLICY)
            )
        if not self.eligibility.eligible and self.value is not None:
            raise ValueError("ineligible metric cannot carry a value")
        object.__setattr__(self, "references", tuple(self.references))
        object.__setattr__(self, "trade_references", tuple(self.trade_references))

    @property
    def reasons(self) -> tuple[str, ...]:
        return self.eligibility.reasons


@dataclass(frozen=True)
class TapePrint:
    trade: Trade
    asof: EventEnvelopeRef
    stream_id: str
    base_quantity: Decimal | None
    quote_notional: Decimal | None

    def __post_init__(self):
        for name in ("base_quantity", "quote_notional"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(
                    self,
                    name,
                    decimal(value, nonnegative=True, policy=DERIVED_DECIMAL_POLICY),
                )


@dataclass(frozen=True)
class ProfileLevel:
    price: Decimal
    buy_base: Decimal
    sell_base: Decimal
    unknown_base: Decimal
    quote_notional: Decimal

    def __post_init__(self):
        for name in (
            "price",
            "buy_base",
            "sell_base",
            "unknown_base",
            "quote_notional",
        ):
            object.__setattr__(
                self,
                name,
                decimal(
                    getattr(self, name), nonnegative=True, policy=DERIVED_DECIMAL_POLICY
                ),
            )


@dataclass(frozen=True)
class DisplayEvidence:
    side: str
    price: Decimal
    kind: str
    quantity: Decimal
    start_mono_ns: int
    end_mono_ns: int
    references: tuple[EventEnvelopeRef, ...]

    def __post_init__(self):
        for name in ("price", "quantity"):
            object.__setattr__(
                self,
                name,
                decimal(
                    getattr(self, name), nonnegative=True, policy=DERIVED_DECIMAL_POLICY
                ),
            )
        nonnegative_int(self.start_mono_ns)
        nonnegative_int(self.end_mono_ns)
        if self.start_mono_ns > self.end_mono_ns:
            raise ValueError("inverted displayed evidence interval")
        if self.side not in ("bid", "ask"):
            raise ValueError("invalid displayed side")
        if self.kind not in (
            "displayed_persistence",
            "displayed_depletion",
            "displayed_replenishment",
        ):
            raise ValueError("invalid displayed evidence kind")
        object.__setattr__(self, "references", tuple(self.references))


@dataclass(frozen=True)
class AnalyticsSnapshot:
    instrument_id: str
    key: SubscriptionKey | None
    asof: EventEnvelopeRef | None
    metrics: tuple[MetricResult, ...]
    tape: tuple[TapePrint, ...]
    profile: tuple[ProfileLevel, ...]
    display_evidence: tuple[DisplayEvidence, ...]
    reasons: tuple[str, ...]

    def __post_init__(self):
        for name in ("metrics", "tape", "profile", "display_evidence", "reasons"):
            object.__setattr__(self, name, tuple(getattr(self, name)))


@dataclass(frozen=True)
class BookSample:
    asof: EventEnvelopeRef
    value: Decimal
    kind: str

    def __post_init__(self):
        object.__setattr__(
            self, "value", decimal(self.value, policy=DERIVED_DECIMAL_POLICY)
        )


@dataclass(frozen=True)
class BookAnalyticsState:
    key: SubscriptionKey
    book: Book | None
    anchor: int | None
    samples: tuple[BookSample, ...]
    display: tuple[DisplayEvidence, ...]
    standing: tuple[DisplayEvidence, ...]
    overflow_until: int
    display_overflow_until: int

    def __post_init__(self):
        if self.anchor is not None:
            nonnegative_int(self.anchor)
        nonnegative_int(self.overflow_until)
        nonnegative_int(self.display_overflow_until)
        for name in ("samples", "display", "standing"):
            object.__setattr__(self, name, tuple(getattr(self, name)))


@dataclass(frozen=True)
class TradeAnalyticsState:
    stream_id: str
    evidence: TradeEvidence | None
    asof: EventEnvelopeRef | None
    tape: tuple[TapePrint, ...]
    overflow_until: int
    source_identity: tuple[str, str, str, int] | None
    dedup_keys: tuple[str, ...]

    def __post_init__(self):
        nonnegative_int(self.overflow_until)
        object.__setattr__(self, "tape", tuple(self.tape))
        object.__setattr__(self, "dedup_keys", tuple(self.dedup_keys))
        if self.source_identity is not None:
            object.__setattr__(self, "source_identity", tuple(self.source_identity))


@dataclass(frozen=True)
class AnalyticsCheckpoint:
    version: str
    config_hash: str
    streams_hash: str
    delivery_index: int
    books: tuple[BookAnalyticsState, ...]
    trades: tuple[TradeAnalyticsState, ...]
    invalidated: tuple[tuple[SubscriptionKey, str], ...] = ()

    def __post_init__(self):
        nonnegative_int(self.delivery_index)
        object.__setattr__(self, "books", tuple(self.books))
        object.__setattr__(self, "trades", tuple(self.trades))
        object.__setattr__(self, "invalidated", tuple(self.invalidated))
        if len({key for key, _ in self.invalidated}) != len(self.invalidated):
            raise ValueError("duplicate invalidated analytics key")
        for _, reason in self.invalidated:
            text(reason)
        if len({s.key for s in self.books}) != len(self.books) or len(
            {s.stream_id for s in self.trades}
        ) != len(self.trades):
            raise ValueError("duplicate analytics checkpoint streams")


class _StandingEvidence:
    """Owner-only evolving evidence; public snapshots/checkpoints remain immutable."""

    __slots__ = (
        "side",
        "price",
        "quantity",
        "start_mono_ns",
        "end_mono_ns",
        "references",
    )

    def __init__(
        self,
        side: str,
        price: Decimal,
        quantity: Decimal,
        start_mono_ns: int,
        end_mono_ns: int,
        references: tuple[EventEnvelopeRef, ...],
    ):
        self.side, self.price, self.quantity = side, price, quantity
        self.start_mono_ns, self.end_mono_ns = start_mono_ns, end_mono_ns
        self.references = references

    def freeze(self) -> DisplayEvidence:
        return DisplayEvidence(
            self.side,
            self.price,
            "displayed_persistence",
            self.quantity,
            self.start_mono_ns,
            self.end_mono_ns,
            self.references,
        )


def _contains_price(book: Book, side: str, price: Decimal) -> bool:
    """Search validated sorted native levels without copying full-depth keys."""
    levels = book.bids if side == "bid" else book.asks
    low, high = 0, len(levels)
    while low < high:
        middle = (low + high) // 2
        candidate = levels[middle].price
        if candidate == price:
            return True
        if (candidate > price) == (side == "bid"):
            low = middle + 1
        else:
            high = middle
    return False


class _BookWindow:
    def __init__(self, key: SubscriptionKey) -> None:
        self.key = key
        self.book: Book | None = None
        self.anchor: int | None = None
        self.samples: deque[BookSample] = deque()
        self.display: deque[DisplayEvidence] = deque()
        self.standing: dict[tuple[str, Decimal], _StandingEvidence] = {}
        self.overflow_until = self.display_overflow_until = 0
        # Derived immutable evidence only; clock/eligibility gates remain per query.
        self.depth_totals: dict[
            tuple[Decimal, str], tuple[Decimal, Decimal, tuple[str, ...]]
        ] = {}
        self.frozen_standing: tuple[DisplayEvidence, ...] | None = None


class _TradeWindow:
    def __init__(self, stream_id: str) -> None:
        self.stream_id = stream_id
        self.evidence: TradeEvidence | None = None
        self.asof: EventEnvelopeRef | None = None
        self.tape: deque[TapePrint] = deque()
        # Epoch-scoped identity is independent of the rolling health/tape window.
        self.dedup_keys: deque[str] = deque()
        self.dedup_seen: set[str] = set()
        self.overflow_until = 0
        self.source_identity: tuple[str, str, str, int] | None = None


def _valuation(
    instrument: Instrument, price: Decimal, quantity: Decimal
) -> tuple[Decimal | None, Decimal | None]:
    # Contract metadata is explicit; reference_multiplier is never valuation.
    if instrument.quantity_unit == "base" and not instrument.inverse:
        base = quantity * instrument.contract_multiplier
    elif (
        instrument.contract_specification_source
        and instrument.contract_value_currency == instrument.base.asset_id
        and not instrument.inverse
    ):
        base = quantity * instrument.contract_multiplier
    elif (
        instrument.contract_specification_source
        and instrument.contract_value_currency == instrument.quote.asset_id
        and instrument.inverse
    ):
        quote = quantity * instrument.contract_multiplier
        return quote / price, quote
    else:
        return None, None
    return base, base * price


def _ofi(previous: Book, current: Book) -> Decimal:
    b0, a0, b, a = previous.bids[0], previous.asks[0], current.bids[0], current.asks[0]
    return (
        (b.quantity if b.price >= b0.price else ZERO)
        - (b0.quantity if b.price <= b0.price else ZERO)
        - (a.quantity if a.price <= a0.price else ZERO)
        + (a0.quantity if a.price >= a0.price else ZERO)
    )


class AnalyticsEngine:
    observer_id = "analytics"
    version = "2"

    _books: dict[SubscriptionKey, _BookWindow]
    _trades: dict[str, _TradeWindow]
    _invalidated: dict[SubscriptionKey, str]
    _admitted_batch: RecordedBatch | None
    _admitted: deque[TapePrint]

    def __init__(
        self,
        streams: tuple[StreamSpec, ...],
        config: AnalyticsConfig = AnalyticsConfig(),
    ):
        self.streams, self.config = tuple(streams), config
        if len({s.stream_id for s in self.streams}) != len(self.streams):
            raise ValueError("duplicate analytics stream")
        self._specs: dict[str, StreamSpec] = {s.stream_id: s for s in self.streams}
        # Fallback descriptors only label unavailable metrics; evidence always uses
        # its own stream's pinned descriptor, never another channel's version.
        self._fallback_instruments: dict[str, Instrument] = {}
        self._book_instruments: dict[SubscriptionKey, Instrument] = {}
        versions: dict[tuple[str, str], Instrument] = {}
        self._trade_streams: dict[str, list[StreamId]] = {}
        for spec in self.streams:
            instrument = spec.instrument
            identity = (instrument.instrument_id, instrument.metadata_version)
            if versions.setdefault(identity, instrument) != instrument:
                raise ValueError("ambiguous instrument metadata")
            self._fallback_instruments.setdefault(instrument.instrument_id, instrument)
            if spec.key.channel == "book":
                if (
                    self._book_instruments.setdefault(spec.key, instrument)
                    != instrument
                ):
                    raise ValueError("ambiguous book metadata")
            if spec.key.channel in ("trade", "trades"):
                self._trade_streams.setdefault(
                    spec.instrument.instrument_id, []
                ).append(spec.stream_id)
        self.config_hash = sha256(
            dumps(config, decimal_policy=DERIVED_DECIMAL_POLICY)
        ).hexdigest()
        self.streams_hash = sha256(
            dumps(
                tuple(
                    (
                        s.stream_id,
                        s.instrument,
                        s.key,
                        s.adapter_revision,
                        s.config_hash,
                        s.adapter_config,
                    )
                    for s in self.streams
                )
            )
        ).hexdigest()
        self.reset()

    def replace_streams(
        self, streams: tuple[StreamSpec, ...], *, baseline_books: tuple[Book, ...] = ()
    ) -> None:
        """Change live ownership without erasing unchanged native evidence.

        Recompute pinned descriptors and checkpoint identity through the ordinary
        constructor. A changed stream starts unobserved unless its exact owned
        baseline is supplied. Baselines restore current book state only, never a
        receipt, rolling sample, flow anchor or standing-size history. Unchanged
        windows retain their evidence; old checkpoints cannot cross stream sets.
        """
        if streams == self.streams:
            return
        replacement = AnalyticsEngine(streams, self.config)
        old_book_specs: dict[SubscriptionKey, dict[str, StreamSpec]] = {}
        new_book_specs: dict[SubscriptionKey, dict[str, StreamSpec]] = {}
        for stream_specs, grouped in (
            (self.streams, old_book_specs),
            (replacement.streams, new_book_specs),
        ):
            for spec in stream_specs:
                if spec.key.channel == "book":
                    grouped.setdefault(spec.key, {})[spec.stream_id] = spec
        if baseline_books:
            joined_keys = {
                key
                for key, specs in new_book_specs.items()
                if old_book_specs.get(key) != specs
            }
            replacement.initialize_books(
                tuple(book for book in baseline_books if book.key in joined_keys)
            )
        for key, specs in new_book_specs.items():
            if old_book_specs.get(key) == specs:
                replacement._books[key] = self._books[key]
                if key in self._invalidated:
                    replacement._invalidated[key] = self._invalidated[key]
        for stream_id in replacement._trades:
            if self._specs.get(stream_id) == replacement._specs[stream_id]:
                replacement._trades[stream_id] = self._trades[stream_id]
                key = replacement._specs[stream_id].key
                if key in self._invalidated:
                    replacement._invalidated[key] = self._invalidated[key]
        self.streams = replacement.streams
        self.streams_hash = replacement.streams_hash
        self._specs = replacement._specs
        self._fallback_instruments = replacement._fallback_instruments
        self._book_instruments = replacement._book_instruments
        self._trade_streams = replacement._trade_streams
        self._books = replacement._books
        self._trades = replacement._trades
        self._invalidated = replacement._invalidated
        self._admitted_batch = None
        self._admitted.clear()
        self._admitted_complete = True

    def invalidate_streams(self, keys: Iterable[SubscriptionKey], reason: str) -> None:
        """Freeze only lost analytical lanes at their accepted evidence frontier.

        A reconnect cannot repair a dropped prefix. Unchanged stream descriptors
        retain this failure across ownership edits and checkpoints; reset or a
        genuinely replaced descriptor starts a new observation period.
        """
        text(reason)
        affected = set(keys)
        for spec in self.streams:
            if spec.key not in affected or spec.key.channel not in (
                "book",
                "trade",
                "trades",
            ):
                continue
            self._invalidated.setdefault(spec.key, reason)
            state = self._trades.get(spec.stream_id)
            if state is not None and state.evidence is not None:
                state.evidence = replace(
                    state.evidence,
                    healthy=False,
                    established_mono_ns=None,
                    reason_codes=tuple(
                        dict.fromkeys(
                            (
                                *state.evidence.reason_codes,
                                "analytics_incomplete",
                                self._invalidated[spec.key],
                            )
                        )
                    ),
                )

    def reset(self) -> None:
        self._books = {
            s.key: _BookWindow(s.key) for s in self.streams if s.key.channel == "book"
        }
        self._trades = {
            s.stream_id: _TradeWindow(s.stream_id)
            for s in self.streams
            if s.key.channel in ("trade", "trades")
        }
        self._invalidated = {}
        self.delivery_index = 0
        self._admitted_batch = None
        self._admitted = deque(maxlen=self.config.max_trades)
        self._admitted_complete = True

    def admitted_tape(self, batch: RecordedBatch) -> tuple[TapePrint, ...]:
        """Already normalized/deduplicated prints admitted by this exact batch.

        This ephemeral owner-only view never reruns normalization and cannot
        return a previous delivery's prints after seek, restore, or replacement.
        The bound is the existing per-stream tape bound; consumers must inspect
        admitted_tape_complete before claiming full batch coverage.
        """
        if batch is not self._admitted_batch:
            return ()
        return tuple(self._admitted)

    def admitted_tape_complete(self, batch: RecordedBatch) -> bool:
        return batch is self._admitted_batch and self._admitted_complete

    def initialize_books(self, books: tuple[Book, ...]) -> None:
        """Install a live subscription baseline without inventing observed history.

        Call synchronously after subscribing to processed deliveries and before
        consuming their buffered batches. Unconfigured keys are ignored, as in
        on_batch; configured books retain their exact source quality/provenance.
        """
        if (
            self.delivery_index != 0
            or any(state.book is not None for state in self._books.values())
            or any(state.evidence is not None for state in self._trades.values())
        ):
            raise ValueError("book initialization requires a pristine observer")
        selected = tuple(
            book
            for book in books
            if book.key in self._books and book.key not in self._invalidated
        )
        if len({book.key for book in selected}) != len(selected):
            raise ValueError("duplicate initial book key")
        for book in selected:
            instrument = self._book_instruments[book.key]
            if (book.instrument_id, book.metadata_version) != (
                instrument.instrument_id,
                instrument.metadata_version,
            ):
                raise ValueError("initial book metadata mismatch")
        for book in selected:
            self._books[book.key].book = book

    def _trim(self, state: _BookWindow | _TradeWindow, now: int) -> None:
        cutoff = now - self.config.retention_ns
        if isinstance(state, _TradeWindow):
            while state.tape and state.tape[0].asof.receive_mono_ns <= cutoff:
                state.tape.popleft()
            while len(state.tape) > self.config.max_trades:
                removed = state.tape.popleft()
                if not removed.trade.is_subscription_history:
                    state.overflow_until = max(
                        state.overflow_until,
                        removed.asof.receive_mono_ns + self.config.window_ns,
                    )
        else:
            # Most deliveries only advance a peer's clock. The same head
            # timestamps and capacity tests decide whether either queue can trim.
            if (
                len(state.samples) <= self.config.max_book_samples
                and len(state.display) <= self.config.max_display_events
                and (
                    not state.samples or state.samples[0].asof.receive_mono_ns > cutoff
                )
                and (not state.display or state.display[0].end_mono_ns > cutoff)
            ):
                return

            def stamp(item: BookSample | DisplayEvidence) -> int:
                return (
                    item.asof.receive_mono_ns
                    if isinstance(item, BookSample)
                    else item.end_mono_ns
                )

            queues: tuple[
                tuple[deque[BookSample] | deque[DisplayEvidence], int, str], ...
            ] = (
                (state.samples, self.config.max_book_samples, "overflow_until"),
                (
                    state.display,
                    self.config.max_display_events,
                    "display_overflow_until",
                ),
            )
            for queue, maximum, attribute in queues:
                while queue and stamp(queue[0]) <= cutoff:
                    queue.popleft()
                while len(queue) > maximum:
                    removed_sample = queue.popleft()
                    setattr(
                        state,
                        attribute,
                        max(
                            getattr(state, attribute),
                            stamp(removed_sample) + self.config.window_ns,
                        ),
                    )

    def on_batch(
        self, batch: RecordedBatch, books: tuple[Book, ...], clock: ReplayClock
    ) -> None:
        if batch.delivery_index <= self.delivery_index:
            raise ValueError("analytics delivery must advance; reset before seek")
        self._admitted_batch = batch
        self._admitted.clear()
        self._admitted_complete = True
        with localcontext(DECIMAL_CONTEXT):
            present_book_keys = None
            for event in batch.events:
                spec = self._specs.get(event.stream_id)
                if spec is None:
                    continue
                if (
                    event.key != spec.key
                    or event.instrument_metadata_version
                    != spec.instrument.metadata_version
                ):
                    raise ValueError("analytics event identity mismatch")
                if spec.key in self._invalidated and not isinstance(event.payload, Gap):
                    continue
                if isinstance(event.payload, Gap) or (
                    isinstance(event.payload, Control)
                    and event.payload.kind
                    in ("reset", "source_change", "rejection", "disconnect")
                ):
                    if present_book_keys is None:
                        present_book_keys = {book.key for book in books}
                    affected_keys = {event.key}
                    if isinstance(event.payload, Gap):
                        affected_keys.update(
                            self._specs[target].key
                            for target in event.payload.affected_streams
                            if target in self._specs
                        )
                    for affected_key in affected_keys:
                        if (
                            affected_key in self._books
                            and affected_key not in present_book_keys
                            and affected_key not in self._invalidated
                        ):
                            self._books[affected_key] = _BookWindow(affected_key)
                if (
                    event.stream_id in self._trades
                    and event.key not in self._invalidated
                ):
                    self._trade_event(event, spec)
                if isinstance(event.payload, Gap):
                    for target in event.payload.affected_streams:
                        affected = self._trades.get(target)
                        if (
                            affected is not None
                            and target != event.stream_id
                            and self._specs[target].key not in self._invalidated
                        ):
                            if affected.evidence is not None:
                                affected.evidence = replace(
                                    affected.evidence,
                                    healthy=False,
                                    established_mono_ns=None,
                                    reason_codes=("trade_continuity_reset",),
                                )
                            affected.tape.clear()
                            affected.asof = event.ref()
            # The whole projection is not a new observation of each book. Keep
            # peer quality transitions and mixed-key callbacks, without scanning
            # every event once per book in the ordinary single-key transaction.
            events = batch.events
            single = events[0].key if events else None
            if any(event.key != single for event in events):
                single = None
            for book in books:
                if self._invalidated and book.key in self._invalidated:
                    continue
                state = self._books.get(book.key)
                if state is None:
                    continue
                if single is None:
                    relevant = tuple(e for e in events if e.key == book.key)
                else:
                    relevant = events if single == book.key else ()
                if (
                    not relevant
                    and state.book is not None
                    and state.book is not book
                    and state.book.quality != book.quality
                ):
                    relevant = events
                if relevant:
                    self._book_event(state, book, relevant)
            reading = clock.reading
            if reading is not None:
                for state in self._books.values():
                    if (
                        state.book
                        and state.book.asof.clock_id == reading.clock_id
                        and not (self._invalidated and state.key in self._invalidated)
                    ):
                        self._trim(state, reading.mono_ns)
                for window in self._trades.values():
                    if (
                        window.evidence
                        and window.evidence.clock_id == reading.clock_id
                        and not (
                            self._invalidated
                            and self._specs[window.stream_id].key in self._invalidated
                        )
                    ):
                        self._trim(window, reading.mono_ns)
        self.delivery_index = batch.delivery_index

    def _trade_event(self, event: EventEnvelope, spec: StreamSpec) -> None:
        state = self._trades[event.stream_id]
        identity = (
            event.session_id,
            event.segment_id,
            event.clock_id,
            event.connection_epoch,
        )
        if state.source_identity != identity:
            state = self._trades[event.stream_id] = _TradeWindow(event.stream_id)
            state.source_identity = identity
        previous = state.evidence
        if previous is None:
            previous = TradeEvidence(
                str(spec.instrument.instrument_id),
                spec.instrument.metadata_version,
                str(event.stream_id),
                event.clock_id,
                event.connection_epoch,
            )
        payload = event.payload
        # Health expiry does not change the native print identity scope.
        # Reconnect controls alone do not establish a new native identity scope.
        # A retransmission is not a new observation or an admitted print.
        if isinstance(payload, Trade) and (
            payload.dedup_key in state.dedup_seen
            or payload.dedup_key == previous.last_print_dedup_key
        ):
            return
        if previous.last_validated_mono_ns is not None:
            age = event.receive_mono_ns - previous.last_validated_mono_ns
            if age < 0:
                state.evidence = replace(
                    previous,
                    healthy=False,
                    established_mono_ns=None,
                    reason_codes=("trade_clock_regression",),
                )
                state.tape.clear()
                state.asof = event.ref()
                return
            if age > self.config.policy.max_age_ns:
                previous = replace(
                    previous,
                    healthy=False,
                    established_mono_ns=None,
                    reason_codes=("trade_continuity_expired",),
                )
                state.tape.clear()
                state.overflow_until = 0
        if isinstance(payload, Control) and payload.kind in ("reset", "source_change"):
            # An explicit native scope reset permits IDs from the previous
            # evidence period to recur even when transport identity is unchanged.
            state.dedup_keys.clear()
            state.dedup_seen.clear()
            previous = replace(previous, last_print_dedup_key=None)
        if (
            isinstance(payload, Gap)
            or isinstance(payload, Control)
            and payload.kind in ("reset", "disconnect", "source_change", "rejection")
        ):
            state.evidence = replace(
                previous,
                healthy=False,
                established_mono_ns=None,
                reason_codes=("trade_continuity_reset",),
            )
            state.tape.clear()
            state.asof = event.ref()
            return
        if isinstance(payload, Trade):
            if payload.quantity_unit != spec.instrument.quantity_unit:
                state.evidence = replace(
                    previous,
                    healthy=False,
                    established_mono_ns=None,
                    reason_codes=("trade_quantity_unit_mismatch",),
                )
                state.tape.clear()
                state.overflow_until = 0
                state.asof = event.ref()
                return
            if (
                not payload.is_subscription_history
                and event.source_mode != "rest_snapshot"
            ):
                previous = replace(
                    previous,
                    healthy=True,
                    established_mono_ns=previous.established_mono_ns
                    if previous.established_mono_ns is not None
                    else event.receive_mono_ns,
                    last_validated_mono_ns=event.receive_mono_ns,
                    last_print_mono_ns=event.receive_mono_ns,
                    last_print_dedup_key=payload.dedup_key,
                    reason_codes=(),
                )
                state.asof = event.ref()
            base, quote = _valuation(spec.instrument, payload.price, payload.quantity)
            item = TapePrint(payload, event.ref(), str(event.stream_id), base, quote)
            state.tape.append(item)
            if len(self._admitted) == self.config.max_trades:
                self._admitted_complete = False
            self._admitted.append(item)
            if len(state.dedup_keys) == self.config.max_trades:
                state.dedup_seen.remove(state.dedup_keys.popleft())
            state.dedup_keys.append(payload.dedup_key)
            state.dedup_seen.add(payload.dedup_key)
        elif (
            isinstance(payload, Control)
            and payload.kind == "heartbeat"
            and payload.reason_code == "trade_channel_healthy"
            and previous.healthy
        ):
            previous = replace(previous, last_validated_mono_ns=event.receive_mono_ns)
            state.asof = event.ref()
        state.evidence = previous
        self._trim(state, event.receive_mono_ns)

    def _book_event(
        self, state: _BookWindow, book: Book, events: tuple[EventEnvelope, ...]
    ) -> None:
        old = state.book
        if old is not book:
            state.depth_totals.clear()
        state.frozen_standing = None
        now = ClockReading(book.asof.clock_id, max(e.receive_mono_ns for e in events))
        eligible = evaluate(
            book,
            self._book_instruments[book.key],
            "display",
            now,
            self.config.policy,
        ).eligible
        reset = (
            old is None
            or state.anchor is None
            or not eligible
            or old.segment_id != book.segment_id
            or old.connection_epoch != book.connection_epoch
            or old.asof.clock_id != book.asof.clock_id
            or old.quality.continuous_since_ordinal
            != book.quality.continuous_since_ordinal
            or any(
                isinstance(e.payload, Gap)
                or isinstance(e.payload, Control)
                and e.payload.kind in ("reset", "disconnect", "source_change")
                for e in events
            )
        )
        changed = any(isinstance(e.payload, BookUpdate) for e in events) and (
            old is None or old.revision != book.revision
        )
        if reset:
            state.samples.clear()
            state.display.clear()
            state.standing.clear()
            state.anchor = book.asof.receive_mono_ns if eligible and changed else None
            state.overflow_until = state.display_overflow_until = 0
        elif changed and old is not None:
            event_flow = evaluate(
                book,
                self._book_instruments[book.key],
                "event_ofi",
                now,
                self.config.policy,
            ).eligible and all(
                not isinstance(e.payload, BookUpdate) or e.payload.kind == "delta"
                for e in events
            )
            state.samples.append(
                BookSample(
                    book.asof,
                    _ofi(old, book),
                    "event_ofi" if event_flow else "snapshot_best_quote_flow",
                )
            )
        if eligible and changed:
            levels = {
                (side, level.price): level
                for side, values in (("bid", book.bids), ("ask", book.asks))
                for level in values[: self.config.max_display_levels]
            }
            for identity, prior in tuple(state.standing.items()):
                current = levels.get(identity)
                # Only infer removal inside retained observed coverage, not a truncation edge.
                visible = (
                    current is not None
                    or not _contains_price(book, identity[0], identity[1])
                    and (
                        book.quality.coverage.full_depth
                        or identity[0] == "bid"
                        and book.bids[-1].price <= identity[1]
                        or identity[0] == "ask"
                        and book.asks[-1].price >= identity[1]
                    )
                )
                if visible:
                    quantity = current.quantity if current else ZERO
                    difference = quantity - prior.quantity
                    if difference:
                        state.display.append(
                            DisplayEvidence(
                                identity[0],
                                identity[1],
                                "displayed_replenishment"
                                if difference > 0
                                else "displayed_depletion",
                                abs(difference),
                                prior.end_mono_ns,
                                book.asof.receive_mono_ns,
                                (prior.references[-1], book.asof),
                            )
                        )
                if current is None:
                    del state.standing[identity]
            for identity, level in levels.items():
                standing_prior = state.standing.get(identity)
                if standing_prior is not None:
                    standing_prior.quantity = level.quantity
                    standing_prior.end_mono_ns = book.asof.receive_mono_ns
                    standing_prior.references = (
                        standing_prior.references[0],
                        book.asof,
                    )
                else:
                    state.standing[identity] = _StandingEvidence(
                        identity[0],
                        identity[1],
                        level.quantity,
                        book.asof.receive_mono_ns,
                        book.asof.receive_mono_ns,
                        (book.asof,),
                    )
        state.book = book
        self._trim(state, now.mono_ns)

    def _trade_source(
        self, instrument_id: str, now: ClockReading
    ) -> tuple[_TradeWindow | None, Eligibility]:
        instrument = self._fallback_instruments[instrument_id]
        candidates = self._trade_streams.get(instrument_id, ())
        if candidates:
            instrument = self._specs[candidates[0]].instrument
        state = self._trades[candidates[0]] if len(candidates) == 1 else None
        eligibility = evaluate_trades(
            state.evidence if state else None, instrument, now, self.config.policy
        )
        if state is not None:
            reason = self._invalidated.get(self._specs[state.stream_id].key)
            if reason is not None:
                eligibility = replace(
                    eligibility,
                    eligible=False,
                    reasons=tuple(
                        dict.fromkeys(
                            (
                                *eligibility.reasons,
                                "analytics_incomplete",
                                reason,
                            )
                        )
                    ),
                )
        if len(candidates) > 1:
            eligibility = replace(
                eligibility,
                eligible=False,
                reasons=(*eligibility.reasons, "ambiguous_trade_stream"),
            )
        return state, eligibility

    def trade_evidence(
        self,
        instrument_id: str,
        now: ClockReading,
        *,
        key: SubscriptionKey | None = None,
    ) -> tuple[TradeEvidence | None, Eligibility]:
        """Current public-channel quality, independent of book and rolling windows.

        A selected book key cannot disambiguate multiple matching trade streams.
        This read-only gate does not establish evidence or compute metric totals.
        """
        if instrument_id not in self._fallback_instruments:
            raise ValueError("unknown analytics instrument")
        if key is not None and key.instrument_id != instrument_id:
            raise ValueError("analytics key/instrument mismatch")
        state, eligibility = self._trade_source(instrument_id, now)
        return state.evidence if state else None, eligibility

    def stream_trade_evidence(self, spec: StreamSpec) -> TradeEvidence | None:
        """Read one exact pinned stream without rolling metrics or tape copies."""
        if self._specs.get(spec.stream_id) != spec:
            return None
        state = self._trades.get(spec.stream_id)
        return state.evidence if state is not None else None

    def snapshot(
        self,
        instrument_id: str,
        now: ClockReading,
        *,
        key: SubscriptionKey | None = None,
    ) -> AnalyticsSnapshot:
        if instrument_id not in self._fallback_instruments:
            raise ValueError("unknown analytics instrument")
        with localcontext(DECIMAL_CONTEXT):
            return self._snapshot(instrument_id, now, key)

    def flow_metrics(
        self,
        instrument_id: str,
        now: ClockReading,
        *,
        key: SubscriptionKey | None = None,
    ) -> tuple[MetricResult, ...]:
        """Exact event OFI and base CVD, without unrelated snapshot evidence.

        Uses the full snapshot's formulas, provenance and eligibility gates.
        Like snapshot(), this reads only completed deliveries; callers choose
        the source-clock boundary before admitting the next delivery.
        """
        if instrument_id not in self._fallback_instruments:
            raise ValueError("unknown analytics instrument")
        with localcontext(DECIMAL_CONTEXT):
            return self._snapshot(instrument_id, now, key, flow_only=True).metrics

    def _snapshot(
        self,
        instrument_id: str,
        now: ClockReading,
        key: SubscriptionKey | None,
        *,
        flow_only: bool = False,
    ) -> AnalyticsSnapshot:
        candidates = [
            s
            for k, s in self._books.items()
            if k.instrument_id == instrument_id and (key is None or key == k)
        ]
        if key is not None and key.instrument_id != instrument_id:
            raise ValueError("analytics key/instrument mismatch")
        state = candidates[0] if len(candidates) == 1 else None
        instrument = (
            self._book_instruments[state.key]
            if state
            else self._fallback_instruments[instrument_id]
        )
        trade_candidates = self._trade_streams.get(instrument_id, ())
        trade_instrument = (
            self._specs[trade_candidates[0]].instrument
            if trade_candidates
            else self._fallback_instruments[instrument_id]
        )
        book = state.book if state else None
        book_reasons = (
            ("ambiguous_book_key",)
            if len(candidates) > 1
            else ("no_book",)
            if book is None
            else evaluate(book, instrument, "display", now, self.config.policy).reasons
        )
        if state is not None and state.key in self._invalidated:
            book_reasons = (
                *book_reasons,
                "analytics_incomplete",
                self._invalidated[state.key],
            )
        start = max(0, now.mono_ns - self.config.window_ns)
        window = MetricWindow(start, now.mono_ns, now.clock_id)
        instant = MetricWindow(
            now.mono_ns, now.mono_ns, now.clock_id, "latest_observation"
        )
        metrics: list[MetricResult] = []

        def metric(
            name: str,
            value: Decimal | None,
            unit: str,
            reasons: Iterable[str] = (),
            *,
            trade_state: _TradeWindow | None = None,
            trade_metric: bool = False,
            rolling: bool = False,
            observed: bool = False,
            refs: Iterable[EventEnvelopeRef] = (),
            formula: str = "analytics-v1",
            supporting_trade_evidence: TradeEvidence | None = None,
            supporting_trade_eligibility: Eligibility | None = None,
            trade_refs: Iterable[EventEnvelopeRef] = (),
        ) -> None:
            quality = (
                trade_state.evidence
                if trade_state
                else None
                if trade_metric
                else book.quality
                if book
                else None
            )
            asof = (
                trade_state.asof
                if trade_state
                else None
                if trade_metric
                else book.asof
                if book
                else None
            )
            reason_codes = tuple(dict.fromkeys(reasons))
            result_window = (
                replace(
                    window,
                    definition="observed_receive_time_(start,end];not_complete_history",
                )
                if observed
                else window
                if rolling
                else instant
            )
            references = tuple(refs)[-self.config.max_references :] or (
                (asof,) if asof else ()
            )
            metrics.append(
                MetricResult(
                    name,
                    None if reason_codes else value,
                    unit,
                    str(instrument_id),
                    trade_instrument.venue if trade_metric else instrument.venue,
                    asof,
                    result_window,
                    quality,
                    Eligibility(
                        not reason_codes,
                        reason_codes,
                        now.mono_ns,
                        self.config.policy.version,
                    ),
                    formula,
                    self.config_hash,
                    references,
                    supporting_trade_evidence,
                    supporting_trade_eligibility,
                    tuple(trade_refs)[-self.config.max_references :],
                )
            )

        price_unit = (
            str(instrument.quote.asset_id) + "/" + str(instrument.base.asset_id)
        )
        native_unit = instrument.quantity_unit + ":" + str(instrument_id)
        if not flow_only and book is not None and not book_reasons:
            bid, ask = book.bids[0], book.asks[0]
            mid = (bid.price + ask.price) / 2
            total = bid.quantity + ask.quantity
            values = {
                "best_bid": bid.price,
                "best_ask": ask.price,
                "mid": mid,
                "spread_native": ask.price - bid.price,
                "spread_bps": (ask.price - bid.price) / mid * 10000,
                "weighted_mid": (ask.price * bid.quantity + bid.price * ask.quantity)
                / total
                if total
                else None,
                "signed_imbalance": (bid.quantity - ask.quantity) / total
                if total
                else None,
                "bid_share": bid.quantity / total if total else None,
            }
        elif flow_only:
            values = {}
        else:
            values = dict.fromkeys(
                (
                    "best_bid",
                    "best_ask",
                    "mid",
                    "spread_native",
                    "spread_bps",
                    "weighted_mid",
                    "signed_imbalance",
                    "bid_share",
                )
            )
        for name, value in values.items():
            unit = (
                "bps"
                if name == "spread_bps"
                else "ratio"
                if name in ("signed_imbalance", "bid_share")
                else price_unit
            )
            metric(
                name,
                value,
                unit,
                book_reasons or (("zero_denominator",) if value is None else ()),
            )
        for band in () if flow_only else self.config.depth_bps:
            for side in ("bid", "ask"):
                reasons = list(book_reasons)
                base = quote = ZERO
                if book is not None and not reasons:
                    assert state is not None
                    cache_key = (band, side)
                    cached = state.depth_totals.get(cache_key)
                    if cached is None:
                        bound = mid * (
                            1 - band / 10000 if side == "bid" else 1 + band / 10000
                        )
                        levels = book.bids if side == "bid" else book.asks
                        covered = book.quality.coverage.full_depth or (
                            levels[-1].price <= bound
                            if side == "bid"
                            else levels[-1].price >= bound
                        )
                        if not covered:
                            reasons.append("incomplete_depth_band")
                        for level in levels:
                            if (
                                level.price >= bound
                                if side == "bid"
                                else level.price <= bound
                            ):
                                b, q = _valuation(
                                    instrument, level.price, level.quantity
                                )
                                if b is None or q is None:
                                    reasons.append("unknown_contract_valuation")
                                    break
                                base += b
                                quote += q
                            else:
                                # Native sides are sorted best-outward.
                                break
                        state.depth_totals[cache_key] = (base, quote, tuple(reasons))
                    else:
                        base, quote, cached_reasons = cached
                        reasons.extend(cached_reasons)
                for suffix, value, unit in (
                    ("base", base, str(instrument.base.asset_id)),
                    ("quote", quote, str(instrument.quote.asset_id)),
                ):
                    metric(
                        f"depth_{side}_{format(band, 'f')}bps_{suffix}",
                        value,
                        unit,
                        reasons,
                    )
        history_reasons = list(book_reasons)
        if book is not None and not book.quality.capture_complete:
            history_reasons.append("capture_incomplete")
        if state is not None:
            if (
                state.anchor is None
                or state.anchor > start
                or now.mono_ns < self.config.window_ns
            ):
                history_reasons.append("book_window_warming")
            if now.mono_ns < state.overflow_until:
                history_reasons.append("book_history_overflow")
        for kind in (
            ("event_ofi",) if flow_only else ("event_ofi", "snapshot_best_quote_flow")
        ):
            reasons = list(history_reasons)
            samples = (
                tuple(
                    s
                    for s in state.samples
                    if start < s.asof.receive_mono_ns <= now.mono_ns
                )
                if state
                else ()
            )
            if kind == "event_ofi" and book:
                reasons.extend(
                    evaluate(
                        book, instrument, "event_ofi", now, self.config.policy
                    ).reasons
                )
                if any(s.kind != kind for s in samples):
                    reasons.append("snapshot_transition_in_window")
            elif (
                kind == "snapshot_best_quote_flow"
                and book
                and book.quality.capabilities.exact_event_flow
            ):
                reasons.append("event_flow_source_use_event_ofi")
            metric(
                kind,
                sum((s.value for s in samples if s.kind == kind), ZERO),
                native_unit,
                reasons,
                rolling=True,
                refs=(s.asof for s in samples),
                formula="cont-best-quote-indicators-v1"
                if kind == "event_ofi"
                else "snapshot-best-quote-difference-v1",
            )
        trade_state, trade_eligibility = self._trade_source(instrument_id, now)
        trade_reasons = list(trade_eligibility.reasons)
        tape = (
            tuple(
                t
                for t in trade_state.tape
                if t.asof.clock_id == now.clock_id
                and t.asof.receive_mono_ns <= now.mono_ns
            )
            if trade_state
            else ()
        )
        flow = tuple(
            t
            for t in tape
            if start < t.asof.receive_mono_ns and not t.trade.is_subscription_history
        )
        flow_refs = tuple(t.asof for t in flow[-self.config.max_references :])
        if trade_state:
            anchor = (
                trade_state.evidence.established_mono_ns
                if trade_state.evidence
                else None
            )
            if anchor is None or anchor > start or now.mono_ns < self.config.window_ns:
                trade_reasons.append("trade_window_warming")
            if now.mono_ns < trade_state.overflow_until:
                trade_reasons.append("trade_history_overflow")
        if any(t.base_quantity is None for t in flow):
            trade_reasons.append("unknown_contract_valuation")
        if not flow and (
            trade_state is None
            or trade_state.evidence is None
            or trade_state.evidence.last_validated_mono_ns != now.mono_ns
        ):
            trade_reasons.append("quiet_trade_interval_unproven")
        observed_reasons = [r for r in trade_reasons if r != "trade_window_warming"]
        if not flow:
            observed_reasons.append("no_observed_trades")
        totals = {
            side: sum(
                (
                    t.quote_notional
                    for t in flow
                    if t.trade.taker_side == side and t.quote_notional is not None
                ),
                ZERO,
            )
            for side in (() if flow_only else ("buy", "sell", "unknown"))
        }
        for side in totals:
            metric(
                f"trade_{side}_notional",
                totals[side],
                str(trade_instrument.quote.asset_id),
                trade_reasons,
                trade_state=trade_state,
                trade_metric=True,
                rolling=True,
                refs=flow_refs,
            )
            metric(
                f"observed_trade_{side}_notional",
                totals[side],
                str(trade_instrument.quote.asset_id),
                observed_reasons,
                trade_state=trade_state,
                trade_metric=True,
                rolling=True,
                observed=True,
                refs=flow_refs,
            )
        cvd = sum(
            (
                t.base_quantity * (1 if t.trade.taker_side == "buy" else -1)
                for t in flow
                if t.trade.taker_side != "unknown" and t.base_quantity is not None
            ),
            ZERO,
        )
        metric(
            "cvd_base",
            cvd,
            str(trade_instrument.base.asset_id),
            trade_reasons,
            trade_state=trade_state,
            trade_metric=True,
            rolling=True,
            refs=flow_refs,
            formula="receive-window-known-aggressor-buy-minus-sell-v1",
        )
        if flow_only:
            return AnalyticsSnapshot(
                str(instrument_id),
                state.key if state else key,
                book.asof if book else trade_state.asof if trade_state else None,
                tuple(metrics),
                (),
                (),
                (),
                tuple(dict.fromkeys(book_reasons + tuple(trade_reasons))),
            )
        metric(
            "cvd_quote",
            totals["buy"] - totals["sell"],
            str(trade_instrument.quote.asset_id),
            trade_reasons,
            trade_state=trade_state,
            trade_metric=True,
            rolling=True,
            refs=flow_refs,
        )
        metric(
            "observed_cvd_base",
            cvd,
            str(trade_instrument.base.asset_id),
            observed_reasons,
            trade_state=trade_state,
            trade_metric=True,
            rolling=True,
            observed=True,
            refs=flow_refs,
        )
        profile: dict[Decimal, list[Decimal]] = {}
        if not observed_reasons:
            for trade in flow:
                assert trade.base_quantity is not None
                assert trade.quote_notional is not None
                row = profile.setdefault(trade.trade.price, [ZERO, ZERO, ZERO, ZERO])
                row[("buy", "sell", "unknown").index(trade.trade.taker_side)] += (
                    trade.base_quantity
                )
                row[3] += trade.quote_notional
        metric(
            "executed_profile_base",
            sum((t.base_quantity for t in flow if t.base_quantity is not None), ZERO),
            str(trade_instrument.base.asset_id),
            observed_reasons,
            trade_state=trade_state,
            trade_metric=True,
            rolling=True,
            observed=True,
            refs=flow_refs,
        )
        display = (
            tuple(d for d in state.display if start < d.end_mono_ns <= now.mono_ns)
            if state
            else ()
        )
        if state is not None and state.frozen_standing is None:
            state.frozen_standing = tuple(d.freeze() for d in state.standing.values())
        standing = (
            tuple(
                d
                for d in state.frozen_standing or ()
                if d.end_mono_ns <= now.mono_ns
                and d.end_mono_ns - d.start_mono_ns >= self.config.persistence_ns
            )
            if state
            else ()
        )
        display_reasons = history_reasons + (
            ["display_history_overflow"]
            if state and now.mono_ns < state.display_overflow_until
            else []
        )
        for kind in (
            "displayed_depletion",
            "displayed_replenishment",
            "displayed_persistence",
        ):
            rows = (
                standing
                if kind == "displayed_persistence"
                else tuple(d for d in display if d.kind == kind)
            )
            metric(
                kind,
                sum((d.quantity for d in rows), ZERO),
                native_unit,
                display_reasons,
                rolling=True,
                refs=(r for d in rows for r in d.references),
                formula="observed-displayed-level-changes-v1",
            )
        heuristics_reasons = list(dict.fromkeys(display_reasons + trade_reasons))
        if instrument.quantity_unit != "base" or instrument.contract_multiplier != 1:
            heuristics_reasons.append("heuristic_requires_native_base_quantity")
        # Match public execution evidence only at the observed price and interval.
        absorption = pulling = ZERO
        absorption_refs: deque[EventEnvelopeRef] = deque(
            maxlen=self.config.max_references
        )
        pulling_refs: deque[EventEnvelopeRef] = deque(maxlen=self.config.max_references)
        absorption_book_refs: deque[EventEnvelopeRef] = deque(
            maxlen=self.config.max_references
        )
        pulling_book_refs: deque[EventEnvelopeRef] = deque(
            maxlen=self.config.max_references
        )
        flow_by_price_side: dict[tuple[Decimal, str], list[TapePrint]] = {}
        for trade in flow:
            if trade.base_quantity is not None:
                flow_by_price_side.setdefault(
                    (trade.trade.price, trade.trade.taker_side), []
                ).append(trade)
        for item in display:
            price_trades = flow_by_price_side.get(
                (item.price, "sell" if item.side == "bid" else "buy"), ()
            )
            # _trade_event clears the tape on receive-clock regression, so
            # non-history buckets are ordered. Preserve (start, end], equal-time
            # delivery order and Decimal summation order without rescanning every
            # print at this price for every displayed-level transition.
            first = bisect_right(
                price_trades, item.start_mono_ns, key=lambda t: t.asof.receive_mono_ns
            )
            last = bisect_right(
                price_trades,
                item.end_mono_ns,
                lo=first,
                key=lambda t: t.asof.receive_mono_ns,
            )
            matched = price_trades[first:last]
            executed = sum(
                (t.base_quantity for t in matched if t.base_quantity is not None), ZERO
            )
            if (
                item.kind == "displayed_replenishment"
                and executed >= self.config.evidence_min_base
            ):
                absorption += min(item.quantity, executed)
                absorption_refs.extend(t.asof for t in matched)
                absorption_book_refs.extend(item.references)
            if item.kind == "displayed_depletion":
                pulling += max(ZERO, item.quantity - executed)
                pulling_refs.extend(t.asof for t in matched)
                pulling_book_refs.extend(item.references)
        trade_gate_reasons = tuple(dict.fromkeys(trade_reasons))
        trade_gate = Eligibility(
            not trade_gate_reasons,
            trade_gate_reasons,
            now.mono_ns,
            self.config.policy.version,
        )
        for name, value, matched_refs, book_refs in (
            (
                "absorption_evidence_heuristic",
                absorption,
                absorption_refs,
                absorption_book_refs,
            ),
            ("pulling_evidence_heuristic", pulling, pulling_refs, pulling_book_refs),
        ):
            supporting_refs = tuple(matched_refs) or (
                (trade_state.asof,) if trade_state and trade_state.asof else ()
            )
            metric(
                name,
                value,
                str(instrument.base.asset_id),
                heuristics_reasons,
                rolling=True,
                refs=book_refs,
                formula="public-price-interval-coincidence-not-intent-v1",
                supporting_trade_evidence=trade_state.evidence if trade_state else None,
                supporting_trade_eligibility=trade_gate,
                trade_refs=supporting_refs,
            )
        snapshot_reasons = tuple(dict.fromkeys(book_reasons + tuple(trade_reasons)))
        return AnalyticsSnapshot(
            str(instrument_id),
            state.key if state else key,
            book.asof if book else trade_state.asof if trade_state else None,
            tuple(metrics),
            tape[-self.config.tape_limit :],
            tuple(ProfileLevel(price, *row) for price, row in sorted(profile.items())),
            (display + standing)[-self.config.max_display_events :],
            snapshot_reasons,
        )

    def checkpoint(self) -> bytes:
        return dumps(self._state(), decimal_policy=DERIVED_DECIMAL_POLICY)

    def _state(self) -> AnalyticsCheckpoint:
        books = tuple(
            BookAnalyticsState(
                s.key,
                s.book,
                s.anchor,
                tuple(s.samples),
                tuple(s.display),
                tuple(d.freeze() for d in s.standing.values()),
                s.overflow_until,
                s.display_overflow_until,
            )
            for s in self._books.values()
        )
        trades = tuple(
            TradeAnalyticsState(
                s.stream_id,
                s.evidence,
                s.asof,
                tuple(s.tape),
                s.overflow_until,
                s.source_identity,
                tuple(s.dedup_keys),
            )
            for s in self._trades.values()
        )
        return AnalyticsCheckpoint(
            self.version,
            self.config_hash,
            self.streams_hash,
            self.delivery_index,
            books,
            trades,
            tuple(self._invalidated.items()),
        )

    def restore(self, state: bytes) -> None:
        self._restore_state(
            loads(state, AnalyticsCheckpoint, decimal_policy=DERIVED_DECIMAL_POLICY)
        )

    def _restore_state(self, checkpoint: AnalyticsCheckpoint) -> None:
        if (checkpoint.version, checkpoint.config_hash, checkpoint.streams_hash) != (
            self.version,
            self.config_hash,
            self.streams_hash,
        ):
            raise ValueError("incompatible analytics checkpoint")
        if {s.key for s in checkpoint.books} != set(self._books) or {
            s.stream_id for s in checkpoint.trades
        } != set(self._trades):
            raise ValueError("analytics checkpoint stream mismatch")
        owned_keys = {spec.key for spec in self.streams}
        if any(key not in owned_keys for key, _ in checkpoint.invalidated):
            raise ValueError("analytics checkpoint invalidated key mismatch")
        for s in checkpoint.books:
            if (
                len(s.samples) > self.config.max_book_samples
                or len(s.display) > self.config.max_display_events
                or len(s.standing) > 2 * self.config.max_display_levels
            ):
                raise ValueError("analytics checkpoint book bounds")
        if any(len(s.tape) > self.config.max_trades for s in checkpoint.trades):
            raise ValueError("analytics checkpoint trade bounds")
        if any(
            len(s.dedup_keys) > self.config.max_trades
            or len(s.dedup_keys) != len(set(s.dedup_keys))
            for s in checkpoint.trades
        ):
            raise ValueError("analytics checkpoint trade identity bounds")
        self.reset()
        self.delivery_index = checkpoint.delivery_index
        self._invalidated = dict(checkpoint.invalidated)
        for saved in checkpoint.books:
            current = self._books[saved.key]
            current.book, current.anchor = saved.book, saved.anchor
            current.samples, current.display = (
                deque(saved.samples),
                deque(saved.display),
            )
            current.standing = {
                (d.side, d.price): _StandingEvidence(
                    d.side,
                    d.price,
                    d.quantity,
                    d.start_mono_ns,
                    d.end_mono_ns,
                    d.references,
                )
                for d in saved.standing
            }
            current.overflow_until, current.display_overflow_until = (
                saved.overflow_until,
                saved.display_overflow_until,
            )
        for saved_trade in checkpoint.trades:
            current_trade = self._trades[saved_trade.stream_id]
            current_trade.evidence, current_trade.asof = (
                saved_trade.evidence,
                saved_trade.asof,
            )
            current_trade.tape = deque(saved_trade.tape)
            current_trade.dedup_keys = deque(saved_trade.dedup_keys)
            current_trade.dedup_seen = set(saved_trade.dedup_keys)
            current_trade.overflow_until, current_trade.source_identity = (
                saved_trade.overflow_until,
                saved_trade.source_identity,
            )

    @property
    def state_hash(self) -> str:
        return sha256(self.checkpoint()).hexdigest()
