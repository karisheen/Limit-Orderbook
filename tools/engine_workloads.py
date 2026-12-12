"""Finite synthetic engine histories; no transport, files, or caller-supplied data.

Raw bytes are interpreted by the production recording projection, not paired with
hand-authored market events. The steady/burst pair differs only in offered rate.
"""

from dataclasses import dataclass, replace
from decimal import Decimal
import json
from typing import Iterable, Iterator
from uuid import NAMESPACE_URL, uuid5

from src.workstation.adapter_catalog import create_adapter
from src.workstation.book import BookReducer
from src.workstation.demo import DEMO_CLOCK, DemoSource, demo_source
from src.workstation.events import (
    BookUpdate,
    Control,
    EventEnvelope,
    Gap,
    RawFrame,
    SegmentId,
    SessionId,
    StreamId,
    local_control_ref,
)
from src.workstation.projection import RecordingProjection
from src.workstation.quality import SourceMode
from src.workstation.recording import RecordedBatch, StreamSpec


NAMES = ("startup", "steady", "burst", "sustained", "forced", "deep")


@dataclass(frozen=True)
class Workload:
    streams: tuple[StreamSpec, ...]
    items: tuple[RawFrame | RecordedBatch, ...]
    rate: int
    session_id: str
    clock_id: str
    config: tuple[tuple[str, str], ...]
    provenance: str


def _segment(stream: StreamId, epoch: int) -> SegmentId:
    return SegmentId(f"{stream}-ws-{epoch}")


def _normalize(
    streams: tuple[StreamSpec, ...],
    inputs: Iterable[RawFrame | tuple[EventEnvelope, ...]],
    *,
    deep_stream: StreamId | None = None,
    sustained_stream: StreamId | None = None,
) -> tuple[RawFrame | RecordedBatch, ...]:
    projection = RecordingProjection(streams)
    positions: dict[StreamId, tuple[SegmentId, SourceMode]] = {}
    for spec in streams:
        capabilities = projection.adapters[spec.stream_id].capabilities(
            spec.instrument, spec.key
        )
        mode: SourceMode = "ws_delta" if capabilities.deltas else "ws_snapshot"
        positions[spec.stream_id] = (_segment(spec.stream_id, 1), mode)
    items: list[RawFrame | RecordedBatch] = []
    delivery = 0
    deep_step = 0
    sustained_step = 0
    for item in inputs:
        if isinstance(item, RawFrame):
            segment, mode = positions[item.stream_id]
            items.append(item)
            events = projection.process_raw(item, segment_id=segment, source_mode=mode)
            if item.stream_id == deep_stream:
                reducer = projection.reducers.get(item.stream_id)
                if reducer is None:
                    raise ValueError("deep fixture did not create a reducer")
                _validate_deep(reducer, events, deep_step)
                deep_step += 1
            if item.stream_id == sustained_stream:
                reducer = projection.reducers.get(item.stream_id)
                if reducer is None:
                    raise ValueError("sustained fixture did not create a reducer")
                _validate_sustained(reducer, events, sustained_step)
                sustained_step += 1
        else:
            first = item[0]
            positions[first.stream_id] = (first.segment_id, first.source_mode)
            events = projection.apply_batch(RecordedBatch(delivery + 1, item))
        if events:
            delivery += 1
            items.append(RecordedBatch(delivery, events))
    if deep_stream is not None and deep_step != 6:
        raise ValueError("deep fixture did not complete all six book transactions")
    if sustained_stream is not None and (
        sustained_step != 385 or delivery != 4620 or len(streams) != 12
    ):
        raise ValueError("sustained fixture lost its 385-tick, twelve-stream history")
    return tuple(items)


def _fixture_config(source: DemoSource) -> tuple[tuple[str, str], ...]:
    # Retain synthetic classification without claiming the complete demo scenario.
    return (
        ("fixture_version", "3"),
        ("fixture_sha256", source.fixture_hash),
    )


def _history_session(history: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"urn:limit-orderbook:engine:{history}"))


def _demo_config(source: DemoSource) -> tuple[tuple[str, str], ...]:
    # Keep the disk control's exact create_demo metadata, not an approximation.
    return _fixture_config(source) + (
        ("positioning_scenario", "ramp-signed-v1"),
        ("duration_seconds", str(source.duration_seconds)),
        ("source_cadence_hz", "1"),
    )


