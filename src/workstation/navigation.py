"""Worker-local, immutable terminal cuts. No persisted or caller-supplied state.

Only a successful ordered navigation (or its ordered suffix) can mint a cut.
The public replay session remains the linear reference for arbitrary observers.
"""

from collections import OrderedDict
from dataclasses import dataclass
from sys import getsizeof
from typing import TYPE_CHECKING

from . import market_presentation, positioning, visuals
from .alerts import AlertEngine
from .analytics import AnalyticsEngine, TapePrint
from .book import ReducerState
from .context import ContextEngine
from .demo_memory import MemoryReplaySource
from .events import StreamId, SubscriptionKey
from .market_presentation import AdmittedTradeHistory, TradeHistoryCheckpoint
from .paper import PaperCheckpoint, PaperEngine
from .positioning import PositioningHistory
from .quality import ClockReading, SourceMode
from .recording import RecordedBatch, RecordingReader
from .replay import ReplayCursor, ReplaySession
from .visuals import VisualHistory

if TYPE_CHECKING:
    from .runtime import ClientSession

_MAX_CUTS = 3
_MAX_BYTES = 64 * 1024 * 1024
_GROUP = (
    VisualHistory,
    AdmittedTradeHistory,
    PositioningHistory,
    ContextEngine,
    AlertEngine,
    PaperEngine,
)


def _profile():
    return (
        tuple(
            (cls.observer_id, cls.version, cls.reset, cls.on_batch)
            for cls in (*_GROUP, AnalyticsEngine)
        ),
        visuals.SAMPLING,
        visuals.TIME_AXIS_PROJECTION,
        visuals.WALL_OFFSET_CHANGE_THRESHOLD_NS,
        visuals.MAX_COLUMNS,
        visuals.MAX_TRADES,
        visuals.MAX_BYTES,
        visuals.MAX_TIME_AXIS_SEGMENTS,
        market_presentation.MAX_TRADE_ROWS,
        market_presentation.MAX_TRADE_BYTES,
        market_presentation.MAX_CLOCK_ORIGINS,
        positioning.MAX_MINUTES,
    )


@dataclass(frozen=True)
class _Cut:
    owner: object
    cursor: ReplayCursor
    reducers: tuple[tuple[StreamId, SourceMode, ReducerState], ...]
    dedup: tuple[tuple[str, str, str, str], ...]
    elapsed: int
    reading: ClockReading | None
    source_reading: ClockReading | None
    frontiers: tuple[tuple[str, int], ...]
    discontinuities: int
    visual: tuple
    visual_bytes: int
    admitted_batch: RecordedBatch | None
    admitted: tuple[TapePrint, ...]
    complete: bool
    trades: TradeHistoryCheckpoint
    positioning: bytes
    context: tuple
    alerts: bytes
    paper: PaperCheckpoint

    @classmethod
    def capture(cls, owner: object, replay: ReplaySession) -> "_Cut":
        replay.require_healthy()
        visual, trades, positions, context, alerts, paper = replay.observers
        assert isinstance(visual, VisualHistory) and isinstance(
            trades, AdmittedTradeHistory
        )
        assert isinstance(context, ContextEngine) and isinstance(paper, PaperEngine)
        engine, projection, clock = visual.engine, replay.projection, replay.clock
        return cls(
            owner,
            replay.cursor,
            tuple(
                (key, projection.modes[key], reducer._state())
                for key, reducer in projection.reducers.items()
            ),
            tuple(projection.dedup),
            clock.virtual_mono_ns,
            clock.reading,
            clock.source_reading,
            tuple(clock._frontiers.items()),
            clock.discontinuities,
            visual._navigation_state(),
            visual.accounted_bytes,
            engine._admitted_batch,
            tuple(engine._admitted),
            engine._admitted_complete,
            trades._state(),
            positions.checkpoint(),
            context._state(),
            alerts.checkpoint(),
            paper._state(),
        )

    def charge(self) -> int:
        # Immutable tuples, frozen domain records and scalars only. Count shared
        # samples/books once inside this cut, independently across different cuts.
        stack: list = [self]
        seen: set[int] = set()
        size = 0
        while stack and size <= _MAX_BYTES:
            item = stack.pop()
            address = id(item)
            if address in seen:
                continue
            seen.add(address)
            size += getsizeof(item)
            if isinstance(item, (tuple, frozenset)):
                stack.extend(item)
            elif hasattr(type(item), "__dataclass_fields__"):
                data = vars(item)
                size += getsizeof(data)
                stack.extend(data.values())
        return size

    def install(self, candidate: ReplaySession) -> None:
        visual, trades, positions, context, alerts, paper = candidate.observers
        assert isinstance(visual, VisualHistory) and isinstance(
            trades, AdmittedTradeHistory
        )
        assert isinstance(context, ContextEngine) and isinstance(paper, PaperEngine)
        engine, projection, clock = visual.engine, candidate.projection, candidate.clock
        for stream, mode, state in self.reducers:
            reducer = projection._start(stream, state.epoch, state.segment_id, mode)
            reducer._restore_state(state)
        projection.dedup = OrderedDict.fromkeys(self.dedup)
        clock.virtual_mono_ns, clock.reading, clock.source_reading = (
            self.elapsed,
            self.reading,
            self.source_reading,
        )
        clock._frontiers, clock.discontinuities = (
            dict(self.frontiers),
            self.discontinuities,
        )
        visual._restore_state(self.visual, native=True)
        engine._admitted_batch = self.admitted_batch
        engine._admitted.extend(self.admitted)
        engine._admitted_complete = self.complete
        trades._restore_state(self.trades)
        positions.restore(self.positioning)
        context._restore_state(self.context)
        alerts.restore(self.alerts)
        paper._restore_state(self.paper)
        candidate.cursor = self.cursor
        # In addition to private authorship, check the entire restored native
        # state, including retention charges and bookless protocol diagnostics.
        if _Cut.capture(self.owner, candidate) != self:
            raise ValueError("incomplete terminal observer restore")
        candidate._close_iterator()
        candidate._iterator = iter(
            candidate.reader.iter_batches(start_delivery=self.cursor.delivery_index + 1)
        )
        candidate.checkpoint_status = "observer_cut_restored"


