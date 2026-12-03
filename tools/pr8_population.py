"""Author a bounded TEST ONLY corpus; never imports external data or opens a network.

Run ``python -m tools.pr8_population --root /private/parent/absent-catalog``.
The existing parent must be owned by this user and mode 0700. The destination
must be absent and outside every Git worktree.
Historical inner clocks are authored simulation clocks, NOT historical local
knowledge. Catalog publications and envelope knowledge use actual wall time.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import time
import zipfile

from src.market_intelligence.archive import ArchiveSpec, convert
from src.market_intelligence.catalog import Catalog
from src.market_intelligence.evidence import encode_packet

DAY = "2025-01-01"
START_NS = 1735689600000000000
MINUTE_NS = 60_000_000_000
END_NS = START_NS + 30 * MINUTE_NS
EARLIER_NS = START_NS + 15 * MINUTE_NS
DEFAULT_START_NS = START_NS + 10 * MINUTE_NS
SOURCE = "controlled"
NOTICE = "TEST ONLY: deterministic authored synthetic data; not market evidence"


def _private_root(root: Path) -> None:
    if not root.is_absolute() or ".." in root.parts:
        raise ValueError("root must be an absolute absent private path")
    if root.exists() or root.is_symlink():
        raise ValueError("root must be absent; existing output is never replaced")
    parent = root.parent
    info = parent.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise ValueError("parent must be an existing user-owned private directory")
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError("parent must be private (no group or other permissions)")
    # Resolve platform aliases such as macOS /var before checking Git ancestry.
    for ancestor in (parent.resolve(), *parent.resolve().parents):
        if (ancestor / ".git").exists():
            raise ValueError("controlled output must remain outside Git")
    root.mkdir(mode=0o700)


def _archive_rows(leg: str) -> dict[str, list[str]]:
    """Author 30 active minutes and explicit quiet bars, never venue history."""
    factor = 1000 if leg == "spot" else 1_000_000
    best = ",True" if leg == "spot" else ""
    aggregates, executions = [], []
    buckets: list[list[tuple[int, int, bool]]] = [[] for _ in range(30)]
    for minute in range(30):
        price = 100 + minute % 5 + (2 if leg == "um" else 0)
        size = 1 + minute % 3
        maker = (minute % 4 in (1, 2)) != (leg == "um")
        first_id = 100 + minute * 2
        times = [
            START_NS + minute * MINUTE_NS + 10_000_000_000,
            START_NS + minute * MINUTE_NS + 20_000_000_000,
        ]
        if minute == 1:
            times = [START_NS + MINUTE_NS - 1_000_000, START_NS + MINUTE_NS + 1_000_000]
        for index, event in enumerate(times):
            executions.append(
                f"{first_id + index},{price},{size},{price * size},"
                f"{event // factor},{maker}{best}"
            )
            buckets[(event - START_NS) // MINUTE_NS].append((price, size, maker))
        aggregates.append(
            f"{10 + minute},{price},{size * 2},{first_id},{first_id + 1},"
            f"{times[-1] // factor},{maker}{best}"
        )
    bars = []
    for minute, trades in enumerate(buckets):
        opening = (START_NS + minute * MINUTE_NS) // factor
        prices = [price for price, _, _ in trades]
        volume = sum(size for _, size, _ in trades)
        quote = sum(price * size for price, size, _ in trades)
        buy = sum(size for _, size, maker in trades if not maker)
        buy_quote = sum(price * size for price, size, maker in trades if not maker)
        bars.append(
            f"{opening},{prices[0]},{max(prices)},{min(prices)},{prices[-1]},"
            f"{volume},{opening + MINUTE_NS // factor - 1},{quote},{len(trades)},"
            f"{buy},{buy_quote},0"
        )
    # This is a source-authored synthetic quiet period, not missing-data fill.
    # No executions, aggregates, or observed-sensor coverage are added here.
    last_synthetic_close = 104 + (2 if leg == "um" else 0)
    for minute in range(30, 1440):
        opening = (START_NS + minute * MINUTE_NS) // factor
        bars.append(
            f"{opening},{last_synthetic_close},{last_synthetic_close},"
            f"{last_synthetic_close},{last_synthetic_close},0,"
            f"{opening + MINUTE_NS // factor - 1},0,0,0,0,0"
        )
    return {"aggTrades": aggregates, "trades": executions, "1m": bars}


def _archive_facts(writer, root: Path) -> dict:
    facts = {}
    for leg in ("spot", "um"):
        folder = root / "authored-inputs" / leg
        folder.mkdir(parents=True, mode=0o700)
        for product, rows in _archive_rows(leg).items():
            spec = ArchiveSpec(leg, product, DAY)
            path = folder / spec.basename
            # Fixed ZIP metadata makes the authored bytes reproducible.
            member = zipfile.ZipInfo(spec.basename[:-4] + ".csv", (2025, 1, 1, 0, 0, 0))
            member.compress_type = zipfile.ZIP_DEFLATED
            member.external_attr = 0o600 << 16
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr(member, "\n".join(rows) + "\n")
            checksum = f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {spec.basename}\n".encode()
            path.with_name(path.name + ".CHECKSUM").write_bytes(checksum)
            parquet = folder / (spec.basename[:-4] + ".parquet")
            meta = convert(
                spec,
                path,
                checksum,
                parquet,
                max_rows={"aggTrades": 30, "trades": 60, "1m": 1440}[product],
                max_archive_bytes=1_048_576,
                max_decoded_bytes=1_048_576,
            )
            meta.update(
                source=SOURCE,
                evidence_class="controlled",
                source_shape="binance-vision",
                notice=NOTICE,
                selection_start_ns=spec.start_ns,
                selection_end_ns=spec.end_ns,
                coverage_claim=(
                    "Authored synthetic UTC day: 30 active minutes, then 1410 "
                    "intentionally quiet minutes at the last synthetic close; "
                    "not observed venue history"
                    if product == "1m"
                    else "Authored executions only in the first 30 minutes; "
                    "no trades authored in the remaining synthetic day; "
                    "not observed venue history"
                ),
            )
            facts[f"archive:{leg}:{product}:{DAY}"] = writer.put(parquet, meta)
    return facts


def _record(kind: str, key: str, valid: int, known: int, payload: dict) -> dict:
    return {
        "kind": kind,
        "key": key,
        "valid_ns": valid,
        "known_ns": known,
        "payload": payload,
    }


def _position_records(known: int, revision: int) -> list[dict]:
    records = []
    for token in ("protocol-a", "protocol-b", "protocol-c", "protocol-d", "protocol-e"):
        records.append(
            _record(
                "roster",
                token,
                START_NS,
                known,
                {"member_id": token, "dexes": [""], "public": True},
            )
        )
        records.append(
            _record(
                "membership",
                token,
                START_NS,
                known,
                {
                    "member_id": token,
                    "effective_from_ns": START_NS,
                    "effective_to_ns": None,
                    "known_ns": START_NS,
                    "revision": "controlled-membership-1",
                    "state": "active",
                    "reason": "Authored public-protocol-shaped test cohort",
                },
            )
        )
    exit_ns = START_NS + 20 * MINUTE_NS
    records.append(
        _record(
            "membership",
            "protocol-e-exit",
            exit_ns,
            known,
            {
                "member_id": "protocol-e",
                "effective_from_ns": exit_ns,
                "effective_to_ns": None,
                "known_ns": exit_ns,
                "revision": "controlled-membership-2",
                "state": "exited",
                "reason": "Controlled attrition; never silently remove missing members",
            },
        )
    )
    for vintage, cut in enumerate((EARLIER_NS, END_NS)):
        valid = cut - 1_000_000_000
        for index, token in enumerate(
            ("protocol-a", "protocol-b", "protocol-c", "protocol-d", "protocol-e")
        ):
            size = (
                str((2 if vintage == 0 else 3 + revision))
                if index == 0
                else "-2"
                if index == 1
                else "1"
            )
            positions = (
                []
                if index >= 3
                else [
                    {
                        "coin": "BTC",
                        "contract_id": "controlled-btc-perp",
                        "signed_size": size,
                        "base_unit": "BTC",
                        "liquidation_px": "90"
                        if index == 0
                        else "112"
                        if index == 1
                        else None,
                        "margin_mode": "cross" if index == 2 else "isolated",
                    }
                ]
            )
            digest = hashlib.sha256(
                json.dumps(positions, sort_keys=True).encode()
            ).hexdigest()
            payload = {
                "member_id": token,
                "dex": "",
                "source_ns": valid,
                "sent_ns": valid,
                "received_ns": valid + 1_000_000,
                "receipt_seq": vintage * 10 + index + 1,
                "status": "failed" if index == 3 else "ok",
                "positions": positions,
                "source": SOURCE,
                "payload_sha256": digest,
                "mode": "standard",
                "revision_of": None,
            }
            records.append(
                _record("account", f"{token}-{vintage}", valid, known, payload)
            )
        records.append(
            _record(
                "mark",
                f"mark-{vintage}",
                valid,
                known,
                {
                    "dex": "",
                    "coin": "BTC",
                    "contract_id": "controlled-btc-perp",
                    "base_unit": "BTC",
                    "quote_unit": "USDT",
                    "price": "100" if vintage == 0 else "102",
                    "source_ns": valid,
                    "received_ns": valid + 1_000_000,
                    "source": SOURCE,
                    "version": f"controlled-mark-{vintage}",
                    "clock_domain": "venue",
                },
            )
        )
    return records


def _scenario_records(known: int) -> list[dict]:
    records = []
    # Explicit hypothetical snapshots, not allocations inferred from OI/prints.
    # Lots are disjoint within each side; later missing knowledge is retained
    # in the unknown reservoir rather than silently deleting economic mass.
    sizes_by_cut = (
        (0, (1, 2, 5)),
        (5, (2, 3, 3)),
        (10, (3, 1, 4)),
        (15, (2, 1, 4)),
        (20, (1, 2, 3)),
        (25, (1, 3, 2)),
    )
    for minute, sizes in sizes_by_cut:
        cut = START_NS + minute * MINUTE_NS
        step = minute // 5
        for alternative in (0, 1):
            scenario = (
                "controlled-low-reserve"
                if alternative == 0
                else "controlled-high-reserve"
            )
            lots = []
            for side in ("long", "short"):
                for index, (size, entry, reserve) in enumerate(
                    zip(sizes, (98, 100, 102), (5, 12, 22), strict=True)
                ):
                    lots.append(
                        {
                            "lot_id": f"{side}-illustrative-{index}",
                            "side": side,
                            "created_ns": START_NS,
                            "size_base": str(size),
                            "entry": str(entry),
                            "collateral_quote": str(
                                size * (reserve + step + 4 * alternative)
                            ),
                            "closing_reserve_rate": "0.001"
                            if alternative == 0
                            else "0.003",
                            "margin_mode": "isolated",
                        }
                    )
                lots.append(
                    {
                        "lot_id": f"{side}-unknown",
                        "side": side,
                        "created_ns": START_NS,
                        "size_base": str(10 - sum(sizes)),
                        "entry": None,
                        "collateral_quote": None,
                        "closing_reserve_rate": "0",
                        "margin_mode": "isolated",
                    }
                )
            payload = {
                "scenario_id": scenario,
                "population": "controlled-balanced-inventory",
                "instrument": {
                    "venue": "binance",
                    "symbol": "BTCUSDT",
                    "base": "BTC",
                    "quote": "USDT",
                },
                "input_vintage": "controlled-authored-v2",
                "cutoff_ns": cut,
                "known_ns": cut,
                "oi_base": "10",
                "lots": lots,
                "assumptions": [
                    NOTICE
                    + "; explicitly hypothetical disjoint illustrative lots, not individual positions",
                    "Synthetic inner clocks; actual knowledge fenced by catalog publication",
                    "Each side conserves 10 BTC. Unknown entry or collateral: 2 BTC at minutes 0, 5 and 10; 3 at minute 15; 4 at minutes 20 and 25.",
                    "These are authored snapshots, not inferred trades or positions. Low and high reserve assumptions are alternatives, never additive.",
                ],
                "mark": {
                    "price": str(100 + minute // 10),
                    "event_ns": cut,
                    "known_ns": cut,
                    "source": SOURCE,
                },
                "schedule": {
                    "version": "controlled-two-tiers-v1",
                    "known_ns": START_NS,
                    "valid_from_ns": START_NS,
                    "valid_until_ns": None,
                    "tiers": [
                        {
                            "lower": "0",
                            "upper": "800",
                            "rate": "0.005",
                            "deduction": "0",
                        },
                        {
                            "lower": "800",
                            "upper": None,
                            "rate": "0.01",
                            "deduction": "4",
                        },
                    ],
                    "provenance": "controlled-authored-sensitivity-not-venue-schedule",
                },
                "grid": {
                    "price_origin": "0",
                    "price_width": "5",
                    "price_count": 40,
                    "time_origin_ns": START_NS,
                    "time_step_ns": 5 * MINUTE_NS,
                },
            }
            records.append(
                _record("scenario", f"{scenario}-{minute}", cut, known, payload)
            )
    return records


def _forced_records(known: int) -> list[dict]:
    records = []
    for index, minute in enumerate((4, 14, 24)):
        valid = START_NS + minute * MINUTE_NS
        ms = valid // 1_000_000
        for venue in ("binance", "bybit"):
            message = (
                {
                    "e": "forceOrder",
                    "E": ms + 1,
                    "o": {
                        "s": "BTCUSDT",
                        "S": "SELL" if index % 2 == 0 else "BUY",
                        "q": "10",
                        "l": "1.25",
                        "z": "3.75",
                        "p": "100",
                        "ap": "99.5",
                        "T": ms,
                        "X": "PARTIALLY_FILLED",
                        "o": "LIMIT",
                        "f": "IOC",
                    },
                }
                if venue == "binance"
                else {
                    "topic": "allLiquidation.BTCUSDT",
                    "ts": ms + 1,
                    "data": [
                        {"s": "BTCUSDT", "S": "Buy", "v": "2", "p": "94", "T": ms},
                        {"s": "BTCUSDT", "S": "Sell", "v": "3", "p": "108", "T": ms},
                    ],
                }
            )
            payload = {
                "venue": venue,
                "symbol": "BTCUSDT",
                "base": "BTC",
                "quote": "USDT",
                "delivery": {
                    "session": "controlled-forced",
                    "sequence": index + 1,
                    "received_ns": valid + 2_000_000,
                    "known_ns": valid + 2_000_000,
                    "schema_version": "controlled-native-shape-v1",
                    "provenance": "controlled-authored-synthetic-not-market-evidence",
                },
                "message": message,
            }
            if venue == "binance":
                payload["selector"] = {
                    "documented": "latest",
                    "document_version": "controlled-doc-shape",
                    "effective": "unknown",
                    "effective_evidence": None,
                }
            records.append(
                _record("forced", f"{venue}-{minute}", valid, known, payload)
            )
    return records


def _sensor_records(known: int) -> list[dict]:
    records = []
    for venue in ("binance", "bybit"):
        for leg in ("spot", "perp"):
            for minute in range(30):
                start = START_NS + minute * MINUTE_NS
                gap = venue == "bybit" and leg == "perp" and minute == 12
                key = f"{venue}-{leg}-{minute}"
                records.append(
                    _record(
                        "flow_coverage",
                        key,
                        start,
                        known,
                        {
                            "venue": venue,
                            "leg": leg,
                            "start_ns": start,
                            "end_ns": start + MINUTE_NS,
                            "status": "gap" if gap else "full",
                            "procedure": "controlled-authoring",
                            "clock": "controlled-receive",
                            "basis": "event",
                        },
                    )
                )
                if gap:
                    continue
                event = start + 10_000_000_000
                maker = (minute % 3 == 0) != (leg == "perp")
                message = (
                    {
                        "e": "aggTrade",
                        "s": "BTCUSDT",
                        "a": minute + 1,
                        "f": minute * 2,
                        "l": minute * 2 + 1,
                        "p": str(100 + minute % 5),
                        "q": str(1 + minute % 3),
                        "T": event // 1_000_000,
                        "E": event // 1_000_000 + 1,
                        "m": maker,
                    }
                    if venue == "binance"
                    else {
                        "topic": "publicTrade.BTCUSDT",
                        "data": [
                            {
                                "s": "BTCUSDT",
                                "i": key,
                                "T": event // 1_000_000,
                                "S": "Sell" if maker else "Buy",
                                "p": str(101 + minute % 5),
                                "v": str(2 + minute % 2),
                                "BT": False,
                                "RPI": False,
                            }
                        ],
                    }
                )
                records.append(
                    _record(
                        "print",
                        key,
                        event,
                        known,
                        {
                            "venue": venue,
                            "leg": leg,
                            "representation": "aggTrades"
                            if venue == "binance"
                            else "trades",
                            "clock": "controlled-receive",
                            "received_ns": event + 1_000_000,
                            "evidence": "arrival_only",
                            "message": message,
                        },
                    )
                )
    return records


def populate(root: Path) -> dict:
    """Create only bounded authored QA files, with a private process umask."""
    previous = os.umask(0o077)
    try:
        return _populate(Path(root))
    finally:
        os.umask(previous)


def _populate(
    root: Path,
    *,
    position_records=_position_records,
    scenario_records=_scenario_records,
    forced_records=_forced_records,
    sensor_records=_sensor_records,
) -> dict:
    _private_root(root)
    catalog = Catalog(root)
    catalog.initialize()
    context = {
        "test_only": True,
        "evidence_class": "controlled",
        "notice": NOTICE,
        "synthetic_clocks": "Inner payload clocks are authored; envelope/catalog knowledge is actual local time",
        "default_start_ns": DEFAULT_START_NS,
        "default_valid_ns": END_NS,
        "archive": {
            "start_ns": START_NS,
            "end_ns": START_NS + 86400 * 1_000_000_000,
            "active_start_ns": START_NS,
            "active_end_ns": END_NS,
            "quiet_start_ns": END_NS,
            "quiet_end_ns": START_NS + 86400 * 1_000_000_000,
            "coverage_claim": "Six controlled products per synthetic UTC day: 30 aggregate, 60 execution, 1440 kline rows per leg; 30 active minutes followed by 1410 explicitly authored quiet minutes, not observed venue history",
        },
        "observed": {
            "start_ns": START_NS,
            "end_ns": END_NS,
            "sensor_gap_start_ns": START_NS + 12 * MINUTE_NS,
            "sensor_gap_end_ns": START_NS + 13 * MINUTE_NS,
            "coverage_claim": "Authored sensor event span only; Bybit perp has a one-minute sensor gap; venue history outside this span is unknown, not quiet",
        },
    }
    publications = []
    for revision in (0, 1):
        known = time.time_ns()
        with catalog.writer("controlled-evidence") as writer:
            facts = (
                dict(writer.current.facts)
                if writer.current
                else _archive_facts(writer, root)
            )
            packets = {"controlled-positions": position_records(known, revision)}
            if revision == 0:
                packets.update(
                    {
                        "controlled-scenarios": scenario_records(known),
                        "controlled-forced": forced_records(known),
                        "controlled-sensors": sensor_records(known),
                    }
                )
            for packet_id, records in packets.items():
                if len(records) > 512:
                    raise ValueError("authored packet exceeds QA row bound")
                buffer, meta = encode_packet(
                    packet_id,
                    records,
                    source=SOURCE,
                    evidence_class="controlled",
                    rights_reference="authored-controlled-fixture",
                    expires_ns=known + 365 * 86400 * 1_000_000_000,
                )
                if buffer.size > 1_048_576:
                    raise ValueError("authored packet exceeds QA byte bound")
                staged = root / "authored-inputs" / f"{packet_id}-{revision}.parquet"
                with staged.open("xb") as stream:
                    stream.write(memoryview(buffer))
                facts[f"evidence:{packet_id}"] = writer.put(staged, meta)
            publications.append(
                writer.publish(facts, {**context, "controlled_revision": revision + 1})
            )
    first, second = publications
    receipt = {
        "test_only": True,
        "evidence_class": "controlled",
        "notice": NOTICE,
        "root": str(root),
        "first_bundle": first.id,
        "second_bundle": second.id,
        "first_known_ns": str(first.known_ns),
        "second_known_ns": str(second.known_ns),
        "default_start_ns": str(DEFAULT_START_NS),
        "default_valid_ns": str(END_NS),
        "earlier_valid_ns": str(EARLIER_NS),
        "sensor_gap_start_ns": str(START_NS + 12 * MINUTE_NS),
        "sensor_gap_end_ns": str(START_NS + 13 * MINUTE_NS),
    }
    (root / "controlled-receipt.json").write_text(
        json.dumps(receipt, sort_keys=True, indent=2) + "\n"
    )
    return receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        required=True,
        type=Path,
        help="Absent absolute path under a private owned parent, outside Git",
    )
    args = parser.parse_args(argv)
    try:
        receipt = populate(args.root)
    except (ValueError, OSError) as error:
        parser.exit(2, f"controlled population refused: {error}\n")
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
