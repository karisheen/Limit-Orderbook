"""Bounded display transport over owner-completed canonical deliveries.

Trades and trade-stream boundaries share an exclusive delivery/event cursor.
The page limit counts both; one fan-out boundary group remains atomic even when
it exceeds that limit. Consumers merge the arrays by cursor and compare each
trade's source_identity per stream to detect native source-epoch transitions.
The response gap flag only describes cursor retention loss, not stream health.
Retention floors retire inclusive cursors independently of the requested page;
even a caught-up consumer must prune its cache against each response's floors.
The display frontier is the admitted source receive-clock projection, independent
of page position and trade availability; request/browser wall time is not a clock.
"""

from bisect import bisect_left, bisect_right
from collections import OrderedDict, deque
from collections.abc import Container, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, localcontext
from functools import partial
from operator import attrgetter
from types import MappingProxyType
from typing import TypeAlias

from .analytics import AnalyticsEngine, TapePrint, _valuation
from .book import Book
from .events import Control, EventEnvelope, Gap, SubscriptionKey, Trade
from .precision import DECIMAL_CONTEXT, DERIVED_DECIMAL_POLICY
from .quality import ClockReading, EligibilityPolicy, evaluate
from .recording import RecordedBatch, StreamSpec
from .replay import ReplayClock
from .wire import dumps, loads


MAX_SCAN_EVENTS = 10_000
MAX_SCAN_BATCHES = 10_000
MAX_TRADE_ROWS = 10_000
MAX_TRADE_BYTES = 8 * 1024 * 1024
MAX_CLOCK_ORIGINS = 256
MAX_STREAMS = 256

ClockScope: TypeAlias = tuple[str, str]
SourceIdentity: TypeAlias = tuple[str, str, str, int]
TradeCursor: TypeAlias = tuple[int, int]
TradeHistoryState: TypeAlias = tuple[
    str,
    tuple[StreamSpec, ...],
    tuple[tuple[EventEnvelope, Decimal | None, int, int, int, int], ...],
    int,
    tuple[tuple[ClockScope, tuple[int, int]], ...],
    ClockScope | None,
    int | None,
    int,
    tuple[str, ...],
    bool,
    TradeCursor,
    tuple[tuple[str, SourceIdentity], ...],
    tuple[tuple[str, TradeCursor], ...],
]
StreamLossState: TypeAlias = tuple[tuple[str, tuple[str, str, TradeCursor]], ...]
LegacyStreamLossState: TypeAlias = tuple[tuple[str, tuple[str, str]], ...]
TradeHistoryCheckpoint: TypeAlias = (
    TradeHistoryState
    | tuple[TradeHistoryState, StreamLossState | LegacyStreamLossState]
)


def _history_reasons(
    reasons: Iterable[str],
    losses: Mapping[str, tuple[str, str] | tuple[str, str, TradeCursor]],
    instrument_ids: Container[str],
    boundary: str,
) -> set[str]:
    scoped = set(reasons)
    for loss in losses.values():
        identity, reason = loss[0], loss[1]
        if identity in instrument_ids:
            scoped.update((boundary, reason))
    return scoped


@dataclass(frozen=True)
class AdmittedTrade:
    event: EventEnvelope
    base_quantity: Decimal | None
    display_time_ns: int
    delivery: int
    event_index: int


def _display_time(origins, event: EventEnvelope) -> int | None:
    origin = origins.get((event.session_id, event.clock_id))
    if origin is None or event.receive_mono_ns < origin[0]:
        return None
    return origin[1] + event.receive_mono_ns - origin[0]


@dataclass(frozen=True)
class AdmittedTradeView:
    admitted: Mapping[TradeCursor, AdmittedTrade]
    floor_cursor: TradeCursor
    stream_floors: Mapping[str, TradeCursor]
    origins: Mapping[ClockScope, tuple[int, int]]
    now_ns: int | None
    reasons: frozenset[str]
    stream_losses: Mapping[str, tuple[str, str, TradeCursor]]

    def reasons_for(self, instrument_ids) -> set[str]:
        return _history_reasons(
            self.reasons, self.stream_losses, instrument_ids, "session_discontinuities"
        )

    def display_time(self, event: EventEnvelope) -> int | None:
        return _display_time(self.origins, event)


