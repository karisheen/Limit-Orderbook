#!/usr/bin/env python3
"""TEST ONLY: deterministic invented wire events, recorded by native contracts.

No network, backend changes, renderer data, or personal recordings. Requires an
explicit private output directory outside the checkout; refuses replacement.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.workstation import wire
from src.workstation.demo import demo_source, source_tree_revision
from src.workstation.events import (
    Control,
    EventEnvelope,
    Gap,
    RawFrame,
    SegmentId,
    SessionId,
    StreamId,
    Trade,
    local_control_ref,
)
from src.workstation.projection import RecordingProjection
from src.workstation.recording import Recorder

REPOSITORY = Path(__file__).resolve().parents[1]
SESSION = "pr3-native-population-v1"
CLOCK = "pr3-native-population-clock-v1"
WALL_NS = 1_793_545_279_085_000_000
MONO_NS = 1_000_000_000
STEP_NS = 5_000_000_000
LAST_TICK = 288
DEPTH = 12
COINBASE = "coinbase:advanced-trade:spot:BTC-USD"
HYPERLIQUID = "hyperliquid:info:perpetual:BTC"
WAVE = (0, 3, 7, 10, 6, 2, -4, -8, -5, -1, 4, 1)


def timestamp(ns: int) -> str:
    seconds, nanos = divmod(ns, 1_000_000_000)
    return (
        datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        + f".{nanos:09d}Z"
    )


def mid(tick: int) -> int:
    return 60000 + (tick // 12 % 8 - 4) * 11 + WAVE[tick % 12] * 2


def levels(tick: int) -> dict[tuple[str, str], str]:
    return {
        (
            side,
            f"{mid(tick) + sign * (2 + level * 2)}.00",
        ): f"{Decimal(100 + (tick * 7 + level * 11) % 80) / 1000:.3f}"
        for side, sign in (("bid", -1), ("ask", 1))
        for level in range(DEPTH)
    }


@dataclass(frozen=True)
class PopulationProfile:
    """Authored source controls; defaults retain the canonical PR3 economics."""

    session: str = SESSION
    clock: str = CLOCK
    stream_prefix: str = "pr3"
    gap_ticks: tuple[int, int] = (96, 144)
    mid_price: Callable[[int], int] = mid
    book_levels: Callable[[int, str], dict[tuple[str, str], str]] | None = None
    trade_at_touch: bool = False
    author_path: Path | None = None
    print_receipt: bool = True
    # Optional (price, base quantity, taker side); native schemas encode the side.
    trade_values: Callable[[int, str, int], tuple[str, str, str]] | None = None


_COINBASE_TRADE_SIDES = {"buy": "SELL", "sell": "BUY", "unknown": "UNKNOWN"}
_HYPERLIQUID_TRADE_SIDES = {"buy": "B", "sell": "A", "unknown": "UNKNOWN"}


CANONICAL_PROFILE = PopulationProfile()


def message(
    spec,
    tick,
    sequence,
    exchange_ns,
    previous,
    snapshot,
    *,
    profile: PopulationProfile = CANONICAL_PROFILE,
):
    """Construct source-schema bytes only; native adapters interpret every value."""
    instrument, channel = spec.instrument, spec.key.channel
    current = (
        (
            profile.book_levels(tick, instrument.venue)
            if profile.book_levels
            else levels(tick)
        )
        if channel == "book"
        else {}
    )
    center = profile.mid_price(tick)
    trades = []
    if channel == "trades":
        for index in range(3):
            price, quantity, side = (
                profile.trade_values(tick, instrument.venue, index)
                if profile.trade_values
                else (
                    f"{center + ((1, -1, 0)[index] if profile.trade_at_touch else index - 1)}.00",
                    f"{Decimal(1 + (tick + index * 2) % 9) / 1000:.3f}",
                    ("buy", "sell", "unknown")[index],
                )
            )
            trades.append(
                {
                    "id": str(9007199254741000 + tick * 3 + index),
                    "price": price,
                    "quantity": quantity,
                    "time": exchange_ns + index * 1_000_000,
                    "side": side,
                }
            )
    if instrument.venue == "coinbase":
        if channel == "book":
            updates = []
            if not snapshot:
                updates.extend(
                    {
                        "side": "offer" if side == "ask" else side,
                        "price_level": price,
                        "new_quantity": "0.000",
                    }
                    for side, price in previous
                    if (side, price) not in current
                )
            updates.extend(
                {
                    "side": "offer" if side == "ask" else side,
                    "price_level": price,
                    "new_quantity": quantity,
                    "event_time": timestamp(exchange_ns),
                }
                for (side, price), quantity in current.items()
            )
            event = {
                "type": "snapshot" if snapshot else "update",
                "product_id": instrument.native_symbol,
                "updates": updates,
            }
            source_channel = "l2_data"
        else:
            event = {
                "type": "update",
                "trades": [
                    {
                        "product_id": instrument.native_symbol,
                        "trade_id": trade["id"],
                        "price": trade["price"],
                        "size": trade["quantity"],
                        "time": timestamp(trade["time"]),
                        # Coinbase reports maker side: SELL becomes taker buy.
                        "side": _COINBASE_TRADE_SIDES[trade["side"]],
                    }
                    for trade in trades
                ],
            }
            source_channel = "market_trades"
        payload = {
            "channel": source_channel,
            "timestamp": timestamp(exchange_ns),
            "sequence_num": sequence,
            "events": [event],
        }
    elif channel == "book":
        payload = {
            "channel": "l2Book",
            "data": {
                "coin": instrument.native_symbol,
                "time": exchange_ns // 1_000_000,
                "levels": [
                    [
                        {"px": price, "sz": quantity, "n": 1 + tick % 4}
                        for (side, price), quantity in current.items()
                        if side == wanted
                    ]
                    for wanted in ("bid", "ask")
                ],
            },
        }
    elif channel == "trades":
        payload = {
            "channel": "trades",
            "data": [
                {
                    "coin": instrument.native_symbol,
                    "tid": int(trade["id"]),
                    "px": trade["price"],
                    "sz": trade["quantity"],
                    "time": trade["time"] // 1_000_000,
                    "side": _HYPERLIQUID_TRADE_SIDES[trade["side"]],
                }
                for trade in trades
            ],
        }
    elif channel == "reference":
        payload = {
            "channel": "allMids",
            "data": {"mids": {instrument.native_symbol: f"{center}.00"}},
        }
    else:
        payload = {
            "channel": "activeAssetCtx",
            "data": {
                "coin": instrument.native_symbol,
                "ctx": {
                    "markPx": f"{center}.00",
                    "oraclePx": f"{center - 2}.00",
                    "funding": str(Decimal(tick // 12 % 7 - 3) / 100000),
                    "openInterest": str(1000 + 5 * abs(tick % 96 - 48)),
                },
            },
        }
    return json.dumps(
        payload, separators=(",", ":"), ensure_ascii=True
    ).encode(), current


async def generate(
    root: Path, *, profile: PopulationProfile = CANONICAL_PROFILE
) -> None:
    root = root.expanduser().absolute()
    if root.is_symlink() or root.parent.is_symlink():
        raise ValueError("private population directories must not be symlinks")
    if root.resolve().is_relative_to(REPOSITORY):
        raise ValueError("population output must be private and outside the checkout")
    source = demo_source()  # Metadata only; no demo event population is reused.
    streams = tuple(
        replace(
            spec, stream_id=StreamId(f"{profile.stream_prefix}-{venue}-btc-{channel}")
        )
        for instrument_id, venue, channels in (
            (COINBASE, "coinbase", ("book", "trades")),
            (HYPERLIQUID, "hyperliquid", ("book", "trades", "reference", "context")),
        )
        for channel in channels
        for spec in source.streams
        if spec.instrument.instrument_id == instrument_id
        and spec.key.channel == channel
    )
    if len(streams) != 6:
        raise ValueError("native metadata no longer supplies the declared six streams")
    if (root / profile.session).exists() or (root / "population.json").exists():
        raise FileExistsError(
            "population already exists; no capture or receipt is replaced"
        )
    generator_digest = sha256(Path(__file__).read_bytes())
    if profile.author_path is not None:
        generator_digest.update(profile.author_path.read_bytes())
    generator_hash = generator_digest.hexdigest()
    revision = source_tree_revision()
    recorder = Recorder(
        root,
        session_id=profile.session,
        clock_id=profile.clock,
        streams=streams,
        config=(
            ("fixture_version", "3"),
            ("fixture_sha256", source.fixture_hash),
            ("fixture_use", "metadata_only"),
            ("population", profile.session),
            ("generator_sha256", generator_hash),
            ("cadence_ns", str(STEP_NS)),
            ("last_tick", str(LAST_TICK)),
        ),
        code_revision=revision,
        provenance=(
            "TEST ONLY: invented deterministic source-schema events, not market history. "
            "Native demo-v3 metadata only; gaps are explicit synthetic supervisor "
            "continuity losses, not missing captured bytes. No external connections."
        ),
        license="CC0-1.0",
    )
    projection = RecordingProjection(streams)
    counts = Counter()
    side_counts = Counter()
    cuts = {}
    boundaries = []
    digest = sha256()
    ordinal = delivery = 0

    async def emit(spec, tick, offset, epoch, payload, label=None):
        nonlocal ordinal, delivery
        async with asyncio.timeout(30):
            while recorder.health.queue_count >= 128:
                if recorder.health.incomplete_reasons:
                    raise RuntimeError(
                        "native recorder failed: "
                        + ",".join(recorder.health.incomplete_reasons)
                    )
                await asyncio.sleep(0.001)
        ordinal += 1
        received = tick * STEP_NS + offset
        segment = SegmentId(f"{spec.stream_id}-ws-{epoch}")
        mode = (
            "ws_delta"
            if spec.instrument.venue == "coinbase" and spec.key.channel == "book"
            else "ws_snapshot"
        )
        common = dict(
            session_id=SessionId(profile.session),
            stream_id=spec.stream_id,
            connection_id=f"{spec.stream_id}-connection-{epoch}",
            connection_epoch=epoch,
            clock_id=profile.clock,
            ingest_ordinal=ordinal,
            receive_wall_ns=WALL_NS + received,
            receive_mono_ns=MONO_NS + received,
        )
        if isinstance(payload, bytes):
            frame = RawFrame(
                **common,
                transport="ws",
                endpoint_id=projection.adapters[spec.stream_id].ws_endpoint(
                    spec.instrument, spec.key
                ),
                payload=payload,
            )
            recorder.append_raw(frame)
            events = projection.process_raw(frame, segment_id=segment, source_mode=mode)
            counts["raw"] += 1
            evidence = frame
        else:
            event = EventEnvelope(
                **common,
                segment_id=segment,
                key=spec.key,
                instrument_metadata_version=spec.instrument.metadata_version,
                payload=payload,
                source_mode=mode,
                raw_ref=local_control_ref(spec.stream_id, ordinal),
            )
            events = projection.apply_events((event,))
            evidence = event
        encoded = wire.dumps(evidence)
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
        if not events:
            raise RuntimeError("population input emitted no native events")
        delivery += 1
        recorder.append_events(events)
        for event in events:
            counts[type(event.payload).__name__] += 1
            if isinstance(event.payload, Trade):
                side_counts[
                    f"{spec.instrument.instrument_id}:{event.payload.taker_side}"
                ] += 1
        receipt = {
            "delivery": str(delivery),
            "ingest_ordinal": str(ordinal),
            "last_event_index": str(events[-1].event_index),
            "stream_id": str(spec.stream_id),
            "tick": str(tick),
            "receive_wall_ns": str(events[-1].receive_wall_ns),
            "receive_mono_ns": str(events[-1].receive_mono_ns),
            "exchange_event_wall_ns": None
            if events[-1].exchange_event_wall_ns is None
            else str(events[-1].exchange_event_wall_ns),
            "segment_id": str(segment),
            "payloads": [type(event.payload).__name__ for event in events],
        }
        if label:
            cuts[label] = receipt
        if not isinstance(payload, bytes):
            boundaries.append({**receipt, "reason": payload.reason_code})
        return receipt

    sequences = Counter()
    previous = {}
    last = None
    try:
        for tick in range(LAST_TICK + 1):
            for index, spec in enumerate(streams):
                gap_tick = profile.gap_ticks[
                    0 if spec.instrument.venue == "coinbase" else 1
                ]
                affected = spec.key.channel in ("book", "trades")
                epoch = 2 if affected and tick > gap_tick else 1
                offset = index * 1_000_000
                if affected and tick == gap_tick:
                    last = await emit(
                        spec,
                        tick,
                        offset + 1000,
                        epoch,
                        Gap(
                            f"{profile.stream_prefix}_synthetic_network_gap",
                            affected_streams=(spec.stream_id,),
                        ),
                        f"gap-{spec.stream_id}",
                    )
                    continue
                reconnect = affected and tick == gap_tick + 1
                if tick == 0 or reconnect:
                    sequences[spec.stream_id] = 0
                    await emit(
                        spec,
                        tick,
                        offset,
                        epoch,
                        Control(
                            "source_change",
                            "ws_connect",
                            "TEST ONLY synthetic source boundary",
                        ),
                        f"start-{spec.stream_id}-epoch-{epoch}",
                    )
                exchange_ns = WALL_NS + tick * STEP_NS + offset + 1000 - 250_000_000
                raw, current = message(
                    spec,
                    tick,
                    sequences[spec.stream_id],
                    exchange_ns,
                    previous.get(spec.stream_id, {}),
                    tick == 0 or reconnect,
                    profile=profile,
                )
                last = await emit(
                    spec,
                    tick,
                    offset + 1000,
                    epoch,
                    raw,
                    f"recovered-{spec.stream_id}" if reconnect else None,
                )
                sequences[spec.stream_id] += 1
                previous[spec.stream_id] = current
            if tick in (
                0,
                90,
                95,
                96,
                97,
                143,
                144,
                145,
                276,
                LAST_TICK,
                *(value + delta for value in profile.gap_ticks for delta in (-1, 0, 1)),
            ):
                cuts[f"end-tick-{tick}"] = last
    except BaseException:
        recorder.mark_incomplete(
            f"{profile.stream_prefix}_population_generation_failed"
        )
        raise
    finally:
        manifest = await recorder.finalize()
    if not manifest.complete:
        raise RuntimeError(
            "native capture incomplete: " + ",".join(manifest.incomplete_reasons)
        )
    manifest_hash = sha256((recorder.path / "manifest.json").read_bytes()).hexdigest()
    report = {
        "scope": "TEST ONLY generation receipt; not independent verification or renderer DTOs",
        "session_id": profile.session,
        "source_identity": f"recording:{profile.session}:{manifest_hash}",
        "clock_id": profile.clock,
        "wall_origin_ns": str(WALL_NS),
        "mono_origin_ns": str(MONO_NS),
        "step_ns": str(STEP_NS),
        "last_tick": str(LAST_TICK),
        "metadata_fixture_sha256": source.fixture_hash,
        "generator_sha256": generator_hash,
        "code_revision": revision,
        "ordered_input_sha256": digest.hexdigest(),
        "manifest_sha256": manifest_hash,
        "capture": profile.session,
        "streams": [
            {
                "stream_id": str(spec.stream_id),
                "instrument_id": str(spec.instrument.instrument_id),
                "channel": spec.key.channel,
                "price_quote": spec.instrument.quote.ticker,
                "quantity_base": spec.instrument.base.ticker,
                "settlement": None
                if spec.instrument.settlement is None
                else spec.instrument.settlement.ticker,
            }
            for spec in streams
        ],
        "emitted_counts": dict(counts),
        "trade_side_counts": dict(side_counts),
        "manifest_counts": {
            "raw": str(manifest.raw_count),
            "batches": str(manifest.batch_count),
            "events": str(manifest.event_count),
            "checkpoints": str(manifest.checkpoint_count),
        },
        "manifest_complete": manifest.complete,
        "cuts": cuts,
        "boundaries": boundaries,
        "checks_not_run": [
            "RecordingReader verification",
            "raw/normalized replay parity",
            "native UI/financial checks",
            "tests/build/lint/gates",
        ],
    }
    payload = json.dumps(report, indent=2, sort_keys=True) + "\n"
    with (root / "population.json").open("x", encoding="utf-8") as output:
        output.write(payload)
    if profile.print_receipt:
        print(payload, end="")
    else:
        print(
            "Created TEST ONLY native depth recording; private receipt: population.json"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory",
        type=Path,
        metavar="DIRECTORY",
        help="required private output directory outside this checkout",
    )
    asyncio.run(generate(parser.parse_args().directory))