def _startup() -> Workload:
    source = demo_source(duration_seconds=1)
    return Workload(
        source.streams,
        _normalize(source.streams, source.inputs()),
        0,
        source.session_id,
        DEMO_CLOCK,
        _demo_config(source),
        source.provenance,
    )


def _usd_source(duration: int, *, two_assets: bool = False) -> DemoSource:
    source = demo_source(duration_seconds=duration)
    return replace(
        source,
        streams=tuple(
            spec
            for spec in source.streams
            if spec.instrument.venue in ("coinbase", "kraken")
            and (not two_assets or spec.instrument.base.ticker in ("BTC", "ETH"))
        ),
    )


def _sustained_inputs(
    inputs: Iterable[RawFrame], stream: StreamId
) -> Iterator[RawFrame]:
    """Expand only Coinbase BTC-USD depth, retaining its source framing and clock."""
    bid: Decimal
    ask: Decimal
    for item in inputs:
        if item.stream_id != stream:
            yield item
            continue
        message = json.loads(item.payload)
        event = message["events"][0]
        updates = event["updates"]
        # Reuse the demo's changing, lot-valid lexical quantity without converting
        # it through Decimal or inventing another Coinbase connection sequence.
        quantity = updates[0]["new_quantity"]
        if message["sequence_num"] == 0:
            bid = Decimal(updates[0]["price_level"])
            ask = Decimal(updates[1]["price_level"])
            ask_quantity = updates[1]["new_quantity"]
            updates.extend(
                {
                    "side": side,
                    "price_level": f"{touch + direction * level:.2f}",
                    "new_quantity": quantity if level == 128 else initial_quantity,
                }
                for side, touch, direction, initial_quantity in (
                    ("bid", bid, -1, quantity),
                    ("offer", ask, 1, ask_quantity),
                )
                for level in range(1, 256)
            )
        else:
            # Both off-touch levels change on every tick; the other 509 levels
            # remain resident while the original touch update stays intact.
            updates.extend(
                {
                    "side": side,
                    "price_level": f"{price:.2f}",
                    "new_quantity": quantity,
                }
                for side, price in (("bid", bid - 128), ("offer", ask + 128))
            )
        yield replace(item, payload=_json(message), payload_sha256="")


def _validate_sustained(
    reducer: BookReducer, events: tuple[EventEnvelope, ...], step: int
) -> None:
    """Reject shallow, stale, rejected or lexically altered normalized histories."""
    if len(events) != 1:
        raise ValueError("sustained fixture lost a book transaction")
    event = events[0]
    book = reducer.book
    if (
        not isinstance(event.payload, BookUpdate)
        or event.payload.kind != ("snapshot" if step == 0 else "delta")
        or len(event.payload.changes) != (512 if step == 0 else 3)
        or event.sequence is None
        or event.sequence.scope != "connection"
        or event.sequence.last != str(step)
        or not reducer.initialized
        or not reducer.synchronized
        or reducer.buffered_events
        or reducer.sequence != event.sequence
        or reducer.quality.integrity != "valid"
        or book is None
        or book.quality.integrity != "valid"
        or book.quality.source_mode != "ws_delta"
        or not book.quality.capture_complete
        or not book.quality.coverage.full_depth
        or len(book.bids) != 256
        or len(book.asks) != 256
    ):
        raise ValueError(
            f"sustained fixture failed depth/sequence validity at tick {step}"
        )
    quantity = f"{2 + step % 5}.000"
    expected = (
        (book.bids[0], f"{book.bids[0].price:.2f}", quantity),
        (book.asks[0], f"{book.asks[0].price:.2f}", "3.000"),
        (book.bids[128], f"{book.bids[0].price - 128:.2f}", quantity),
        (book.asks[128], f"{book.asks[0].price + 128:.2f}", quantity),
        (book.bids[-1], f"{book.bids[0].price - 255:.2f}", "2.000"),
        (book.asks[-1], f"{book.asks[0].price + 255:.2f}", "3.000"),
    )
    if any(
        str(level.price) != price or str(level.quantity) != size
        for level, price, size in expected
    ):
        raise ValueError(f"sustained fixture lost distinguishing levels at tick {step}")


