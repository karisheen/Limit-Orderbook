"""Single-owner deterministic downstream projection shared by capture and replay.

The recorder owns this projection on its writer thread: it never snapshots a live
supervisor's concurrently mutating reducer. Raw replay uses the live pure decode
and normalized evidence helpers; normalized replay omits only source decoding.
"""

from collections import OrderedDict
from dataclasses import replace
from hashlib import sha256
from itertools import batched
from typing import TYPE_CHECKING, Iterable

from .adapter_catalog import create_adapter
from .adapters.base import Adapter
from .book import Book, BookCheckpoint, BookReducer, ReducerState
from .events import Control, EventEnvelope, Gap, RawFrame, SegmentId, StreamId
from .ingestion import decode_frame, make_snapshot_reducer, normalize_events
from .quality import SourceMode
from .wire import WIRE_SCHEMA_VERSION, _json_bytes, dumps, loads, to_wire

if TYPE_CHECKING:
    from .recording import RecordedBatch, StreamSpec

_STATE_FRAGMENT_MAX_BYTES = 1_048_576
_STATE_FRAGMENT_MAX_ENTRIES = 256
# Canonical dumps((states, dedup)): the envelope schema is a JSON number,
# while the two tuple values and each stream entry are JSON arrays.
_STATE_HASH_PREFIX = (
    b'{"schema_version":' + _json_bytes(WIRE_SCHEMA_VERSION) + b',"value":[['
)

_Auxiliary = tuple[
    int,
    int,
    str,
    tuple[tuple[str, str, int, str, bool, str], ...],
    tuple[tuple[str, str, str, str], ...],
]


def adapter_for_stream(spec: "StreamSpec") -> Adapter:
    """Select only built-in adapters; manifests cannot name executable classes."""
    config = dict(spec.adapter_config)
    if spec.key.venue == "hyperliquid":
        if set(config) - {"dex"}:
            raise ValueError("unsupported Hyperliquid adapter configuration")
        from .adapters.hyperliquid import HyperliquidAdapter

        adapter: Adapter = HyperliquidAdapter(dex=config.get("dex", ""))
    else:
        if config:
            raise ValueError("unsupported adapter configuration")
        adapter = create_adapter(spec.key.venue)
    prototype = adapter.new_reducer(spec.instrument, spec.key)
    if (prototype.adapter_revision, prototype.config_hash) != (
        spec.adapter_revision,
        spec.config_hash,
    ):
        raise ValueError("incompatible recorded adapter revision/configuration")
    return adapter