class Navigation:
    """One cache per client. Never detach/retain the externally visible owner."""

    def __init__(self, session: "ClientSession") -> None:
        replay = session.replay
        assert replay is not None and session.engine is not None
        self._owner = object()
        self._profile = _profile()
        self._config = session.engine.config
        self._source = session.source_identity
        self._source_id = session.source_id
        self._descriptor = replay.source
        self._positioning_streams = tuple(session.positioning.specs.values())
        self._registered = replay.observers
        self._streams = session.streams
        self._reader = replay.reader
        self._cuts: OrderedDict[tuple[SubscriptionKey, int], tuple[_Cut, int]] = (
            OrderedDict()
        )
        self._bytes = 0

    def clear(self) -> None:
        self._cuts.clear()
        self._bytes = 0

    def _eligible(self, session: "ClientSession") -> bool:
        replay, reader, engine = session.replay, self._reader, session.engine
        if not (
            type(replay) is ReplaySession
            and not replay.failed
            and replay.mode == "normalized"
            and replay.reader is session.reader is reader
            and session.source_identity == self._source
            and session.source_id == self._source_id
            and replay.source is self._descriptor
            and replay.observers is self._registered
            and replay.source.streams is session.streams is self._streams
            and (
                type(reader) is MemoryReplaySource
                and reader._owns_evidence()
                and replay.source is reader.descriptor
                or type(reader) is RecordingReader
                and reader._navigation_ready()
            )
            and type(engine) is AnalyticsEngine
            and engine.config is self._config
            and engine.streams is self._streams
            and self._profile == _profile()
            and replay.observers == session._observers()
        ):
            return False
        if any(
            type(item) is not cls
            or any(
                name in vars(item)
                for name in ("on_batch", "reset", "version", "observer_id")
            )
            for item, cls in zip(
                (*replay.observers, engine), (*_GROUP, AnalyticsEngine), strict=True
            )
        ):
            return False
        visual, trades, positions, context, alerts, paper = session._observers()
        return (
            visual.engine is trades.engine is alerts.analytics is engine
            and positions.clock is trades
            and len(trades.specs) == len(self._streams)
            and all(trades.specs.get(spec.stream_id) is spec for spec in self._streams)
            and len(positions.specs) == len(self._positioning_streams)
            and all(
                positions.specs.get(spec.stream_id) is spec
                for spec in self._positioning_streams
            )
            and visual.key == session.key
            and paper._archive_enabled
            and visual._configured_source_identity
            == visual.source_identity
            == paper.source_id
            == self._source
            and paper.store is session.paper_store
            and context.streams
            is alerts.streams
            is paper._initial_streams
            is self._streams
            and not alerts._commands
            and not paper._commands
            and paper._run is None
            and paper._baseline is None
            and paper.frozen_reason is None
        )

    def _check_files(self, *, before: bool = False) -> None:
        if type(self._reader) is RecordingReader:
            self._reader._check_navigation_files(
                self._source.rsplit(":", 1)[1], before=before
            )

    def _candidate(
        self, session: "ClientSession", key: SubscriptionKey, target: int
    ) -> ReplaySession | None:
        best = max(
            (at for identity, at in self._cuts if identity == key and at <= target),
            default=0,
        )
        if not best:
            return None
        entry = key, best
        cut, _ = self._cuts[entry]
        if cut.owner is not self._owner or cut.cursor.delivery_index != best:
            self.clear()
            return None
        assert session.paper_store is not None and session.replay is not None
        engine = AnalyticsEngine(self._streams, self._config)
        visual = VisualHistory(engine, key, source_identity=self._source)
        trades = AdmittedTradeHistory(self._streams, engine)
        paper = PaperEngine(
            self._streams, session.paper_store, self._source, archive_enabled=False
        )
        candidate = ReplaySession(
            self._reader,
            observers=(
                visual,
                trades,
                PositioningHistory(self._streams, trades),
                ContextEngine(self._streams),
                AlertEngine(self._streams, engine),
                paper,
            ),
            checkpoint_policy=session.replay.checkpoint_policy,
        )
        try:
            cut.install(candidate)
        except (ValueError, KeyError, TypeError):
            candidate.close()
            self.clear()
            return None
        try:
            candidate.clock.set_speed(session.replay.clock.speed)
            # Suffix failures are real replay failures, not cache misses.
            candidate._advance_to(target)
            self._check_files()
        except BaseException as exc:
            if candidate.failed:
                session.replay._fail(exc)
            candidate.close()
            raise
        self._cuts.move_to_end(entry)
        return candidate

    def seek(
        self,
        session: "ClientSession",
        key: SubscriptionKey,
        target: int,
        *,
        selecting: bool,
    ) -> None:
        replay, visual = session.replay, session.visuals
        assert replay is not None and visual is not None
        eligible = self._eligible(session)
        if not eligible:
            self.clear()
        candidate = None
        if eligible and target:
            self._check_files(before=True)
            candidate = self._candidate(session, key, target)
        if candidate is None:
            if selecting or visual.key != key:
                visual.select(key)
            replay.seek_delivery(target)
            if eligible and target:
                self._check_files()
        else:
            restored, trades, positions, context, alerts, paper = candidate.observers
            assert isinstance(restored, VisualHistory) and isinstance(
                trades, AdmittedTradeHistory
            )
            assert isinstance(positions, PositioningHistory) and isinstance(
                context, ContextEngine
            )
            assert isinstance(alerts, AlertEngine) and isinstance(paper, PaperEngine)
            restored.bucket_ns = visuals.SECOND if selecting else visual.bucket_ns
            paper._archive_enabled = True
            # One non-yielding worker publication under the session lock. No
            # reference into the retired owner or its pending iterator survives.
            replay.close()
            session.replay = replay = candidate
            self._registered = candidate.observers
            self._descriptor = candidate.source
            session.engine, session.visuals = restored.engine, restored
            session.trade_history, session.positioning = trades, positions
            session.context, session.alerts, session.paper = context, alerts, paper
        if not eligible or not target or (key, target) in self._cuts:
            return
        cut = _Cut.capture(self._owner, replay)
        charge = cut.charge()
        if charge > _MAX_BYTES:
            return
        while len(self._cuts) >= _MAX_CUTS or self._bytes + charge > _MAX_BYTES:
            _, (_, removed) = self._cuts.popitem(last=False)
            self._bytes -= removed
        self._cuts[key, target] = (cut, charge)
        self._bytes += charge