class AdmittedTradeHistory:
    """Owner-only native trade retention and shared receive-clock projection.

    The first admitted receive pair anchors each source clock. Later wall-clock
    corrections are disclosed, not used to move already published trades.
    Replay resets/rebuilds this observer with exactly the admitted prefix.
    """

    observer_id = "admitted_market_trades"
    version = "1"

    def __init__(
        self, streams: tuple[StreamSpec, ...], engine: AnalyticsEngine | None = None
    ) -> None:
        self.engine = engine
        self.specs: dict[str, StreamSpec] = {}
        self.reset()
        self.replace_streams(streams)

    def reset(self) -> None:
        self.trades: deque[AdmittedTrade] = deque()
        self.sizes: deque[int] = deque()
        self.bytes = 0
        self.origins: OrderedDict[ClockScope, tuple[int, int]] = OrderedDict()
        self.scope: ClockScope | None = None
        self.frontier: int | None = None
        self.highwater = 0
        self.reasons: set[str] = set()
        self.truncated = False
        self.admitted: dict[TradeCursor, AdmittedTrade] = {}
        self.floor_cursor: TradeCursor = (0, -1)
        self.stream_sources: dict[str, SourceIdentity] = {}
        self.stream_floors: dict[str, TradeCursor] = {}
        self.stream_losses: dict[str, tuple[str, str, TradeCursor]] = {}

    def replace_streams(self, streams: tuple[StreamSpec, ...]) -> None:
        """Replace explicitly owned streams on the analytical owner.

        Exact retained specs keep their admission, source era and cutoffs. A
        departed/replaced stream leaves no per-stream state to resurrect later.
        The shared receive projection and delivery cursor never rewind.
        """
        if len(streams) > MAX_STREAMS:
            raise ValueError("admitted trade stream bound exceeded")
        specs = {str(spec.stream_id): spec for spec in streams}
        if len(specs) != len(streams):
            raise ValueError("duplicate admitted trade stream identity")
        departed = tuple(
            key for key, spec in self.specs.items() if specs.get(key) != spec
        )
        if departed:
            self._clear_streams(departed, (self.highwater, -1))
            for key in departed:
                self.stream_sources.pop(key, None)
                self.stream_floors.pop(key, None)
                self.stream_losses.pop(key, None)
        self.specs = specs

    def invalidate_streams(
        self, keys: tuple[SubscriptionKey, ...], reason: str
    ) -> None:
        """Disclose owner-fenced trade loss without erasing the accepted prefix."""
        for stream_id, spec in self.specs.items():
            if spec.key in keys and spec.key.channel in ("trade", "trades"):
                if stream_id not in self.stream_losses:
                    last = next(
                        (
                            (item.delivery, item.event_index)
                            for item in reversed(self.trades)
                            if item.event.stream_id == stream_id
                        ),
                        (0, -1),
                    )
                    self.stream_losses[stream_id] = (
                        str(spec.key.instrument_id),
                        reason,
                        last,
                    )

    def reasons_for(self, instrument_ids) -> set[str]:
        return _history_reasons(
            self.reasons, self.stream_losses, instrument_ids, "session_discontinuities"
        )

    def checkpoint(self) -> bytes:
        return dumps(
            self._state(), canonical=False, decimal_policy=DERIVED_DECIMAL_POLICY
        )

    def _state(self) -> TradeHistoryCheckpoint:
        state: TradeHistoryState = (
            self.version,
            tuple(self.specs.values()),
            tuple(
                (
                    item.event,
                    item.base_quantity,
                    item.display_time_ns,
                    item.delivery,
                    item.event_index,
                    size,
                )
                for item, size in zip(self.trades, self.sizes)
            ),
            self.bytes,
            tuple(self.origins.items()),
            self.scope,
            self.frontier,
            self.highwater,
            tuple(sorted(self.reasons)),
            self.truncated,
            self.floor_cursor,
            tuple(sorted(self.stream_sources.items())),
            tuple(sorted(self.stream_floors.items())),
        )
        # Preserve Decimal spelling: retention sizes include the exact event repr.
        return (
            (state, tuple(sorted(self.stream_losses.items())))
            if self.stream_losses
            else state
        )

    def restore(self, state: bytes) -> None:
        self._restore_state(
            loads(state, TradeHistoryCheckpoint, decimal_policy=DERIVED_DECIMAL_POLICY)
        )

    def _restore_state(self, checkpoint: TradeHistoryCheckpoint) -> None:
        losses: StreamLossState | LegacyStreamLossState = ()
        if len(checkpoint) == 2:
            checkpoint, losses = checkpoint
        stream_losses: dict[str, tuple[str, str, TradeCursor]] = {
            stream: (loss[0], loss[1], loss[2] if len(loss) == 3 else (0, -1))
            for stream, loss in losses
        }
        if len(stream_losses) != len(losses) or any(
            stream not in self.specs
            or identity != str(self.specs[stream].key.instrument_id)
            or self.specs[stream].key.channel not in ("trade", "trades")
            or cursor[0] < 0
            or cursor[1] < -1
            for stream, (identity, _, cursor) in stream_losses.items()
        ):
            raise ValueError("invalid admitted trade checkpoint losses")
        (
            version,
            specs,
            rows,
            byte_count,
            origins,
            scope,
            frontier,
            highwater,
            reasons,
            truncated,
            floor,
            sources,
            stream_floors,
        ) = checkpoint
        origin_map = OrderedDict(origins)
        if (
            version != self.version
            or specs != tuple(self.specs.values())
            or len(rows) > MAX_TRADE_ROWS
            or not 0 <= byte_count <= MAX_TRADE_BYTES
            or len(origins) > MAX_CLOCK_ORIGINS
            or len(origin_map) != len(origins)
            or any(min(origin) < 0 for _, origin in origins)
            or (scope is not None and scope not in origin_map)
            or (frontier is not None and (frontier < 0 or scope is None))
            or highwater < 0
            or not 0 <= floor[0] <= highwater
            or floor[1] < -1
            or len(dict(sources)) != len(sources)
            or len(dict(stream_floors)) != len(stream_floors)
            or any(cursor[0] > highwater for _, _, cursor in stream_losses.values())
            or any(stream not in self.specs for stream, _ in sources)
            or any(
                stream not in self.specs
                or not 0 <= cursor[0] <= highwater
                or cursor[1] < -1
                for stream, cursor in stream_floors
            )
        ):
            raise ValueError("incompatible admitted trade checkpoint")
        trades: deque[AdmittedTrade] = deque()
        sizes: deque[int] = deque()
        admitted: dict[TradeCursor, AdmittedTrade] = {}
        stream_floor_map = dict(stream_floors)
        previous = floor
        for event, base, stamp, delivery, index, size in rows:
            item = AdmittedTrade(event, base, stamp, delivery, index)
            cursor = (delivery, index)
            spec = self.specs.get(event.stream_id)
            origin = origin_map.get((event.session_id, event.clock_id))
            if (
                spec is None
                or spec.key != event.key
                or not isinstance(event.payload, Trade)
                or not previous < cursor
                or cursor <= stream_floor_map.get(str(event.stream_id), (0, -1))
                or not 1 <= delivery <= highwater
                or index < 0
                or stamp < 0
                or origin is None
                or event.receive_mono_ns < origin[0]
                or stamp != origin[1] + event.receive_mono_ns - origin[0]
                or size != len(repr(item).encode("utf-8"))
                or (base is not None and (not base.is_finite() or base <= 0))
            ):
                raise ValueError("invalid admitted trade checkpoint row")
            trades.append(item)
            sizes.append(size)
            admitted[cursor] = item
            previous = cursor
        if sum(sizes) != byte_count:
            raise ValueError("invalid admitted trade checkpoint accounting")
        self.trades, self.sizes, self.admitted = trades, sizes, admitted
        self.bytes = byte_count
        self.origins = origin_map
        self.scope, self.frontier, self.highwater = scope, frontier, highwater
        self.reasons, self.truncated = set(reasons), truncated
        self.floor_cursor = floor
        self.stream_sources = dict(sources)
        self.stream_floors = stream_floor_map
        self.stream_losses = stream_losses

    def prune_through(self, delivery: int, event_index: int) -> None:
        """Retire an inclusive source prefix without changing the source clock.

        Live owners call this after trimming raw deliveries. The floor advances
        even across non-trade events, so future pages cannot promise that prefix.
        Repeated/older floors are no-ops; rewind uses reset/restore instead.
        """
        if not 0 <= delivery <= self.highwater or event_index < -1:
            raise ValueError("invalid admitted trade retention cursor")
        cursor = (delivery, event_index)
        if cursor <= self.floor_cursor:
            return
        while self.trades:
            item = self.trades[0]
            key = (item.delivery, item.event_index)
            if key > cursor:
                break
            self.trades.popleft()
            self.admitted.pop(key)
            self.bytes -= self.sizes.popleft()
        self.floor_cursor = cursor
        self.truncated = True

    def _clear_streams(self, streams: tuple[str, ...], cursor: TradeCursor) -> None:
        targets = set(streams)
        for stream in targets:
            if stream in self.specs:
                self.stream_floors[stream] = cursor
        retained: deque[AdmittedTrade] = deque()
        sizes: deque[int] = deque()
        for item, size in zip(self.trades, self.sizes):
            if item.event.stream_id in targets:
                self.admitted.pop((item.delivery, item.event_index))
                self.bytes -= size
            else:
                retained.append(item)
                sizes.append(size)
        self.trades, self.sizes = retained, sizes

    def display_time(self, event: EventEnvelope) -> int | None:
        return _display_time(self.origins, event)

    def query_snapshot(self) -> AdmittedTradeView:
        return AdmittedTradeView(
            MappingProxyType(dict(self.admitted)),
            self.floor_cursor,
            MappingProxyType(dict(self.stream_floors)),
            MappingProxyType(dict(self.origins)),
            self.now_ns,
            frozenset(self.reasons),
            MappingProxyType(dict(self.stream_losses)),
        )

    @property
    def now_ns(self) -> int | None:
        origin = self.origins.get(self.scope) if self.scope is not None else None
        if origin is None or self.frontier is None or self.frontier < origin[0]:
            return None
        return origin[1] + self.frontier - origin[0]

    def on_batch(
        self, batch: RecordedBatch, books: tuple[Book, ...], clock: ReplayClock
    ) -> None:
        if batch.delivery_index <= self.highwater:
            raise ValueError("native trade delivery must advance; reset before seek")
        self.highwater = batch.delivery_index
        admitted = (
            {
                (item.stream_id, item.asof): item
                for item in self.engine.admitted_tape(batch)
            }
            if self.engine is not None
            else {}
        )
        if self.engine is not None and not self.engine.admitted_tape_complete(batch):
            self.reasons.add("admitted_batch_truncated")
        with localcontext(DECIMAL_CONTEXT):
            for index, event in enumerate(batch.events):
                spec = self.specs.get(event.stream_id)
                if spec is None:
                    continue
                if (
                    event.key != spec.key
                    or event.instrument_metadata_version
                    != spec.instrument.metadata_version
                ):
                    raise ValueError("admitted trade event identity mismatch")
                identity = (
                    event.session_id,
                    event.segment_id,
                    event.clock_id,
                    event.connection_epoch,
                )
                previous = self.stream_sources.get(event.stream_id)
                if previous is not None and previous != identity:
                    self.reasons.update(
                        ("source_epoch_changed", "session_discontinuities")
                    )
                    self._clear_streams(
                        (str(event.stream_id),), (batch.delivery_index, index - 1)
                    )
                self.stream_sources[event.stream_id] = identity
                scope = (event.session_id, event.clock_id)
                if scope != self.scope:
                    if self.scope is not None:
                        self.reasons.add("source_clock_changed")
                        # Incomparable source clocks must never share candles.
                        self.trades.clear()
                        self.sizes.clear()
                        self.bytes = 0
                        self.admitted.clear()
                        self.floor_cursor = (batch.delivery_index, index - 1)
                    self.scope = scope
                    self.frontier = None
                if scope not in self.origins:
                    self.origins[scope] = (event.receive_mono_ns, event.receive_wall_ns)
                    while len(self.origins) > MAX_CLOCK_ORIGINS:
                        self.origins.popitem(last=False)
                        self.reasons.add("receive_clock_history_truncated")
                stamp = self.display_time(event)
                if stamp != event.receive_wall_ns:
                    self.reasons.add("receive_clock_discontinuity")
                if self.frontier is not None and event.receive_mono_ns < self.frontier:
                    self.reasons.add("nonadvancing_receive_pair")
                self.frontier = max(self.frontier or 0, event.receive_mono_ns)
                payload = event.payload
                if isinstance(payload, Gap) or (
                    isinstance(payload, Control)
                    and payload.kind
                    in ("reset", "disconnect", "source_change", "rejection")
                ):
                    self.reasons.add("session_discontinuities")
                    self._clear_streams(
                        (str(event.stream_id), *payload.affected_streams)
                        if isinstance(payload, Gap)
                        else (str(event.stream_id),),
                        (batch.delivery_index, index),
                    )
                if not isinstance(payload, Trade):
                    continue
                if stamp is None or stamp < 0:
                    self.reasons.add("unprojectable_trade_clock")
                    continue
                item_print = admitted.get((str(event.stream_id), event.ref()))
                if item_print is None:
                    self.reasons.add("unadmitted_trades_excluded")
                    continue
                base = item_print.base_quantity
                item = AdmittedTrade(event, base, stamp, batch.delivery_index, index)
                size = len(repr(item).encode("utf-8"))
                while self.trades and (
                    len(self.trades) >= MAX_TRADE_ROWS
                    or self.bytes + size > MAX_TRADE_BYTES
                ):
                    removed = self.trades.popleft()
                    self.admitted.pop((removed.delivery, removed.event_index), None)
                    self.floor_cursor = (removed.delivery, removed.event_index)
                    self.bytes -= self.sizes.popleft()
                    self.truncated = True
                if size <= MAX_TRADE_BYTES:
                    self.trades.append(item)
                    self.sizes.append(size)
                    self.bytes += size
                    self.admitted[(batch.delivery_index, index)] = item
                else:
                    self.prune_through(batch.delivery_index, index)


