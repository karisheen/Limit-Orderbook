"""Bounded live market-cursor benchmark over production retained history.

Only the retained suffix a live owner would hold is built: one native trade
batch per delivery, alternating two venues' streams. Times are uninstrumented
wall medians per call; checks and hashes run untimed.
"""

import argparse
import hashlib
import json
import platform
import statistics
import time
from collections import deque
from dataclasses import replace
from decimal import Decimal

from src.workstation import market_presentation as presentation
from src.workstation.analytics import AnalyticsEngine
from src.workstation.api import MarketDataRequest
from src.workstation.events import SubscriptionKey, Trade, synthetic_envelope
from src.workstation.instruments import AssetIdentity, Instrument
from src.workstation.recording import RecordedBatch, StreamSpec
from src.workstation.replay import ReplayClock

RAW_ROWS, RAW_BYTES = 4096, 8 * 1024 * 1024  # ClientSession._apply_live bounds
LIMIT = 100
SESSION_ID = "0123abcd"


def build(deliveries):
    primary = Instrument(
        "bench:BTCUSD",
        "1",
        "bench",
        "public",
        "BTCUSD",
        AssetIdentity("BTC", "BTC"),
        AssetIdentity("USD", "USD"),
        Decimal("0.01"),
        Decimal("0.001"),
    )
    products = (primary, replace(primary, instrument_id="peer:BTCUSD", venue="peer"))
    streams = tuple(
        StreamSpec(
            f"{i}-{channel}",
            product,
            SubscriptionKey.for_instrument(product, channel=channel),
            "bench",
            "bench",
        )
        for i, product in enumerate(products)
        for channel in ("book", "trades")
    )
    engine = AnalyticsEngine(streams)
    trades = presentation.AdmittedTradeHistory(streams, engine)
    clock, history, digest, raw_bytes = ReplayClock(), deque(), hashlib.sha256(), 0
    floor = max(1, deliveries - RAW_ROWS + 1)
    for delivery in range(floor, deliveries + 1):
        spec = streams[1 + 2 * (delivery % 2)]
        key = f"{spec.stream_id}-{delivery}"
        trade = Trade(
            key,
            key,
            Decimal(f"{100 + delivery % 50}.25"),
            Decimal("0.125"),
            "base",
            ("buy", "sell")[delivery % 2],
        )
        events = (
            synthetic_envelope(
                spec.instrument,
                trade,
                key=spec.key,
                stream_id=spec.stream_id,
                ordinal=delivery,
                mono_ns=delivery,
                receive_wall_ns=1_700_000_000_000_000_000 + delivery,
            ),
        )
        text = repr(events)
        raw_bytes += len(text)
        digest.update(text.encode() + b"\n")
        batch = RecordedBatch(delivery, events)
        clock.advance(events[0])
        engine.on_batch(batch, (), clock)
        trades.on_batch(batch, (), clock)
        history.append(batch)
    # Every evicted delivery held exactly one event, so its last index is 0.
    floor_event = 0 if floor > 1 else -1
    trades.prune_through(floor - 1, floor_event)
    assert len(history) <= RAW_ROWS and raw_bytes <= RAW_BYTES
    assert len(trades.admitted) == len(trades.trades) == len(history)
    assert trades.bytes <= presentation.MAX_TRADE_BYTES

    def freeze():
        return presentation.LiveMarketView(
            SESSION_ID,
            1,
            "benchmark-source",
            streams,
            streams[0].key,
            (),
            clock.reading,
            deliveries,
            floor,
            floor_event,
            tuple(history),
            trades.query_snapshot(),
        )

    workload = {
        "deliveries": deliveries,
        "retained_batches": len(history),
        "raw_bytes": raw_bytes,
        "trade_bytes": trades.bytes,
        "floor": [floor - 1, floor_event],
        "retained_sha256": digest.hexdigest(),
    }
    return history, trades, freeze, workload


def median_ms(fn, repeat):
    samples, result = [], None
    for _ in range(repeat):
        start = time.perf_counter_ns()
        result = fn()
        samples.append(time.perf_counter_ns() - start)
    return statistics.median(samples) / 1e6, result


def encoded(response):
    return json.dumps(response, sort_keys=True, separators=(",", ":")).encode()


def measure(view, freeze, after, expected, has_more, repeat):
    request = MarketDataRequest(
        session_id=SESSION_ID,
        generation="1",
        after_delivery=str(after[0]),
        after_event=after[1],
        limit=LIMIT,
    )
    response = view.query(request)
    body = encoded(response)
    rows = response["trades"]
    cursors = [(int(t["cursor"]["delivery"]), t["cursor"]["event"]) for t in rows]
    assert len(cursors) == expected and cursors == sorted(cursors)
    assert all(cursor > after for cursor in cursors)
    peers = {"0-trades", "1-trades"} if rows else set()
    assert {t["stream_id"] for t in rows} == peers
    assert not response["gap"] and response["has_more"] == has_more
    last = (int(response["cursor"]["delivery"]), response["cursor"]["event"])
    assert last == (cursors or [after])[-1]
    start = max(view.floor, after[0])

    def consumed():
        batches = presentation._retained_batches(
            view.batches, start_delivery=start, stop_delivery=view.highwater
        )
        return sum(len(batch.events) for batch in batches)

    range_ms, events = median_ms(consumed, repeat)
    query_ms, timed = median_ms(lambda: view.query(request), repeat)
    combined_ms, fresh = median_ms(lambda: freeze().query(request), repeat)
    assert events == view.highwater - start + 1
    assert encoded(timed) == body == encoded(fresh)
    return {
        "after": list(after),
        "consumed_range": {"median_ms": range_ms, "events_yielded": events},
        "query_ms": query_ms,
        "snapshot_query_ms": combined_ms,
        "trades": len(cursors),
        "has_more": has_more,
        "cursor": response["cursor"],
        "response_bytes": len(body),
        "response_sha256": hashlib.sha256(body).hexdigest(),
    }


def case(deliveries, repeat):
    history, trades, freeze, workload = build(deliveries)
    tuple_ms, _ = median_ms(lambda: tuple(history), repeat)
    map_ms, _ = median_ms(trades.query_snapshot, repeat)
    snapshot_ms, view = median_ms(freeze, repeat)
    high, floor = view.highwater, tuple(workload["floor"])
    pages = {
        "caught_up_tail": ((high, 0), 0, False),
        "near_tail": ((high - 16, 0), 16, False),
        "early_full_page": (floor, LIMIT, True),
    }
    return {
        "workload": workload,
        "snapshot": {
            "history_tuple_ms": tuple_ms,
            "trade_map_ms": map_ms,
            "combined_ms": snapshot_ms,
        },
        "cursors": {
            name: measure(view, freeze, *page, repeat) for name, page in pages.items()
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=31)
    args = parser.parse_args()
    if not 1 <= args.repeat <= 101:
        parser.error("--repeat must be within 1..101")
    result = {
        "benchmark": "market_cursor",
        "python": platform.python_version(),
        "timing": "uninstrumented perf_counter_ns wall median per call; gc enabled",
        "repeat": args.repeat,
        "cases": {
            "small": case(128, args.repeat),
            "retained": case(RAW_ROWS + 512, args.repeat),
        },
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