def _stable(*, sustained: bool, burst: bool) -> Workload:
    # Twelve streams, each with tick zero and every subsequent tick. Removing
    # only explicit startup controls keeps real initial snapshots and all trades.
    # 12 * 121 = 1452 callbacks; 12 * 385 = 4620 crosses four default cadences.
    source = _usd_source(384 if sustained else 120)
    history = "usd-sustained-depth256-v2" if sustained else "usd-stable-v1"
    session_id = _history_session(f"{history}-{source.duration_seconds}s")
    inputs: Iterable[RawFrame] = (
        replace(item, session_id=SessionId(session_id))
        for item in source.inputs()
        if isinstance(item, RawFrame)
    )
    sustained_stream = None
    config = _fixture_config(source) + (("engine_history", history),)
    provenance = source.provenance
    if sustained:
        sustained_stream = next(
            spec.stream_id
            for spec in source.streams
            if spec.instrument.venue == "coinbase"
            and spec.instrument.native_symbol == "BTC-USD"
            and spec.key.channel == "book"
        )
        inputs = _sustained_inputs(inputs, sustained_stream)
        config += (
            ("depth_stream", str(sustained_stream)),
            ("levels_per_side", "256"),
            ("off_touch_level_index", "128"),
            ("ticks", "385"),
            ("deliveries", "4620"),
            ("offered_rate_per_second", "700"),
        )
        provenance += (
            f" engine_history={history}: synthetic Coinbase BTC-USD retains 256"
            " levels per side with changing level-128 sizes over 385 ticks;"
            " twelve streams, 4620 deliveries, offered at 700/s."
        )
    return Workload(
        source.streams,
        _normalize(source.streams, inputs, sustained_stream=sustained_stream),
        700 if sustained else 0 if burst else 500,
        session_id,
        DEMO_CLOCK,
        config,
        provenance,
    )


class _Receiver:
    """One explicit receive clock and advancing local source epochs."""

    def __init__(self, source: DemoSource, session_id: str):
        self.session_id = SessionId(session_id)
        self.wall = int(source.fixture["wall_ns"])
        self.mono = int(source.fixture["mono_ns"])
        self.ordinal = 0
        self.epochs = {spec.stream_id: 1 for spec in source.streams}

    def _receive(self) -> tuple[int, int, int]:
        self.ordinal += 1
        offset = self.ordinal * 1_000_000
        return self.ordinal, self.wall + offset, self.mono + offset

    def raw(
        self, stream: StreamId, payload: bytes, *, transport: str, endpoint: str
    ) -> RawFrame:
        ordinal, wall, mono = self._receive()
        epoch = self.epochs[stream]
        return RawFrame(
            self.session_id,
            stream,
            f"{stream}-{epoch}",
            epoch,
            DEMO_CLOCK,
            ordinal,
            wall,
            mono,
            transport,
            endpoint,
            payload,
        )

    def frame(self, template: RawFrame) -> RawFrame:
        return self.raw(
            template.stream_id,
            template.payload,
            transport=template.transport,
            endpoint=template.endpoint_id,
        )

    def local(
        self, spec: StreamSpec, payload: Control | Gap
    ) -> tuple[EventEnvelope, ...]:
        stream = spec.stream_id
        if isinstance(payload, Control) and payload.kind == "source_change":
            self.epochs[stream] += 1
        epoch = self.epochs[stream]
        ordinal, wall, mono = self._receive()
        return (
            EventEnvelope(
                session_id=self.session_id,
                segment_id=_segment(stream, epoch),
                stream_id=stream,
                key=spec.key,
                instrument_metadata_version=spec.instrument.metadata_version,
                connection_id=f"{stream}-{epoch}",
                connection_epoch=epoch,
                clock_id=DEMO_CLOCK,
                ingest_ordinal=ordinal,
                receive_wall_ns=wall,
                receive_mono_ns=mono,
                payload=payload,
                source_mode="ws_delta",
                raw_ref=local_control_ref(stream, ordinal),
            ),
        )


def _templates(source: DemoSource) -> dict[StreamId, list[RawFrame]]:
    """Obtain snapshot/update source-schema examples through demo_source.inputs."""
    templates: dict[StreamId, list[RawFrame]] = {}
    for item in source.inputs():
        if isinstance(item, RawFrame):
            templates.setdefault(item.stream_id, []).append(item)
    return templates