@dataclass(frozen=True)
class LiveMarketView:
    """One completed live prefix, retained only while its lifecycle action runs.

    Native books/events are immutable and shared. History and admission retain
    their existing count/byte bounds; copied maps have no mutable owner aliases.
    The captured clock is never advanced by the independent projection worker.
    """

    session_id: str
    generation: int
    source_identity: str
    streams: tuple[StreamSpec, ...]
    key: SubscriptionKey | None
    books: tuple[Book, ...]
    now: ClockReading | None
    highwater: int
    floor: int
    floor_event: int
    batches: tuple[RecordedBatch, ...]
    trade_history: AdmittedTradeView

    def query(self, request):
        return _project_market_data(
            request,
            session_id=self.session_id,
            generation=self.generation,
            source_identity=self.source_identity,
            streams=self.streams,
            key=self.key,
            books=self.books,
            now=self.now,
            highwater=self.highwater,
            floor=self.floor,
            floor_event=self.floor_event,
            trade_history=self.trade_history,
            read_batches=partial(_retained_batches, self.batches),
        )


def live_market_snapshot(session) -> LiveMarketView:
    """Capture on the analytical owner, without a reader or mutable observer."""
    if session.replay is not None:
        raise ValueError("live market snapshot requires a live owner")
    return LiveMarketView(
        session.id,
        session.generation,
        session.source_identity,
        session.streams,
        session.key,
        session.live_books,
        session._now(),
        session.delivery,
        session.history_floor,
        session.history_floor_event,
        tuple(session.history),
        session.trade_history.query_snapshot(),
    )