class RecordingProjection:
    """Bounded stream state; caller serializes access at delivery boundaries."""

    def __init__(
        self,
        streams: Iterable["StreamSpec"] = (),
        *,
        dedup_capacity: int = 50_000,
        poll_interval: float = 2.0,
    ):
        if type(dedup_capacity) is not int or dedup_capacity < 1:
            raise ValueError("invalid dedup capacity")
        if not 0 < poll_interval < float("inf"):
            raise ValueError("invalid polling interval")
        self.dedup_capacity = dedup_capacity
        self.poll_interval = poll_interval
        self.specs: dict[StreamId, StreamSpec] = {}
        self.adapters: dict[StreamId, Adapter] = {}
        self.reducers: dict[StreamId, BookReducer] = {}
        self.modes: dict[StreamId, SourceMode] = {}
        self.dedup: OrderedDict[tuple[str, str, str, str], None] = OrderedDict()
        self._checkpoint_cache: dict[StreamId, BookCheckpoint] = {}
        self._state_fragments: dict[StreamId, tuple[bytes, bytes]] = {}
        self._state_fragment_bytes = 0
        for spec in streams:
            self.register_stream(spec)

    def register_stream(self, spec: "StreamSpec") -> None:
        if spec.stream_id in self.specs:
            if self.specs[spec.stream_id] != spec:
                raise ValueError("stream metadata replacement is forbidden")
            return
        self.adapters[spec.stream_id] = adapter_for_stream(spec)
        self.specs[spec.stream_id] = spec

    def _start(
        self,
        stream_id: StreamId,
        epoch: int,
        segment_id: SegmentId,
        mode: SourceMode,
        *,
        capture_complete: bool = True,
    ) -> BookReducer:
        spec, adapter = self.specs[stream_id], self.adapters[stream_id]
        if mode == "rest_snapshot":
            reducer = make_snapshot_reducer(
                adapter,
                spec.instrument,
                spec.key,
                epoch=epoch,
                segment_id=segment_id,
                poll_interval=self.poll_interval,
            )
        else:
            reducer = adapter.new_reducer(spec.instrument, spec.key)
            reducer.reset(epoch, segment_id)
        reducer.quality = replace(reducer.quality, capture_complete=capture_complete)
        self.reducers[stream_id], self.modes[stream_id] = reducer, mode
        return reducer

    def _ensure(self, event: EventEnvelope) -> BookReducer:
        spec = self.specs.get(event.stream_id)
        if (
            spec is None
            or spec.key != event.key
            or (spec.instrument.metadata_version != event.instrument_metadata_version)
        ):
            raise ValueError("unregistered or incompatible event stream")
        reducer = self.reducers.get(event.stream_id)
        if isinstance(event.payload, Control) and event.payload.kind == "source_change":
            if reducer is not None and event.connection_epoch <= reducer.epoch:
                raise ValueError("nonadvancing recorded source epoch")
            return self._start(
                event.stream_id,
                event.connection_epoch,
                event.segment_id,
                event.source_mode,
                capture_complete=(
                    (reducer.quality.capture_complete if reducer else True)
                    and event.payload.detail != "capture_incomplete"
                ),
            )
        if reducer is None:
            reducer = self._start(
                event.stream_id,
                event.connection_epoch,
                event.segment_id,
                event.source_mode,
            )
        return reducer

    def apply_batch(self, batch: "RecordedBatch") -> tuple[EventEnvelope, ...]:
        return self.apply_events(batch.events)

    def apply_events(
        self,
        events: tuple[EventEnvelope, ...],
        *,
        decoded: bool = False,
        recorded_events: tuple[EventEnvelope, ...] | None = None,
    ) -> tuple[EventEnvelope, ...]:
        if not events:
            return ()
        first = events[0]
        self._checkpoint_cache.pop(first.stream_id, None)
        self._invalidate_state_fragment(first.stream_id)
        reducer = self._ensure(first)
        # Live source controls announce the already-reset reducer, not a second
        # invalidation of its pristine state. Preserve their observer delivery.
        if isinstance(first.payload, Control) and first.payload.kind == "source_change":
            if len(events) != 1:
                raise ValueError("source change must be a separate transaction")
            return events
        reduction = (
            reducer.invalidate(first)
            if len(events) == 1 and isinstance(first.payload, Gap)
            else reducer.apply(events)
        )
        return normalize_events(
            events,
            reduction.events,
            self.dedup,
            self.dedup_capacity,
            recovery=reduction.recovery,
            recorded_events=recorded_events if decoded else events,
        )

    def process_raw(
        self,
        frame: RawFrame,
        *,
        segment_id: SegmentId,
        source_mode: SourceMode,
        recorded_events: tuple[EventEnvelope, ...] | None = None,
    ) -> tuple[EventEnvelope, ...]:
        spec = self.specs[frame.stream_id]
        events = decode_frame(
            self.adapters[frame.stream_id],
            spec.instrument,
            spec.key,
            frame,
            SegmentId(segment_id),
            source_mode,
        )
        if recorded_events is not None:
            if len(events) != len(recorded_events):
                raise ValueError("recorded transaction length differs from source")
            # Local processing observations are not present in exchange bytes.
            # Restore them before reduction so staged-event checkpoints match
            # normalized replay; the caller still compares all native evidence.
            events = tuple(
                replace(
                    event,
                    process_start_mono_ns=recorded.process_start_mono_ns,
                    process_end_mono_ns=recorded.process_end_mono_ns,
                    publish_mono_ns=recorded.publish_mono_ns,
                )
                for event, recorded in zip(events, recorded_events, strict=True)
            )
        return self.apply_events(events, decoded=True, recorded_events=recorded_events)

    def books(self) -> tuple[Book, ...]:
        return tuple(
            reducer.book
            for _, reducer in sorted(self.reducers.items())
            if reducer.book is not None
        )

    def _checkpoints(self) -> dict[StreamId, BookCheckpoint]:
        for stream, reducer in self.reducers.items():
            if stream not in self._checkpoint_cache:
                self._checkpoint_cache[stream] = reducer.checkpoint()
        return self._checkpoint_cache

    def checkpoints(self) -> tuple[BookCheckpoint, ...]:
        return tuple(
            checkpoint
            for _, checkpoint in sorted(self._checkpoints().items())
            if checkpoint.stream_id is not None
        )

    def checkpoint_state(self) -> bytes:
        streams = []
        checkpoints = self._checkpoints()
        for stream_id, reducer in sorted(self.reducers.items()):
            checkpoint = checkpoints[stream_id]
            streams.append(
                (
                    str(stream_id),
                    self.modes[stream_id],
                    reducer.epoch,
                    str(reducer.segment_id),
                    reducer.quality.capture_complete,
                    checkpoint.state_hash if checkpoint.stream_id is not None else "",
                )
            )
        return dumps(
            (
                2,
                self.dedup_capacity,
                str(self.poll_interval),
                tuple(streams),
                tuple(self.dedup),
            ),
            canonical=False,
        )

    def restore(
        self,
        checkpoints: Iterable[BookCheckpoint],
        auxiliary: bytes,
    ) -> None:
        version, capacity, interval, streams, dedup = loads(auxiliary, _Auxiliary)
        if (
            version not in (1, 2)
            or capacity != self.dedup_capacity
            or interval != str(self.poll_interval)
        ):
            raise ValueError("incompatible projection checkpoint")
        # Version 1 could persist a falsely complete Binance spot bridge after
        # inherited capture loss. Even a later REST checkpoint can carry that
        # erased history, so do not trust its current source mode or loss bit.
        # Reject only the affected reconstruction family; ReplaySession either
        # rebuilds from immutable deliveries or explicitly rejects the seek.
        if version == 1 and any(
            (spec := self.specs[StreamId(row[0])]).key.venue == "binance-global"
            and spec.key.api_family == "spot-v3"
            and spec.key.channel == "book"
            and spec.instrument.metadata_status != "streaming_only"
            for row in streams
        ):
            raise ValueError("legacy_binance_capture_quality")
        if len(dedup) > capacity or len(set(dedup)) != len(dedup):
            raise ValueError("invalid checkpoint dedup history")
        saved: dict[StreamId | None, BookCheckpoint] = {}
        for checkpoint in checkpoints:
            if checkpoint.stream_id in saved:
                raise ValueError("duplicate projection stream checkpoint")
            saved[checkpoint.stream_id] = checkpoint
        required = {StreamId(row[0]) for row in streams if row[5]}
        if set(saved) != required or len({row[0] for row in streams}) != len(streams):
            raise ValueError("incomplete projection checkpoint group")
        candidate = RecordingProjection(
            self.specs.values(),
            dedup_capacity=self.dedup_capacity,
            poll_interval=self.poll_interval,
        )
        for stream, mode, epoch, segment, complete, state_hash in streams:
            stream_id = StreamId(stream)
            if mode not in (
                "ws_delta",
                "ws_snapshot",
                "rest_snapshot",
                "demo",
                "replay",
            ):
                raise ValueError("invalid checkpoint source mode")
            reducer = candidate._start(
                stream_id,
                epoch,
                SegmentId(segment),
                mode,
                capture_complete=complete,
            )
            if state_hash:
                checkpoint = saved[stream_id]
                if checkpoint.state_hash != state_hash:
                    raise ValueError("checkpoint group state mismatch")
                reducer.restore(checkpoint)
                if (
                    reducer.epoch != epoch
                    or reducer.segment_id != segment
                    or reducer.quality.capture_complete != complete
                ):
                    raise ValueError("checkpoint auxiliary state mismatch")
        candidate.dedup.update((identity, None) for identity in dedup)
        self.reducers, self.modes, self.dedup = (
            candidate.reducers,
            candidate.modes,
            candidate.dedup,
        )
        self._checkpoint_cache.clear()
        self._state_fragments.clear()
        self._state_fragment_bytes = 0

    def _invalidate_state_fragment(self, stream: StreamId) -> None:
        cached = self._state_fragments.pop(stream, None)
        if cached is not None:
            self._state_fragment_bytes -= len(cached[0]) + len(cached[1])

    def _state_fragment(self, stream: StreamId, reducer: BookReducer) -> bytes:
        # Checkpoint afresh: even unchanged revisions can have externally changed
        # epoch/protocol fields. Only exact, plain immutable bytes permit reuse.
        raw = reducer.checkpoint().reducer_state
        cached = self._state_fragments.get(stream)
        if type(raw) is bytes and cached is not None and raw == cached[0]:
            return cached[1]
        self._invalidate_state_fragment(stream)
        # Validate the entire original payload, including diagnostic last_event,
        # before excluding that field from the canonical hash preimage.
        state = loads(raw, ReducerState)
        fragment = _json_bytes(to_wire(replace(state, last_event=None)))
        size = len(raw) + len(fragment)
        if (
            type(raw) is bytes
            and len(self._state_fragments) < _STATE_FRAGMENT_MAX_ENTRIES
            and size <= _STATE_FRAGMENT_MAX_BYTES - self._state_fragment_bytes
        ):
            self._state_fragments[stream] = (raw, fragment)
            self._state_fragment_bytes += size
        return fragment

    @property
    def book_hash(self) -> str:
        return sha256(dumps(self.books())).hexdigest()

    @property
    def state_hash(self) -> str:
        # Last source-envelope payload/checksum differs legitimately after dedup
        # and accepted checksum annotation. It is diagnostic, not future state:
        # identity/order, protocol buffers, quality, levels and dedup are retained.
        digest = sha256(_STATE_HASH_PREFIX)
        for index, (stream, reducer) in enumerate(sorted(self.reducers.items())):
            stream_name, mode = str(stream), self.modes[stream]
            fragment = self._state_fragment(stream, reducer)
            if index:
                digest.update(b",")
            digest.update(b"[")
            digest.update(_json_bytes(to_wire(stream_name)))
            digest.update(b",")
            digest.update(_json_bytes(to_wire(mode)))
            digest.update(b",")
            digest.update(fragment)
            digest.update(b"]")
        # Close states, then emit the ordered dedup array and close the envelope.
        digest.update(b"],[")
        # Bound wire conversion while amortizing canonical JSON serialization.
        # Hash each array interior without copying its serialized bytes.
        for index, chunk in enumerate(batched(self.dedup, 64)):
            if index:
                digest.update(b",")
            digest.update(memoryview(_json_bytes(to_wire(chunk)))[1:-1])
        digest.update(b"]]}")
        return digest.hexdigest()