def _recoveries(spec: StreamSpec) -> tuple[Control | Gap, ...]:
    return (
        Gap(
            "synthetic_network_gap",
            continuity_lost=True,
            capture_lost=False,
            affected_streams=(spec.stream_id,),
        ),
        Control("reset", "synthetic_reset"),
        Control("disconnect", "synthetic_disconnect"),
    )


def _forced_inputs(
    source: DemoSource, receiver: _Receiver
) -> Iterator[RawFrame | tuple[EventEnvelope, ...]]:
    templates = _templates(source)
    for spec in source.streams:
        yield receiver.frame(templates[spec.stream_id][0])
    books = tuple(spec for spec in source.streams if spec.key.channel == "book")
    # All eight reducers start once. Four trade reducers stay cold throughout;
    # each book reactivates after the preceding books' eight recovery cycles.
    for cycle in range(32):
        spec = books[cycle // 8]
        snapshot, update = templates[spec.stream_id]
        for boundary in _recoveries(spec):
            yield receiver.local(spec, boundary)
            yield receiver.local(
                spec, Control("source_change", "ws_connect", "synthetic recovery")
            )
            yield receiver.frame(snapshot)
            yield receiver.frame(update)


def _forced() -> Workload:
    source = _usd_source(1, two_assets=True)
    receiver = _Receiver(source, _history_session("forced-v1"))
    return Workload(
        source.streams,
        _normalize(source.streams, _forced_inputs(source, receiver)),
        0,
        str(receiver.session_id),
        DEMO_CLOCK,
        _fixture_config(source)
        + (("engine_history", "forced-v1"), ("recovery_cycles", "32")),
        source.provenance,
    )


def _json(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _deep_inputs(
    source: DemoSource, receiver: _Receiver
) -> Iterator[RawFrame | tuple[EventEnvelope, ...]]:
    deep, other = source.streams
    snapshot = _templates(replace(source, streams=(other,)))[other.stream_id][0]
    yield receiver.frame(snapshot)
    adapter = create_adapter(deep.instrument.venue)
    endpoint = adapter.ws_endpoint(deep.instrument, deep.key)
    if endpoint is None:
        raise ValueError("deep synthetic fixture requires a WebSocket endpoint")

    def delta(
        first: int, last: int, bids: list[list[str]], asks: list[list[str]]
    ) -> RawFrame:
        return receiver.raw(
            deep.stream_id,
            _json(
                {
                    "stream": f"{deep.instrument.native_symbol.lower()}@depth@100ms",
                    "data": {
                        "e": "depthUpdate",
                        "s": deep.instrument.native_symbol,
                        "U": first,
                        "u": last,
                        "E": receiver.wall // 1_000_000 + last,
                        "b": bids,
                        "a": asks,
                    },
                }
            ),
            transport="ws",
            endpoint=endpoint,
        )

    # A real buffered bridge: U <= snapshot.lastUpdateId < u. Starting with
    # U=101 and a snapshot at 100 would be rejected by the production protocol.
    yield delta(100, 101, [["10000.00", "4.000"]], [["10001.00", "5.00"]])
    yield receiver.raw(
        deep.stream_id,
        _json(
            {
                "lastUpdateId": 100,
                "bids": [
                    [f"{price}.00", "1.000" if price % 2 == 0 else "1.00"]
                    for price in range(10_000, 5_000, -1)
                ],
                "asks": [
                    [f"{price}.00", "1.000" if price % 2 == 0 else "1.00"]
                    for price in range(10_001, 15_001)
                ],
            }
        ),
        transport="rest",
        endpoint=adapter.snapshot_request(deep.instrument, deep.key).endpoint_id,
    )
    # Keep the full book cold across unrelated forced boundaries. Three groups
    # give seven deep checkpoint copies including finalization, not hundreds.
    changes = (
        [["10000.00", "2.000"]],
        [["9999.00", "0.000"]],
        [["9999.00", "1.00"]],
    )
    for sequence, (bids, boundary) in enumerate(
        zip(changes, _recoveries(other), strict=True), 102
    ):
        yield delta(sequence, sequence, bids, [])
        yield receiver.local(other, boundary)
        yield receiver.local(
            other, Control("source_change", "ws_connect", "synthetic recovery")
        )
        yield receiver.frame(snapshot)
    yield delta(105, 105, [["5001.00", "2.00"]], [["15000.00", "3.000"]])


def _validate_deep(
    reducer: BookReducer, events: tuple[EventEnvelope, ...], step: int
) -> None:
    """Check the actual normalization state, before timing any consumer replay."""
    sequences = (
        ("100", "101"),
        (None, "100"),
        ("102", "102"),
        ("103", "103"),
        ("104", "104"),
        ("105", "105"),
    )
    if step >= len(sequences) or len(events) != 1:
        raise ValueError("deep fixture lost a book transaction")
    event = events[0]
    if (
        not isinstance(event.payload, BookUpdate)
        or event.payload.kind != ("snapshot" if step == 1 else "delta")
        or event.sequence is None
        or (event.sequence.first, event.sequence.last) != sequences[step]
    ):
        raise ValueError("deep fixture normalized an unexpected book transaction")
    if step == 0:
        if (
            reducer.initialized
            or reducer.synchronized
            or reducer.book is not None
            or reducer.buffered_events != events
        ):
            raise ValueError("deep fixture did not buffer its pre-snapshot bridge")
        return
    book = reducer.book
    if (
        not reducer.initialized
        or not reducer.synchronized
        or reducer.buffered_events
        or reducer.sequence is None
        or reducer.sequence.last != str(100 + step)
        or reducer.quality.integrity != "valid"
        or book is None
        or book.quality.integrity != "valid"
        or book.quality.source_mode != "ws_delta"
        or not book.quality.capture_complete
        or book.key.depth != 5000
        or len(book.bids) != (4999 if step == 3 else 5000)
        or len(book.asks) != 5000
    ):
        raise ValueError(f"deep fixture failed bridge/depth validity at step {step}")
    # Exact lexical spellings matter: Decimal equality alone hides lost scale.
    # The deletion must be observed before reinsertion, not inferred at the end.
    expected = (
        (book.bids[0], "10000.00", "4.000" if step == 1 else "2.000"),
        (
            book.bids[1],
            "9998.00" if step == 3 else "9999.00",
            "1.000" if step == 3 else "1.00",
        ),
        (book.bids[-1], "5001.00", "2.00" if step == 5 else "1.00"),
        (book.asks[0], "10001.00", "5.00"),
        (book.asks[-1], "15000.00", "3.000" if step == 5 else "1.000"),
    )
    if any(
        str(level.price) != price or str(level.quantity) != quantity
        for level, price, quantity in expected
    ):
        raise ValueError(
            f"deep fixture lost distinguishing lexical levels at step {step}"
        )


def _deep() -> Workload:
    source = demo_source(duration_seconds=1)
    prototype = next(
        spec
        for spec in source.streams
        if spec.instrument.venue == "binance-global"
        and spec.instrument.base.ticker == "BTC"
        and spec.key.channel == "book"
    )
    key = replace(prototype.key, depth=5000)
    reducer = create_adapter(prototype.instrument.venue).new_reducer(
        prototype.instrument, key
    )
    deep = replace(
        prototype,
        key=key,
        adapter_revision=reducer.adapter_revision,
        config_hash=reducer.config_hash,
    )
    other = next(
        spec
        for spec in source.streams
        if spec.instrument.venue == "kraken"
        and spec.instrument.base.ticker == "BTC"
        and spec.key.channel == "book"
    )
    source = replace(source, streams=(deep, other))
    receiver = _Receiver(source, _history_session("deep-v2"))
    return Workload(
        source.streams,
        _normalize(
            source.streams, _deep_inputs(source, receiver), deep_stream=deep.stream_id
        ),
        0,
        str(receiver.session_id),
        DEMO_CLOCK,
        _fixture_config(source)
        + (("engine_history", "deep-v2"), ("initial_levels_per_side", "5000")),
        source.provenance
        + " engine_history=deep-v2: buffered Binance bridge changes both touch"
        " quantities to bid 4.000 and ask 5.00 before subsequent depth mutations.",
    )


def workload(name: str) -> Workload:
    """Build one bounded history; steady and burst have identical evidence bytes."""
    if name == "startup":
        return _startup()
    if name in ("steady", "burst", "sustained"):
        return _stable(sustained=name == "sustained", burst=name == "burst")
    if name == "forced":
        return _forced()
    if name == "deep":
        return _deep()
    raise ValueError(f"unknown engine workload: {name!r}")