_DELIVERY_INDEX = attrgetter("delivery_index")


def _retained_batches(history, *, start_delivery, stop_delivery):
    if isinstance(history, tuple):
        # Retained deliveries strictly increase but need not be contiguous.
        first = bisect_left(history, start_delivery, key=_DELIVERY_INDEX)
        stop = bisect_right(history, stop_delivery, lo=first, key=_DELIVERY_INDEX)
        return map(history.__getitem__, range(first, stop))
    return (
        batch
        for batch in history
        if start_delivery <= batch.delivery_index <= stop_delivery
    )


def market_data(session, request):
    """Owned projection, including replay's thread-affine reader path."""
    return _project_market_data(
        request,
        session_id=session.id,
        generation=session.generation,
        source_identity=session.source_identity,
        streams=session.streams,
        key=session.key,
        books=session.replay.books() if session.replay else session.live_books,
        now=session._now(),
        highwater=(
            session.replay.cursor.delivery_index if session.replay else session.delivery
        ),
        floor=1 if session.replay else session.history_floor,
        floor_event=-1 if session.replay else session.history_floor_event,
        trade_history=session.trade_history,
        read_batches=session.reader.iter_batches
        if session.replay
        else partial(_retained_batches, session.history),
    )


def _project_market_data(
    request,
    *,
    session_id,
    generation,
    source_identity,
    streams,
    key,
    books,
    now,
    highwater,
    floor,
    floor_event,
    trade_history,
    read_batches,
):
    from .runtime import _book_presentation, dto

    delivery, offset = int(request.after_delivery), request.after_event
    floor_cursor = max((floor - 1, floor_event), trade_history.floor_cursor)
    gap = delivery > highwater or (delivery, offset) < floor_cursor
    if gap:
        delivery, offset = floor_cursor
    cursor = {"delivery": str(delivery), "event": offset}
    selected = next(
        (
            spec.instrument
            for spec in streams
            if spec.key == key and spec.key.channel in ("book", "trade", "trades")
        ),
        None,
    )
    instruments = {}
    for spec in streams:
        if spec.key.channel not in ("book", "trade", "trades"):
            continue
        instrument = spec.instrument
        if (
            selected is None
            or instrument.base.asset_id != selected.base.asset_id
            or instrument.market_type != selected.market_type
            or (
                instrument.instrument_id != selected.instrument_id
                and (
                    not instrument.streamable
                    or not (
                        instrument.quote.asset_id == selected.quote.asset_id
                        or (
                            instrument.quote.asset_id in ("USD", "USDT", "USDC")
                            and selected.quote.asset_id in ("USD", "USDT", "USDC")
                        )
                    )
                )
            )
        ):
            continue
        identity = str(instrument.instrument_id)
        # The display catalogue describes books; trade leases can retain an
        # older pinned version and must not replace the book's descriptor.
        if spec.key.channel == "book" or identity not in instruments:
            # Ownership already chose these exact products. Display eligibility
            # never ranks or substitutes another quote/product from their venue.
            instruments[identity] = instrument
    specs = {spec.stream_id: spec for spec in streams}
    book_instruments = {
        (spec.key, spec.instrument.metadata_version): spec.instrument
        for spec in streams
        if spec.key.channel == "book"
    }
    presented_books = []
    with localcontext(DECIMAL_CONTEXT):
        for book in books:
            if str(book.key.instrument_id) not in instruments:
                continue
            instrument = book_instruments.get((book.key, book.metadata_version))
            if instrument is None:
                continue
            presented = _book_presentation(book)
            for side in ("bids", "asks"):
                for level, native in zip(presented[side], getattr(book, side)):
                    base, quote = _valuation(instrument, native.price, native.quantity)
                    level.update(base_quantity=dto(base), quote_notional=dto(quote))
            presented["eligibility"] = (
                dto(evaluate(book, instrument, "display", now, EligibilityPolicy()))
                if now is not None
                else None
            )
            presented_books.append(presented)

        start = max(floor, delivery, 1)
        batches = (
            read_batches(start_delivery=start, stop_delivery=highwater)
            if start <= highwater
            else ()
        )
        trades: list[dict[str, object]] = []
        boundaries: list[dict[str, object]] = []
        scanned = 0
        batch_count = 0
        response_bytes = 0
        has_more = False
        try:
            for batch in batches:
                batch_count += 1
                if batch_count > MAX_SCAN_BATCHES:
                    has_more = True
                    break
                if batch.delivery_index == delivery and offset >= len(batch.events):
                    raise ValueError("market cursor event is outside its delivery")
                for index, event in enumerate(batch.events):
                    if batch.delivery_index == delivery and index <= offset:
                        continue
                    if (
                        scanned == MAX_SCAN_EVENTS
                        or len(trades) + len(boundaries) >= request.limit
                    ):
                        has_more = True
                        break
                    scanned += 1
                    next_cursor = {
                        "delivery": str(batch.delivery_index),
                        "event": index,
                    }
                    spec = specs.get(event.stream_id)
                    if spec is None:
                        cursor = next_cursor
                        continue
                    payload = event.payload
                    event_boundaries = []
                    if isinstance(payload, Gap) or (
                        isinstance(payload, Control)
                        and payload.kind
                        in ("reset", "disconnect", "source_change", "rejection")
                    ):
                        targets = (
                            dict.fromkeys((event.stream_id, *payload.affected_streams))
                            if isinstance(payload, Gap)
                            else (event.stream_id,)
                        )
                        for target in targets:
                            affected = specs.get(target)
                            if (
                                affected is None
                                or affected.key.channel not in ("trade", "trades")
                                or str(affected.instrument.instrument_id)
                                not in instruments
                            ):
                                continue
                            event_boundaries.append(
                                {
                                    "instrument_id": str(
                                        affected.instrument.instrument_id
                                    ),
                                    "stream_id": str(target),
                                    "cursor": next_cursor,
                                    "asof": dto(event.ref()),
                                    "display_time_ns": (
                                        str(stamp)
                                        if (stamp := trade_history.display_time(event))
                                        is not None
                                        else None
                                    ),
                                    "kind": (
                                        "gap"
                                        if isinstance(payload, Gap)
                                        else payload.kind
                                    ),
                                    "reason": payload.reason_code,
                                }
                            )
                    presented = None
                    admitted = trade_history.admitted.get((batch.delivery_index, index))
                    if (
                        isinstance(payload, Trade)
                        and str(event.key.instrument_id) in instruments
                        and admitted is not None
                    ):
                        base, quote = (
                            _valuation(spec.instrument, payload.price, payload.quantity)
                            if payload.quantity_unit == spec.instrument.quantity_unit
                            else (None, None)
                        )
                        presented = {
                            **dto(
                                TapePrint(
                                    payload,
                                    event.ref(),
                                    str(event.stream_id),
                                    base,
                                    quote,
                                )
                            ),
                            "instrument_id": str(event.key.instrument_id),
                            "display_time_ns": str(admitted.display_time_ns),
                            "cursor": next_cursor,
                            # Exactly the native analytics continuity tuple. Consumers
                            # compare it per stream across pages; heartbeats are not
                            # discontinuities and need no display record.
                            "source_identity": {
                                "session_id": str(event.session_id),
                                "segment_id": str(event.segment_id),
                                "clock_id": event.clock_id,
                                "connection_epoch": str(event.connection_epoch),
                            },
                        }
                    size = sum(len(repr(item)) for item in event_boundaries)
                    if presented is not None:
                        size += len(repr(presented))
                    # A fan-out gap is atomic at one canonical cursor. Never split
                    # its affected streams across pages and silently lose siblings.
                    count = len(event_boundaries) + (presented is not None)
                    if (trades or boundaries) and (
                        len(trades) + len(boundaries) + count > request.limit
                        or response_bytes + size > 2 * 1024 * 1024
                    ):
                        has_more = True
                        break
                    response_bytes += size
                    cursor = next_cursor
                    boundaries.extend(event_boundaries)
                    if presented is not None:
                        trades.append(presented)
                if has_more:
                    break
                cursor = {
                    "delivery": str(batch.delivery_index),
                    "event": len(batch.events) - 1,
                }
        finally:
            close = getattr(batches, "close", None)
            if close is not None:
                close()
    return {
        "version": "1",
        "session_id": session_id,
        "generation": str(generation),
        "cursor": cursor,
        "highwater": str(highwater),
        "gap": gap,
        "retention": {
            "floor": {"delivery": str(floor_cursor[0]), "event": floor_cursor[1]},
            "stream_floors": {
                stream: {"delivery": str(position[0]), "event": position[1]}
                for stream, position in trade_history.stream_floors.items()
            },
        },
        "has_more": has_more,
        "books": presented_books,
        "instruments": dto(tuple(instruments.values())),
        "owned_trade_streams": [
            {
                "instrument_id": str(spec.instrument.instrument_id),
                "stream_id": str(spec.stream_id),
            }
            for spec in streams
            if spec.key.channel in ("trade", "trades")
            and str(spec.instrument.instrument_id) in instruments
        ],
        "loss_frontiers": [
            {
                "instrument_id": identity,
                "stream_id": stream,
                "reason": reason,
                "through": {"delivery": str(cursor[0]), "event": cursor[1]},
            }
            for stream, (identity, reason, cursor) in sorted(
                trade_history.stream_losses.items()
            )
            if identity in instruments
        ],
        "trades": trades,
        "boundaries": boundaries,
        "now": dto(now),
        "display_frontier_ns": (
            str(frontier) if (frontier := trade_history.now_ns) is not None else None
        ),
        "source_identity": source_identity,
        "time_basis": "receive_utc",
        "display_time_reasons": sorted(trade_history.reasons_for(instruments)),
    }
