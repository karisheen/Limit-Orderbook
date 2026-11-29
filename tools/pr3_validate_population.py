#!/usr/bin/env python3
"""Offline PR3 oracle over verified stored inputs and ordinary native HTTP DTOs.

Run only against an explicitly disposable, offline loopback server serving
--capture. No producer arithmetic, native aggregation engine, adapter replay,
financial mutation, browser store, or mocked API is used as an expected value.
RecordingReader is used only for authenticated storage decoding/verification.
The optional JSON report is private evidence, not a public artifact.
This is test-only evidence for the pinned PR3 population, not a deployment
validator or a general-purpose exchange economics oracle.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import (
    Decimal,
    ROUND_CEILING,
    ROUND_FLOOR,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    localcontext,
)
from hashlib import sha256
import ipaddress
import json
from pathlib import Path
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.workstation.events import (
    AssetContext,
    BookUpdate,
    Control,
    Gap,
    ReferencePrice,
    Trade,
)
from src.workstation.recording import RecordingReader

REPOSITORY = Path(__file__).resolve().parents[1]

SECOND = 1_000_000_000
MINUTE = 60 * SECOND
MAX_AGE = 5 * SECOND
ZERO = Decimal(0)
SIDES = ("buy", "sell", "unknown")
COINBASE = "coinbase:advanced-trade:spot:BTC-USD"
HYPERLIQUID = "hyperliquid:info:perpetual:BTC"
# demo-v3.json: hyperliquid_meta.collateralToken=0 selects spot token index 0.
# adapters/hyperliquid.py:224-241 keeps token identity distinct from its ticker.
HYPERLIQUID_COLLATERAL = (
    "hyperliquid:hypercore:token:0x6d1e7cde53ba9467b783cb7c530ce054"
)
BOUNDARIES = {"reset", "disconnect", "source_change", "rejection"}


def text(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    raise TypeError(type(value).__name__)


class Checks:
    def __init__(self):
        self.count = 0
        self.failures = []
        self.cases = []

    def equal(self, label, actual, expected):
        self.count += 1
        if actual != expected:
            self.failures.append(
                {"check": label, "actual": actual, "expected": expected}
            )

    def true(self, label, condition):
        self.equal(label, bool(condition), True)

    def number(self, label, actual, expected):
        self.count += 1
        valid = (
            actual is None
            if expected is None
            else (isinstance(actual, str) and Decimal(actual) == expected)
        )
        if not valid:
            self.failures.append(
                {"check": label, "actual": actual, "expected": expected}
            )


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError(
            "redirect refused; oracle may contact only its explicit loopback origin"
        )


class Client:
    def __init__(self, base):
        url = urlsplit(base)
        if (
            url.scheme != "http"
            or url.username
            or url.password
            or url.query
            or url.fragment
            or url.path not in ("", "/")
            or url.port is None
        ):
            raise ValueError(
                "--base-url must be an explicit http://numeric-loopback:port origin"
            )
        if not ipaddress.ip_address(url.hostname or "").is_loopback:
            raise ValueError("non-loopback HTTP is forbidden")
        self.base = base.rstrip("/")
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.session = None
        self.frame = None
        self.requests = []

    def request(self, method, endpoint, payload=None):
        if not endpoint.startswith("/api/v1/"):
            raise ValueError("unexpected endpoint")
        data = None if payload is None else json.dumps(payload).encode()
        request = Request(
            self.base + endpoint,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        started = time.monotonic()
        try:
            with self.opener.open(request, timeout=60) as response:
                body = response.read(16 * 1024 * 1024 + 1)
                if len(body) > 16 * 1024 * 1024:
                    raise ValueError("bounded DTO response exceeded 16 MiB")
                result = json.loads(body)
                self.requests.append(
                    {
                        "method": method,
                        "endpoint": endpoint,
                        "status": response.status,
                        "elapsed_seconds": round(time.monotonic() - started, 3),
                    }
                )
                return result
        except HTTPError as error:
            self.requests.append(
                {"method": method, "endpoint": endpoint, "status": error.code}
            )
            raise RuntimeError(
                f"{method} {endpoint}: HTTP {error.code}: {error.read(4096)!r}"
            ) from error

    def owned(self, endpoint, **values):
        if not self.session or not self.frame:
            raise RuntimeError("no owned disposable session")
        return self.request(
            "POST",
            endpoint,
            {
                "session_id": self.session,
                "generation": self.frame["generation"],
                **values,
            },
        )

    def settled(self, frame):
        deadline = time.monotonic() + 60
        while frame["status"] in ("loading", "seeking"):
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    "owned session did not settle; no mutation is retried"
                )
            time.sleep(0.05)
            frame = self.request("GET", f"/api/v1/sessions/{self.session}")
        if frame["status"] in ("unavailable", "error"):
            raise RuntimeError(f"owned session failed: {frame['status']}")
        self.frame = frame
        return frame

    def seek(self, delivery):
        return self.settled(
            self.owned("/api/v1/replay", action="seek", delivery_index=str(delivery))
        )

    def close(self):
        if self.session is not None:
            identifier, self.session = self.session, None
            return self.request("DELETE", f"/api/v1/sessions/{identifier}")
        return None


def iso_ns(value):
    head, _, tail = value.rstrip("Z").partition(".")
    stamp = datetime.strptime(head, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    seconds = (stamp - datetime(1970, 1, 1, tzinfo=timezone.utc)).days * 86400
    seconds += stamp.hour * 3600 + stamp.minute * 60 + stamp.second
    return seconds * SECOND + int((tail + "000000000")[:9])


def reference_key(reference):
    return int(reference["ingest_ordinal"]), int(reference["event_index"])


def event_key(event):
    return int(event.ingest_ordinal), int(event.event_index)


def verify_raw(reader, batches, checks):
    """Compare lexical source fields to stored normalized events, not generator recipes."""
    checked = Counter()
    for batch in batches:
        first = batch.events[0]
        frame = reader.raw_frame(str(first.stream_id), first.ingest_ordinal)
        if frame is None:
            checks.true(
                "local boundary has no invented raw frame",
                all(
                    isinstance(event.payload, (Control, Gap)) for event in batch.events
                ),
            )
            checked["local_control_deliveries"] += 1
            continue
        raw = json.loads(frame.payload, parse_float=Decimal)
        expected_trades, expected_updates, expected_context = [], [], None
        expected_update_kinds = []
        if raw.get("channel") == "market_trades":
            for source_event in raw["events"]:
                for trade in source_event["trades"]:
                    expected_trades.append(
                        (
                            str(trade["trade_id"]),
                            Decimal(trade["price"]),
                            Decimal(trade["size"]),
                            {"SELL": "buy", "BUY": "sell"}.get(
                                trade["side"], "unknown"
                            ),
                            iso_ns(trade["time"]),
                        )
                    )
        elif raw.get("channel") == "trades":
            for trade in raw["data"]:
                expected_trades.append(
                    (
                        str(trade["tid"]),
                        Decimal(trade["px"]),
                        Decimal(trade["sz"]),
                        {"B": "buy", "A": "sell"}.get(trade["side"], "unknown"),
                        int(trade["time"]) * 1_000_000,
                    )
                )
        elif raw.get("channel") == "l2_data":
            for source_event in raw["events"]:
                expected_update_kinds.append(
                    {"snapshot": "snapshot", "update": "delta"}[source_event["type"]]
                )
                expected_updates.extend(
                    (
                        "ask" if row["side"] == "offer" else "bid",
                        Decimal(row["price_level"]),
                        Decimal(row["new_quantity"]),
                    )
                    for row in source_event["updates"]
                )
        elif raw.get("channel") == "l2Book":
            expected_update_kinds.append("snapshot")
            for side, rows in zip(("bid", "ask"), raw["data"]["levels"]):
                expected_updates.extend(
                    (side, Decimal(row["px"]), Decimal(row["sz"])) for row in rows
                )
        elif raw.get("channel") == "activeAssetCtx":
            source_context = raw["data"]["ctx"]
            expected_context = tuple(
                Decimal(source_context[key])
                for key in ("markPx", "oraclePx", "funding", "openInterest")
            )
        elif raw.get("channel") == "allMids":
            values = raw["data"]["mids"]
            references = [
                event.payload
                for event in batch.events
                if isinstance(event.payload, ReferencePrice)
            ]
            checks.equal(
                f"raw reference D{batch.delivery_index}",
                [item.price for item in references],
                [Decimal(value) for value in values.values()],
            )
        else:
            raise ValueError(
                f"unsupported raw channel {raw.get('channel')!r}; no silent oracle fallback"
            )
        actual_trades = [
            (
                event.payload.trade_id,
                event.payload.price,
                event.payload.quantity,
                event.payload.taker_side,
                event.exchange_event_wall_ns,
            )
            for event in batch.events
            if isinstance(event.payload, Trade)
        ]
        actual_updates = [
            (row.side, row.price, row.quantity)
            for event in batch.events
            if isinstance(event.payload, BookUpdate)
            for row in event.payload.changes
        ]
        checks.equal(
            f"raw trades D{batch.delivery_index}", actual_trades, expected_trades
        )
        checks.equal(
            f"raw depth D{batch.delivery_index}", actual_updates, expected_updates
        )
        checks.equal(
            f"raw depth update kinds D{batch.delivery_index}",
            [
                event.payload.kind
                for event in batch.events
                if isinstance(event.payload, BookUpdate)
            ],
            expected_update_kinds,
        )
        contexts = [
            event.payload
            for event in batch.events
            if isinstance(event.payload, AssetContext)
        ]
        checks.equal(
            f"raw context D{batch.delivery_index}",
            [
                (item.mark, item.oracle, item.funding_rate, item.open_interest)
                for item in contexts
            ],
            [] if expected_context is None else [expected_context],
        )
        for event in batch.events:
            checks.equal(
                "raw receive pair",
                (event.receive_wall_ns, event.receive_mono_ns),
                (frame.receive_wall_ns, frame.receive_mono_ns),
            )
        checked[raw["channel"]] += 1
    return dict(checked)


@dataclass
class BookState:
    levels: dict = field(default_factory=dict)
    event: object = None
    healthy: bool = False
    anchor: int | None = None
    transitions: list = field(default_factory=list)
    full_depth: bool = False

    def sides(self):
        return tuple(
            sorted(
                (
                    (price, size)
                    for (which, price), size in self.levels.items()
                    if which == side
                ),
                reverse=side == "bid",
            )
            for side in ("bid", "ask")
        )


class Oracle:
    def __init__(self, batches, streams, prefix):
        self.specs = {str(spec.stream_id): spec for spec in streams}
        self.books = {
            str(spec.instrument.instrument_id): BookState()
            for spec in streams
            if spec.key.channel == "book"
        }
        self.retained = defaultdict(list)
        self.all_trades = defaultdict(list)
        self.contexts = defaultdict(list)
        self.trade_anchor = {}
        self.trade_last = {}
        self.trade_healthy = {}
        self.seen = defaultdict(set)
        self.identities = {}
        self.discontinuities = defaultdict(set)
        self.events = {}
        self.book_observations = defaultdict(list)
        self.prefix = prefix
        self.frontier = None
        self.origin = None
        self.now = 0
        self.clock = None
        for batch in batches[:prefix]:
            for index, event in enumerate(batch.events):
                self.events[event_key(event)] = event
                if self.origin is None:
                    self.origin = (event.receive_mono_ns, event.receive_wall_ns)
                    self.clock = event.clock_id
                if event.clock_id != self.clock:
                    raise ValueError(
                        "population clock switch outside this oracle's declared single-clock scope"
                    )
                self.now = max(self.now, event.receive_mono_ns)
                self.frontier = self.origin[1] + self.now - self.origin[0]
                spec = self.specs[str(event.stream_id)]
                instrument = str(spec.instrument.instrument_id)
                payload = event.payload
                identity = (
                    event.session_id,
                    event.clock_id,
                    event.segment_id,
                    event.connection_epoch,
                )
                stream = str(event.stream_id)
                if stream in self.identities and self.identities[stream] != identity:
                    self.clear_trade(stream)
                self.identities[stream] = identity
                if (
                    isinstance(payload, Gap)
                    or isinstance(payload, Control)
                    and payload.kind in BOUNDARIES
                ):
                    targets = (
                        {stream, *(str(target) for target in payload.affected_streams)}
                        if isinstance(payload, Gap)
                        else {stream}
                    )
                    for target in targets:
                        target_spec = self.specs[target]
                        target_instrument = str(target_spec.instrument.instrument_id)
                        if target_spec.key.channel in ("book", "trade", "trades"):
                            self.discontinuities[target_instrument].add(
                                event.receive_mono_ns
                            )
                        if target_spec.key.channel in ("trade", "trades"):
                            self.clear_trade(target)
                        if target_spec.key.channel == "book":
                            book = self.books[target_instrument]
                            book.healthy, book.anchor = False, None
                            book.transitions.clear()
                            self.book_observations[target_instrument].append(
                                (event.receive_mono_ns, None)
                            )
                if isinstance(payload, BookUpdate):
                    book = self.books[instrument]
                    old_sides = book.sides()
                    old = book.event
                    # book.py:822-828 renews continuity on every snapshot;
                    # analytics.py:780-805 then clears samples and reanchors.
                    # update.kind is independently checked against raw frames.
                    reset = (
                        not book.healthy
                        or old is None
                        or payload.kind == "snapshot"
                        or old.segment_id != event.segment_id
                        or old.connection_epoch != event.connection_epoch
                    )
                    if payload.kind == "snapshot":
                        book.levels.clear()
                    for change in payload.changes:
                        key = (change.side, change.price)
                        quantity = (
                            change.quantity
                            if change.quantity_semantics == "absolute"
                            else book.levels.get(key, ZERO) + change.quantity
                        )
                        if quantity < 0:
                            raise ValueError(
                                "negative independently reconstructed depth"
                            )
                        if quantity:
                            book.levels[key] = quantity
                        else:
                            book.levels.pop(key, None)
                    new_sides = book.sides()
                    if not all(new_sides):
                        raise ValueError(
                            "population has an unsupported empty book update"
                        )
                    if reset:
                        book.anchor = event.receive_mono_ns
                        book.transitions.clear()
                    else:
                        (p0, q0), (a0, r0) = old_sides[0][0], old_sides[1][0]
                        (p1, q1), (a1, r1) = new_sides[0][0], new_sides[1][0]
                        value = (q1 if p1 >= p0 else ZERO) - (q0 if p1 <= p0 else ZERO)
                        value -= (r1 if a1 <= a0 else ZERO) - (r0 if a1 >= a0 else ZERO)
                        book.transitions.append(
                            (
                                event.receive_mono_ns,
                                value,
                                "event_ofi"
                                if spec.instrument.venue == "coinbase"
                                and payload.kind == "delta"
                                else "snapshot_best_quote_flow",
                            )
                        )
                    book.event, book.healthy = event, True
                    book.full_depth = (
                        spec.instrument.venue == "coinbase"
                        and payload.subscribed_depth is None
                    )
                    self.book_observations[instrument].append(
                        (
                            event.receive_mono_ns,
                            (dict(book.levels), event, book.full_depth),
                        )
                    )
                elif isinstance(payload, Trade):
                    if (
                        payload.quantity_unit != "base"
                        or spec.instrument.quantity_unit != "base"
                        or spec.instrument.inverse
                    ):
                        raise ValueError(
                            "oracle requires this population's explicitly base-valued spot/linear instruments"
                        )
                    if payload.dedup_key in self.seen[stream]:
                        continue
                    self.seen[stream].add(payload.dedup_key)
                    stamp = self.origin[1] + event.receive_mono_ns - self.origin[0]
                    base = payload.quantity * spec.instrument.contract_multiplier
                    item = (batch.delivery_index, index, event, stamp, base)
                    self.retained[stream].append(item)
                    self.all_trades[instrument].append(item)
                    if not payload.is_subscription_history:
                        previous = self.trade_last.get(stream)
                        if (
                            previous is not None
                            and event.receive_mono_ns - previous > MAX_AGE
                        ):
                            self.trade_anchor.pop(stream, None)
                        self.trade_anchor.setdefault(stream, event.receive_mono_ns)
                        self.trade_last[stream] = event.receive_mono_ns
                        self.trade_healthy[stream] = True
                elif isinstance(payload, AssetContext):
                    self.contexts[stream].append(event)

    def clear_trade(self, stream):
        self.retained[stream].clear()
        self.seen[stream].clear()
        self.trade_anchor.pop(stream, None)
        self.trade_healthy[stream] = False

    def trades(self, instrument):
        return sorted(
            (
                item
                for stream, rows in self.retained.items()
                if str(self.specs[stream].instrument.instrument_id) == instrument
                for item in rows
            ),
            key=lambda item: (item[0], item[1]),
        )

    def trade_stream(self, instrument):
        matches = [
            str(spec.stream_id)
            for spec in self.specs.values()
            if str(spec.instrument.instrument_id) == instrument
            and spec.key.channel in ("trade", "trades")
        ]
        if len(matches) != 1:
            raise ValueError(
                "oracle requires exactly one native trade channel per selected market"
            )
        return matches[0]


def side_totals(trades):
    totals = {side: ZERO for side in SIDES}
    for _, _, event, _, base in trades:
        totals[event.payload.taker_side] += base
    return totals


def bars_from_trades(trades):
    bars = {}
    for _, _, event, stamp, base in trades:
        if event.payload.is_subscription_history:
            continue
        start = stamp // MINUTE * MINUTE
        price = event.payload.price
        if start not in bars:
            bars[start] = [price, price, price, price, base]
        else:
            row = bars[start]
            row[1], row[2], row[3], row[4] = (
                max(row[1], price),
                min(row[2], price),
                price,
                row[4] + base,
            )
    return bars


def check_reference(checks, label, reference, event):
    for field_name in ("session_id", "clock_id"):
        checks.equal(
            label + "." + field_name,
            reference[field_name],
            str(getattr(event, field_name)),
        )
    for field_name in (
        "ingest_ordinal",
        "event_index",
        "receive_mono_ns",
        "receive_wall_ns",
        "exchange_event_wall_ns",
    ):
        actual = reference[field_name]
        checks.equal(
            label + "." + field_name,
            None if actual is None else int(actual),
            getattr(event, field_name),
        )


def check_market(client, oracle, instrument, checks):
    cursor = {"delivery": "0", "event": -1}
    actual = []
    pages = []
    for _ in range(20):
        page = client.owned(
            "/api/v1/market-data",
            after_delivery=cursor["delivery"],
            after_event=cursor["event"],
            limit=2000,
        )
        pages.append(page)
        checks.equal("market highwater", int(page["highwater"]), oracle.prefix)
        checks.equal("market clock", page["time_basis"], "receive_utc")
        checks.equal(
            "market frontier",
            None
            if page["display_frontier_ns"] is None
            else int(page["display_frontier_ns"]),
            oracle.frontier,
        )
        for boundary in page["boundaries"]:
            checks.true(
                "boundary admitted prefix",
                int(boundary["cursor"]["delivery"]) <= oracle.prefix,
            )
        actual.extend(page["trades"])
        if not page["has_more"]:
            break
        checks.true("market cursor progresses", page["cursor"] != cursor)
        cursor = page["cursor"]
    else:
        raise RuntimeError("market cursor exceeded bounded page count")
    expected = oracle.trades(instrument)
    checks.equal("eligible retained print count", len(actual), len(expected))
    checks.equal(
        "buy/sell/unknown print counts",
        dict(Counter(row["trade"]["taker_side"] for row in actual)),
        dict(Counter(item[2].payload.taker_side for item in expected)),
    )
    for row, item in zip(actual, expected):
        delivery, index, event, stamp, base = item
        checks.equal(
            "trade cursor",
            (int(row["cursor"]["delivery"]), int(row["cursor"]["event"])),
            (delivery, index),
        )
        checks.equal("trade native instrument", row["instrument_id"], instrument)
        checks.equal("trade side", row["trade"]["taker_side"], event.payload.taker_side)
        checks.equal("trade ID", row["trade"]["trade_id"], event.payload.trade_id)
        checks.equal(
            "trade history flag",
            row["trade"]["is_subscription_history"],
            event.payload.is_subscription_history,
        )
        checks.equal("trade receive projection", int(row["display_time_ns"]), stamp)
        checks.number("trade exact price", row["trade"]["price"], event.payload.price)
        checks.number(
            "trade exact quantity", row["trade"]["quantity"], event.payload.quantity
        )
        checks.number("trade base quantity", row["base_quantity"], base)
        checks.number(
            "trade native quote notional",
            row["quote_notional"],
            base * event.payload.price,
        )
        check_reference(checks, "trade reference", row["asof"], event)
    return pages[-1], expected


def check_candles(client, oracle, instrument, trades, checks):
    response = client.owned(
        "/api/v1/candles",
        interval="1m",
        source="session_trades",
        instrument_ids=[instrument],
        limit=500,
    )
    expected = bars_from_trades(trades)
    checks.equal("candle highwater", int(response["highwater"]), oracle.prefix)
    checks.equal("candle source", response["source"], "session_trades")
    checks.equal("candle clock", response["time_basis"], "receive_utc")
    checks.equal("candle partial is honest", response["partial"], True)
    checks.equal("candle floor rule", response["bucket_alignment"], "utc_epoch_floor")
    checks.equal("candle primary scope", response["instrument_ids"], [instrument])
    checks.equal(
        "candle starts",
        [int(row["start_ns"]) for row in response["candles"]],
        sorted(expected),
    )
    for row in response["candles"]:
        start = int(row["start_ns"])
        checks.equal("candle end", int(row["end_ns"]), start + MINUTE)
        checks.equal(
            "candle closure is source-time only",
            row["closed"],
            start + MINUTE <= (oracle.frontier or 0),
        )
        for name, value in zip(
            ("open", "high", "low", "close", "volume"), expected.get(start, (None,) * 5)
        ):
            checks.number("candle " + name, row[name], value)
    checks.true(
        "candle limits disclosed", "session_history_partial" in response["reasons"]
    )
    checks.equal(
        "candle native retention cap", response["retention"]["max_trades"], 10000
    )
    checks.equal(
        "candle source status",
        response["status"],
        "unavailable" if oracle.frontier is None else "ready" if expected else "empty",
    )
    return response


def check_book(client, oracle, instrument, metadata, page, checks):
    book = oracle.books[instrument]
    usable = bool(
        book.event
        and book.healthy
        and oracle.now - book.event.receive_mono_ns <= MAX_AGE
    )
    native_books = [row for row in page["books"] if row["instrument_id"] == instrument]
    if usable:
        checks.equal("one native book", len(native_books), 1)
        if native_books:
            actual = native_books[0]
            check_reference(checks, "book reference", actual["asof"], book.event)
            for side, levels in zip(("bids", "asks"), book.sides()):
                checks.equal("native retained " + side, len(actual[side]), len(levels))
                checks.equal(
                    "native omitted " + side,
                    int(actual["presentation"][side + "_omitted"]),
                    0,
                )
                for row, (price, quantity) in zip(actual[side], levels):
                    base = quantity * metadata.contract_multiplier
                    checks.number("ungrouped price", row["price"], price)
                    checks.number("ungrouped quantity", row["quantity"], quantity)
                    checks.number("ungrouped base", row["base_quantity"], base)
                    checks.number(
                        "ungrouped quote notional", row["quote_notional"], base * price
                    )
    for quantum in ("1", "10"):
        ladder = client.owned("/api/v1/ladder", price_step=quantum, rows=100)
        checks.equal("ladder native scope", ladder["instrument_id"], instrument)
        checks.equal("ladder base unit", ladder["unit"], str(metadata.base.asset_id))
        checks.equal(
            "ladder quote unit", ladder["quote_unit"], str(metadata.quote.asset_id)
        )
        checks.equal("ladder independent eligibility", ladder["eligible"], usable)
        expected_rows = []
        if usable:
            for side, levels in zip(("bid", "ask"), book.sides()):
                groups = {}
                for price, quantity in levels:
                    grouped = (price / Decimal(quantum)).to_integral_value(
                        rounding=ROUND_FLOOR if side == "bid" else ROUND_CEILING
                    ) * Decimal(quantum)
                    amounts = groups.setdefault(grouped, [ZERO, ZERO])
                    base = quantity * metadata.contract_multiplier
                    amounts[0] += base
                    amounts[1] += base * price
                cumulative = cumulative_quote = ZERO
                for price, (base, quote) in groups.items():
                    cumulative += base
                    cumulative_quote += quote
                    expected_rows.append(
                        (side, price, base, quote, cumulative, cumulative_quote)
                    )
            bids, asks = book.sides()
            bid, ask = bids[0][0], asks[0][0]
            midpoint, spread = (bid + ask) / 2, ask - bid
            for key, value in {
                "best_bid": bid,
                "best_ask": ask,
                "midpoint": midpoint,
                "spread": spread,
                "spread_ticks": None
                if metadata.tick_size is None
                else spread / metadata.tick_size,
                "spread_bps": spread / midpoint * 10000,
            }.items():
                checks.number(
                    "ungrouped summary " + key,
                    (ladder["summary"] or {}).get(key),
                    value,
                )
        else:
            checks.equal("unavailable ladder summary", ladder["summary"], None)
            checks.true("unavailable ladder reasons", bool(ladder["reasons"]))
        checks.equal(
            "grouped ladder row count", len(ladder["rows"]), len(expected_rows)
        )
        for row, expected in zip(ladder["rows"], expected_rows):
            checks.equal("ladder side", row["side"], expected[0])
            for key, value in zip(
                (
                    "price",
                    "base_quantity",
                    "quote_notional",
                    "cumulative_base",
                    "cumulative_quote",
                ),
                expected[1:],
            ):
                checks.number("ladder " + key, row[key], value)
    return usable


def check_analytics(frame, oracle, instrument, metadata, trades, book_usable, checks):
    analytics = frame["analytics"]
    if oracle.prefix == 0:
        checks.equal("D0 analytics unavailable", analytics, None)
        return {}
    metrics = {row["name"]: row for row in analytics["metrics"]}
    book = oracle.books[instrument]
    values = {}
    if book_usable:
        bids, asks = book.sides()
        (bid, bidq), (ask, askq) = bids[0], asks[0]
        mid, total = (bid + ask) / 2, bidq + askq
        values = {
            "best_bid": bid,
            "best_ask": ask,
            "mid": mid,
            "spread_native": ask - bid,
            "spread_bps": (ask - bid) / mid * 10000,
            "weighted_mid": (ask * bidq + bid * askq) / total,
            "signed_imbalance": (bidq - askq) / total,
            "bid_share": bidq / total,
        }
    for name in (
        "best_bid",
        "best_ask",
        "mid",
        "spread_native",
        "spread_bps",
        "weighted_mid",
        "signed_imbalance",
        "bid_share",
    ):
        checks.number(
            "native summary " + name, metrics[name]["value"], values.get(name)
        )
    stream = oracle.trade_stream(instrument)
    start = max(0, oracle.now - MINUTE)
    flow = [
        item
        for item in trades
        if start < item[2].receive_mono_ns <= oracle.now
        and not item[2].payload.is_subscription_history
    ]
    gate = bool(
        oracle.trade_healthy.get(stream)
        and stream in oracle.trade_last
        and oracle.now - oracle.trade_last[stream] <= MAX_AGE
    )
    warm = (
        stream not in oracle.trade_anchor
        or oracle.trade_anchor[stream] > start
        or oracle.now < MINUTE
    )
    totals = side_totals(flow)
    cvd = totals["buy"] - totals["sell"]
    notional = {
        side: sum(
            (
                item[4] * item[2].payload.price
                for item in flow
                if item[2].payload.taker_side == side
            ),
            ZERO,
        )
        for side in SIDES
    }
    for name, value, observed in [
        ("cvd_base", cvd, False),
        ("observed_cvd_base", cvd, True),
        ("cvd_quote", notional["buy"] - notional["sell"], False),
        ("executed_profile_base", sum(totals.values()), True),
    ]:
        row = metrics[name]
        eligible = gate and bool(flow) and (observed or not warm)
        checks.equal(name + " gate", row["eligibility"]["eligible"], eligible)
        checks.number(
            name + " exact receive-window value",
            row["value"],
            value if eligible else None,
        )
        checks.equal(
            name + " window",
            (int(row["window"]["start_mono_ns"]), int(row["window"]["end_mono_ns"])),
            (start, oracle.now),
        )
        if gate and warm and not observed:
            checks.true(
                name + " warming disclosed",
                "trade_window_warming" in row["eligibility"]["reasons"],
            )
    for side in SIDES:
        for prefix, observed in (("trade_", False), ("observed_trade_", True)):
            row = metrics[prefix + side + "_notional"]
            eligible = gate and bool(flow) and (observed or not warm)
            checks.number(
                prefix + side + " native notional",
                row["value"],
                notional[side] if eligible else None,
            )
            checks.equal(
                "trade metric quote unit", row["unit"], str(metadata.quote.asset_id)
            )
    book_warm = book.anchor is None or book.anchor > start or oracle.now < MINUTE
    for kind in ("event_ofi", "snapshot_best_quote_flow"):
        exact_flow = metadata.venue == "coinbase"
        eligible = (
            book_usable and not book_warm and (exact_flow == (kind == "event_ofi"))
        )
        transitions = [
            item for item in book.transitions if start < item[0] <= oracle.now
        ]
        if kind == "event_ofi" and any(item[2] != kind for item in transitions):
            eligible = False
        row = metrics[kind]
        checks.equal(
            kind + " source/window gate", row["eligibility"]["eligible"], eligible
        )
        checks.number(
            kind + " exact transition sum",
            row["value"],
            sum((item[1] for item in transitions if item[2] == kind), ZERO)
            if eligible
            else None,
        )
        checks.equal(
            kind + " window",
            (int(row["window"]["start_mono_ns"]), int(row["window"]["end_mono_ns"])),
            (start, oracle.now),
        )
        if book.event is not None:
            checks.equal(
                kind + " warming reason",
                "book_window_warming" in row["eligibility"]["reasons"],
                book_warm,
            )
        if book_usable and metadata.venue == "hyperliquid" and kind == "event_ofi":
            checks.true(
                "snapshot is not event OFI",
                "missing_exact_event_flow" in row["eligibility"]["reasons"],
            )
    profile = defaultdict(lambda: [ZERO, ZERO, ZERO, ZERO])
    if gate and flow:
        for _, _, event, _, base in flow:
            amounts = profile[event.payload.price]
            amounts[SIDES.index(event.payload.taker_side)] += base
            amounts[3] += base * event.payload.price
    limit = int(analytics["presentation"]["profile_limit"])
    expected = sorted(profile.items())[:limit]
    checks.equal("native profile row count", len(analytics["profile"]), len(expected))
    checks.equal(
        "native profile omission count",
        int(analytics["presentation"]["profile_omitted"]),
        max(0, len(profile) - limit),
    )
    for row, (price, amounts) in zip(analytics["profile"], expected):
        checks.number("native profile price", row["price"], price)
        for key, amount in zip(
            ("buy_base", "sell_base", "unknown_base", "quote_notional"), amounts
        ):
            checks.number("native profile " + key, row[key], amount)
    return {
        "window_start_mono_ns": str(start),
        "window_end_mono_ns": str(oracle.now),
        "known_side_delta_base": cvd,
        "buy_sell_unknown_base": totals,
        "trade_gate": gate,
        "trade_window_warming": warm,
        "book_window_warming": book_warm,
        "metric_gates": {
            name: row["eligibility"]
            for name, row in metrics.items()
            if name
            in (
                "cvd_base",
                "observed_cvd_base",
                "event_ofi",
                "snapshot_best_quote_flow",
            )
        },
    }


def check_visual(client, oracle, instrument, metadata, checks):
    end = oracle.now
    start = max(0, end - 70 * SECOND) // (5 * SECOND) * (5 * SECOND)
    all_trades = [
        item
        for item in oracle.all_trades[instrument]
        if start <= item[2].receive_mono_ns < end
    ]
    prices = [item[2].payload.price for item in all_trades]
    if not prices and oracle.books[instrument].levels:
        prices = [price for _, price in oracle.books[instrument].levels]
    step = Decimal(10)
    low = max(
        ZERO,
        (min(prices, default=Decimal(60000)) / step).to_integral_value(
            rounding=ROUND_FLOOR
        )
        * step
        - 100,
    )
    view = client.owned(
        "/api/v1/visualization",
        start_ns=str(start),
        end_ns=str(end + SECOND),
        price_min=str(low),
        price_step=str(step),
        bucket_ns=str(5 * SECOND),
        rows=128,
        max_columns=180,
    )
    checks.equal("visual future requested end clamped", int(view["end_ns"]), end)
    checks.equal("visual now prefix", int(view["now_ns"]), end)
    checks.equal("visual instrument", view["instrument_id"], instrument)
    checks.equal("visual units", view["quantity_unit"], str(metadata.base.asset_id))
    checks.equal(
        "visual sampling contract",
        view["sampling"],
        "last_completed_observation_at_boundary_v1",
    )
    expected = {event_key(item[2]): item for item in all_trades}
    actual = {reference_key(row["asof"]): row for row in view["trades"]}
    checks.equal("visual admitted print set", sorted(actual), sorted(expected))
    profile, footprint = (
        defaultdict(lambda: [ZERO, ZERO, ZERO]),
        defaultdict(lambda: [ZERO, ZERO, ZERO]),
    )
    broken = {
        stamp // (5 * SECOND) * (5 * SECOND)
        for stamp in oracle.discontinuities[instrument]
        if start <= stamp < end and stamp % (5 * SECOND)
    }
    for key, item in expected.items():
        _, _, event, _, base = item
        row = actual.get(key)
        if row:
            checks.number("visual print price", row["price"], event.payload.price)
            checks.number("visual print quantity", row["base_quantity"], base)
            checks.equal(
                "visual print clock", int(row["time_ns"]), event.receive_mono_ns
            )
            checks.equal(
                "visual print side", row["taker_side"], event.payload.taker_side
            )
        if event.payload.is_subscription_history:
            continue
        grouped = (event.payload.price / step).to_integral_value(
            rounding=ROUND_FLOOR
        ) * step
        stamp = event.receive_mono_ns // (5 * SECOND) * (5 * SECOND)
        if low <= grouped < low + 128 * step:
            side = SIDES.index(event.payload.taker_side)
            profile[grouped][side] += base
            if stamp not in broken:
                footprint[(stamp, grouped)][side] += base
    for name, expected_rows in (("profile", profile), ("footprints", footprint)):
        rows = view[name]
        keys = [
            (int(row["time_ns"]), Decimal(row["price"]))
            if name == "footprints"
            else Decimal(row["price"])
            for row in rows
        ]
        checks.equal("visual " + name + " exact keys", keys, sorted(expected_rows))
        for row, key in zip(rows, keys):
            for field_name, amount in zip(
                ("buy_base", "sell_base", "unknown_base"),
                expected_rows.get(key, (None,) * 3),
            ):
                checks.number(
                    "visual " + name + " " + field_name, row[field_name], amount
                )
    for column in view["columns"]:
        stamp = int(column["time_ns"])
        checks.true("historical column before frontier", stamp < end)
        checks.equal("native bucket floor", stamp % (5 * SECOND), 0)
        observations = [
            sample
            for sample in oracle.book_observations[instrument]
            if sample[0] <= stamp
        ]
        observation = observations[-1][1] if observations else None
        usable = bool(observation and stamp - observation[1].receive_mono_ns <= MAX_AGE)
        checks.equal("resting sample independent gate", column["eligible"], usable)
        if not usable:
            checks.true(
                "missing depth remains null",
                all(pair == [None, None] for pair in column["cells"]),
            )
            continue
        levels, event, full_depth = observation
        checks.true(
            "resting asof no future", int(column["asof"]["receive_mono_ns"]) <= stamp
        )
        for index, cells in enumerate(column["cells"]):
            price = low + index * step
            for side_index, side in enumerate(("bid", "ask")):
                native = [(p, q) for (s, p), q in levels.items() if s == side]
                quantity = sum(
                    (
                        q * metadata.contract_multiplier
                        for p, q in native
                        if price <= p < price + step
                    ),
                    ZERO,
                )
                if not full_depth and (
                    price < min(p for p, _ in native)
                    if side == "bid"
                    else price + step
                    > max(p for p, _ in native) + (metadata.tick_size or ZERO)
                ):
                    quantity = None
                checks.number(
                    "resting cell exact/native coverage", cells[side_index], quantity
                )
        if stamp in broken:
            checks.equal("cross-gap native candle withheld", column["candle"], None)
    if broken:
        checks.true(
            "visual gap disclosed", "interval_segment_discontinuity" in view["reasons"]
        )
        checks.equal("gap window not complete", view["complete_window"], False)
    if oracle.prefix == 0:
        checks.equal("D0 visual trades", view["trades"], [])
        checks.equal("D0 visual columns", view["columns"], [])
        checks.equal("D0 visual incomplete", view["complete_window"], False)
    # Deliberately bounded output cap: never change the requested native population.
    if len(view["columns"]) > 2:
        capped = client.owned(
            "/api/v1/visualization",
            start_ns=str(start),
            end_ns=str(end),
            price_min=str(low),
            price_step=str(step),
            bucket_ns=str(5 * SECOND),
            rows=128,
            max_columns=2,
        )
        checks.equal("visual explicit column cap", len(capped["columns"]), 2)
        checks.true("visual cap disclosure", "column_output_limit" in capped["reasons"])
        checks.equal("capped window incomplete", capped["complete_window"], False)
    return {
        "start_ns": str(start),
        "end_ns": str(end),
        "bucket_ns": str(5 * SECOND),
        "price_step": step,
        "profile_delta_base": sum((row[0] - row[1] for row in profile.values()), ZERO),
        "footprint_delta_base": sum(
            (row[0] - row[1] for row in footprint.values()), ZERO
        ),
        "reasons": view["reasons"],
        "truncated": view["truncated"],
        "complete_window": view["complete_window"],
    }


def check_positioning(client, oracle, instrument, checks):
    result = client.owned("/api/v1/positioning", interval="1m", limit=500)
    checks.equal("positioning highwater", int(result["highwater"]), oracle.prefix)
    checks.equal("positioning receive clock", result["time_basis"], "receive_utc")
    checks.equal("positioning selected identity", result["instrument_id"], instrument)
    checks.equal("positioning partial", result["partial"], True)
    for series in result["series"]:
        stream = series["stream_id"]
        spec = oracle.specs[stream]
        checks.equal(
            "positioning relation",
            series["relation"],
            "selected"
            if str(spec.instrument.instrument_id) == instrument
            else "related_underlying",
        )
        checks.equal(
            "positioning native quote",
            series["quote_asset_id"],
            str(spec.instrument.quote.asset_id),
        )
        checks.equal(
            "funding unit", series["funding_rate_unit"], "fraction_per_funding_interval"
        )
        grouped = defaultdict(list)
        for event in oracle.contexts[stream]:
            stamp = oracle.origin[1] + event.receive_mono_ns - oracle.origin[0]
            grouped[stamp // MINUTE * MINUTE].append((event, stamp))
        checks.equal(
            "positioning bucket set",
            [int(row["start_ns"]) for row in series["bars"]],
            sorted(grouped),
        )
        for row in series["bars"]:
            events = grouped[int(row["start_ns"])]
            interest = [
                event.payload.open_interest
                for event, _ in events
                if event.payload.open_interest is not None
            ]
            checks.equal("positioning samples", int(row["samples"]), len(events))
            checks.equal(
                "positioning coverage",
                (int(row["first_ns"]), int(row["last_ns"])),
                (events[0][1], events[-1][1]),
            )
            checks.true("positioning no future", int(row["last_ns"]) <= oracle.frontier)
            checks.equal(
                "positioning source-time closure",
                row["closed"],
                int(row["end_ns"]) <= oracle.frontier,
            )
            if interest:
                for key, value in zip(
                    ("open", "high", "low", "close", "change"),
                    (
                        interest[0],
                        max(interest),
                        min(interest),
                        interest[-1],
                        interest[-1] - interest[0],
                    ),
                ):
                    checks.number(
                        "positioning OI " + key,
                        (row["open_interest"] or {}).get(key),
                        value,
                    )
            else:
                checks.equal("missing OI", row["open_interest"], None)
            for key in ("mark", "oracle", "funding_rate"):
                values = [
                    getattr(event.payload, key)
                    for event, _ in events
                    if getattr(event.payload, key) is not None
                ]
                checks.number(
                    "positioning " + key, row[key], values[-1] if values else None
                )
            funded = [
                event.payload
                for event, _ in events
                if event.payload.funding_rate is not None
            ]
            checks.equal(
                "funding interval",
                None
                if row["funding_interval_ns"] is None
                else int(row["funding_interval_ns"]),
                funded[-1].funding_interval_ns if funded else None,
            )
        if grouped:
            checks.equal(
                "OI native unit",
                series["open_interest_unit"],
                oracle.contexts[stream][-1].payload.open_interest_unit,
            )
    expected_streams = sorted(
        str(spec.stream_id)
        for spec in oracle.specs.values()
        if spec.key.channel == "context"
    )
    checks.equal(
        "positioning subscribed scope",
        sorted(series["stream_id"] for series in result["series"]),
        expected_streams,
    )
    return {
        "status": result["status"],
        "relations": [
            {
                "instrument_id": row["instrument_id"],
                "relation": row["relation"],
                "open_interest_unit": row["open_interest_unit"],
                "quote_asset_id": row["quote_asset_id"],
            }
            for row in result["series"]
        ],
    }


def compact(value):
    """Expected visible display label, not an exact monetary substitute."""
    absolute = abs(value)
    sign = "-" if value < 0 else ""
    if absolute >= 1000000000:
        return sign + format(absolute / Decimal(1000000000), ".1f") + "B"
    if absolute >= 1000000:
        return sign + format(absolute / Decimal(1000000), ".1f") + "M"
    if absolute >= 1000:
        return sign + format(absolute / Decimal(1000), ".1f") + "K"
    digits = (
        0
        if absolute >= 100
        else 1
        if absolute >= 10
        else 2
        if absolute >= 1
        else 3
        if absolute >= Decimal("0.01")
        else 4
    )
    return "0" if not value else sign + format(absolute, f".{digits}f")


def display_expectation(oracle, instrument):
    trades = [
        item
        for item in oracle.trades(instrument)
        if not item[2].payload.is_subscription_history
    ]
    if not trades:
        return {
            "status": "no admitted display prints",
            "comparison": "not performed by this endpoint oracle",
        }
    first = trades[0][2].payload.price
    raw_tick = first / 10000
    magnitude = Decimal(10) ** raw_tick.adjusted()
    normalized = raw_tick / magnitude
    nice = next(
        (
            value
            for value in map(Decimal, ("1", "2", "2.5", "5", "10"))
            if normalized <= value
        )
    )
    minimum = oracle.specs[oracle.trade_stream(instrument)].instrument.tick_size
    tick = nice * magnitude
    if minimum:
        tick = (tick / minimum).to_integral_value(rounding=ROUND_CEILING) * minimum
    amounts = defaultdict(lambda: [ZERO, ZERO, ZERO])
    for _, _, event, _, base in trades:
        # JS Math.round for positive financial prices: half goes upward, not floor.
        price = (event.payload.price / tick).to_integral_value(
            rounding=ROUND_HALF_UP
        ) * tick
        amounts[price][SIDES.index(event.payload.taker_side)] += base
    prices = sorted(amounts)
    volumes = {price: sum(amounts[price]) for price in prices}
    poc = max(prices, key=lambda price: (volumes[price], -price))
    lo = hi = prices.index(poc)
    accumulated = volumes[poc]
    target = sum(volumes.values()) * Decimal("0.7")
    while accumulated < target and (lo > 0 or hi < len(prices) - 1):
        high = volumes[prices[hi + 1]] if hi + 1 < len(prices) else ZERO
        low = volumes[prices[lo - 1]] if lo else ZERO
        if hi + 1 < len(prices) and high >= low:
            hi += 1
            accumulated += high
        else:
            lo -= 1
            accumulated += low
    sides = side_totals(trades)
    volume = sum(sides.values())
    notional = sum((item[2].payload.price * item[4] for item in trades), ZERO)
    last = trades[-1][2].payload.price
    high = max(item[2].payload.price for item in trades)
    low = min(item[2].payload.price for item in trades)
    vwap = notional / volume
    variance = (
        sum((item[2].payload.price ** 2 * item[4] for item in trades), ZERO) / volume
        - vwap**2
    )
    std = max(ZERO, variance).sqrt()
    values = {
        "poc": poc,
        "val": prices[lo],
        "vah": prices[hi],
        "last": last,
        "open": first,
        "high": high,
        "low": low,
        "vwap": vwap,
        "vwap_standard_deviation": std,
        "volume": volume,
        "notional": notional,
        "delta": sides["buy"] - sides["sell"],
        **{side + "_volume": sides[side] for side in SIDES},
    }
    decimals = max(max(0, -tick.normalize().as_tuple().exponent), 1)
    labels = {
        key: format(value, f",.{decimals}f")
        for key, value in values.items()
        if key in ("poc", "val", "vah", "last", "open", "high", "low", "vwap")
    }
    labels.update(
        volume=compact(volume),
        notional=compact(notional),
        delta=("+" if values["delta"] > 0 else "") + compact(values["delta"]),
    )
    return {
        "owner": "frontend NativeMarketBridge / DisplayStudies / computeVolumeProfile",
        "comparison": "EXPECTED ONLY: lead must compare visible production controls/DOM; not a native endpoint pass",
        "instrument_id": instrument,
        "delivery": str(oracle.prefix),
        "interval": "1m",
        "display_group_step": tick,
        "price_grouping": "nearest positive tick; ties upward",
        "value_area_fraction": "0.7",
        "poc_tie": "lowest numeric price",
        "value_area_tie": "upper neighboring price",
        "price_label_decimals": decimals,
        "print_count": len(trades),
        "side_counts": dict(Counter(item[2].payload.taker_side for item in trades)),
        "raw_exact_expected": values,
        "expected_display_labels": labels,
        "profile": [
            {
                "price": price,
                "buy_base": amounts[price][0],
                "sell_base": amounts[price][1],
                "unknown_base": amounts[price][2],
                "total_base": volumes[price],
                "delta_base": amounts[price][0] - amounts[price][1],
            }
            for price in prices
        ],
        "limits": [
            "Display owner uses floating plotting numbers; labels are comparison precision, never native financial authority.",
            "Native analytics profile is a separate 60-second exact-price window and has no POC/value-area DTO.",
            "All retained single-market admitted prints after that trade stream's last continuity boundary; not book-gap reset.",
        ],
    }


def prefixes(batches, streams, instrument, display_prefix):
    stream_ids = {
        str(spec.stream_id)
        for spec in streams
        if str(spec.instrument.instrument_id) == instrument
        and spec.key.channel in ("book", "trades", "trade")
    }
    gaps = [
        (batch.delivery_index, event)
        for batch in batches
        for event in batch.events
        if str(event.stream_id) in stream_ids and isinstance(event.payload, Gap)
    ]
    if len(gaps) != 2:
        raise ValueError(
            "expected independent book/trade gaps for each bounded PR3 instrument"
        )
    cuts = {0, len(batches), display_prefix}
    for delivery, event in gaps:
        cuts.update((delivery - 1, delivery))
        recovered = next(
            (
                batch.delivery_index
                for batch in batches[delivery:]
                if any(
                    item.stream_id == event.stream_id
                    and isinstance(item.payload, (BookUpdate, Trade))
                    for item in batch.events
                )
            ),
            None,
        )
        if recovered is None:
            raise ValueError("gap has no recorded recovery")
        cuts.add(recovered)
    if not all(0 <= value <= len(batches) for value in cuts):
        raise ValueError("requested display prefix outside verified recording")
    # End with the older prefix: a genuine backward reconstruction, not just monotone seeking.
    ordered = sorted(cuts)
    return ordered + [min(delivery for delivery, _ in gaps) - 1, 0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument(
        "--offline-server",
        action="store_true",
        required=True,
        help="acknowledge server is disposable, started without --network and with only synthetic capture",
    )
    parser.add_argument(
        "--source-id",
        help="optional opaque replay source ID; otherwise match unique capture directory label",
    )
    parser.add_argument("--display-prefix", type=int, default=1672)
    parser.add_argument(
        "--report", type=Path, help="new private JSON report; never overwritten"
    )
    args = parser.parse_args()
    checks = Checks()
    client = Client(args.base_url)
    report = {
        "kind": "independent PR3 stored-input/Decimal/native-DTO oracle",
        "status": "not completed",
        "limits": [
            "Synthetic offline recording only, not exchange, execution, live readiness or performance evidence.",
            "Test-only pinned-population evidence; not a deployment validator or a general-purpose economics oracle.",
            "No producer arithmetic imported. Native storage verification is shared, expected aggregations are independent.",
            "HTTP durations are request observations, not rendering or feed latency.",
            "Display POC/value-area/session labels are independent expectations requiring separate actual DOM comparison.",
        ],
    }
    report["oracle_sha256"] = sha256(Path(__file__).read_bytes()).hexdigest()
    report["contract_source_sha256"] = {
        path: sha256((REPOSITORY / path).read_bytes()).hexdigest()
        for path in (
            "tests/fixtures/workstation/demo-v3.json",
            "src/workstation/adapters/hyperliquid.py",
            "src/workstation/adapters/coinbase.py",
            "src/workstation/book.py",
            "src/workstation/analytics.py",
            "src/workstation/candles.py",
            "src/workstation/visuals.py",
            "src/workstation/positioning.py",
            "src/workstation/market_presentation.py",
            "frontend/src/orderflow/lib/engine/orderFlowEngine.ts",
            "frontend/src/orderflow/lib/session/NativeMarketBridge.ts",
            "frontend/src/orderflow/lib/format.ts",
        )
    }
    if args.report and (args.report.exists() or args.report.is_symlink()):
        parser.error("--report must be a new private file")
    try:
        with localcontext() as context:
            context.prec, context.rounding = 80, ROUND_HALF_EVEN
            with RecordingReader(args.capture, verify=True) as reader:
                manifest = reader.manifest
                if not manifest.complete or "TEST ONLY" not in manifest.provenance:
                    raise ValueError(
                        "only complete explicitly TEST ONLY synthetic captures are accepted"
                    )
                if not 1 <= manifest.batch_count <= 10000:
                    raise ValueError("recording exceeds bounded oracle workload")
                batches = list(reader.iter_batches())
                checks.equal(
                    "contiguous delivery indices",
                    [batch.delivery_index for batch in batches],
                    list(range(1, len(batches) + 1)),
                )
                checks.equal(
                    "verified manifest delivery count",
                    len(batches),
                    manifest.batch_count,
                )
                checks.true(
                    "two declared native markets",
                    {str(spec.instrument.instrument_id) for spec in manifest.streams}
                    == {COINBASE, HYPERLIQUID},
                )
                report["raw_input_comparisons"] = verify_raw(reader, batches, checks)
                digest = sha256(
                    (args.capture / "manifest.json").read_bytes()
                ).hexdigest()
                identity = f"recording:{manifest.session_id}:{digest}"
                report["population"] = {
                    "session_id": str(manifest.session_id),
                    "manifest_sha256": digest,
                    "source_identity": identity,
                    "deliveries": len(batches),
                    "events": manifest.event_count,
                    "provenance": manifest.provenance,
                }
                trade_events = [
                    event
                    for batch in batches
                    for event in batch.events
                    if isinstance(event.payload, Trade)
                ]
                different_buckets = sum(
                    event.exchange_event_wall_ns is not None
                    and event.receive_wall_ns // MINUTE
                    != event.exchange_event_wall_ns // MINUTE
                    for event in trade_events
                )
                report["clock_population"] = {
                    "trade_count": len(trade_events),
                    "receive_exchange_different_1m_bucket_count": different_buckets,
                    "note": "Exact receive/exchange references are checked independently. "
                    "A zero differing-bucket count does not exercise a cross-minute clock-confusion negative.",
                }
                catalog = client.request("GET", "/api/v1/sources")
                if any(source["mode"] == "live" for source in catalog["sources"]):
                    raise ValueError(
                        "server advertises a live source; refuse non-offline environment"
                    )
                sources = [
                    source
                    for source in catalog["sources"]
                    if source["mode"] == "replay"
                    and source["status"] == "ready"
                    and (
                        source["id"] == args.source_id
                        if args.source_id
                        else source["label"] == args.capture.name
                    )
                ]
                if len(sources) != 1:
                    raise ValueError(
                        "capture must have exactly one ready replay source; pass its opaque --source-id if needed"
                    )
                source = sources[0]
                if not source["synthetic"]:
                    raise ValueError(
                        "server does not label the selected recording synthetic"
                    )
                for instrument in (COINBASE, HYPERLIQUID):
                    metadata = next(
                        spec.instrument
                        for spec in manifest.streams
                        if str(spec.instrument.instrument_id) == instrument
                        and spec.key.channel == "book"
                    )
                    expected_units = (
                        ("USD", None, "BTC")
                        if instrument == COINBASE
                        else ("USDT", HYPERLIQUID_COLLATERAL, "BTC")
                    )
                    checks.equal(
                        "native quote/settlement/base",
                        (
                            str(metadata.quote.asset_id),
                            None
                            if metadata.settlement is None
                            else str(metadata.settlement.asset_id),
                            str(metadata.base.asset_id),
                        ),
                        expected_units,
                    )
                    if instrument == HYPERLIQUID and metadata.settlement is not None:
                        # Pinned demo-v3 spot metadata, token index 0; do not
                        # collapse this native identity to the display ticker.
                        checks.equal(
                            "native collateral symbol/token/network/contract",
                            (
                                metadata.settlement.ticker,
                                metadata.settlement.native_token_id,
                                metadata.settlement.network,
                                metadata.settlement.contract_address,
                            ),
                            (
                                "USDC",
                                "0",
                                "hypercore",
                                "0x6b9e773128f453f5c2c60935ee2de2cbc5390a24",
                            ),
                        )
                    initial = client.request(
                        "POST",
                        "/api/v1/sessions",
                        {
                            "mode": "replay",
                            "source_id": source["id"],
                            "instrument_id": instrument,
                        },
                    )
                    client.session, client.frame = initial["session_id"], initial
                    try:
                        client.settled(initial)
                        for prefix in prefixes(
                            batches, manifest.streams, instrument, args.display_prefix
                        ):
                            before = len(checks.failures)
                            frame = client.seek(prefix)
                            checks.equal(
                                "native replay delivery",
                                int(frame["replay"]["cursor"]["delivery_index"]),
                                prefix,
                            )
                            oracle = Oracle(batches, manifest.streams, prefix)
                            page, trades = check_market(
                                client, oracle, instrument, checks
                            )
                            checks.equal(
                                "verified recording identity",
                                page["source_identity"],
                                identity,
                            )
                            candle = check_candles(
                                client, oracle, instrument, trades, checks
                            )
                            book_usable = check_book(
                                client, oracle, instrument, metadata, page, checks
                            )
                            metrics = check_analytics(
                                frame,
                                oracle,
                                instrument,
                                metadata,
                                trades,
                                book_usable,
                                checks,
                            )
                            visual = check_visual(
                                client, oracle, instrument, metadata, checks
                            )
                            positioning = check_positioning(
                                client, oracle, instrument, checks
                            )
                            checks.cases.append(
                                {
                                    "instrument_id": instrument,
                                    "delivery": str(prefix),
                                    "eligible_prints": len(trades),
                                    "side_counts": dict(
                                        Counter(
                                            item[2].payload.taker_side
                                            for item in trades
                                        )
                                    ),
                                    "candle_count": len(candle["candles"]),
                                    "book_eligible": book_usable,
                                    "analytics": metrics,
                                    "visual": visual,
                                    "positioning": positioning,
                                    "discrepancies": len(checks.failures) - before,
                                }
                            )
                            if instrument == COINBASE and prefix == args.display_prefix:
                                report["display_expectations"] = display_expectation(
                                    oracle, instrument
                                )
                    finally:
                        closed = client.close()
                        checks.equal(
                            "only owned session closed", closed, {"closed": True}
                        )
            report["status"] = (
                "failed"
                if checks.failures
                else "native DTO comparisons passed; display comparison pending"
            )
    except Exception as error:
        report["status"] = "failed"
        report["error"] = {"type": type(error).__name__, "message": str(error)}
        try:
            if client.session:
                report["cleanup"] = client.close()
        except Exception as cleanup_error:
            report["cleanup_error"] = str(cleanup_error)
    report.update(
        checks=checks.count,
        discrepancies=checks.failures,
        cases=checks.cases,
        requests=client.requests,
    )
    payload = json.dumps(report, indent=2, sort_keys=True, default=text) + "\n"
    if args.report:
        with args.report.open("x", encoding="utf-8") as output:
            output.write(payload)
    print(payload, end="")
    return 1 if report["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
