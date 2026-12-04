"""Author TEST ONLY PR9.1 evidence into a new private catalog, without network I/O.

Run ``python -m tools.pr91_population --root /private/parent/absent-catalog``.
The parent must be owned by the current user, mode 0700, and outside Git.
All source/valid clocks are explicitly synthetic; publication knowledge is actual.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path

from src.market_intelligence.evidence import EvidenceError
from src.market_intelligence.policy import ResourceLimit
from tools import pr8_population as pr8
from tools import pr9_population as pr9

# Native contracts, including three incompatible USDC contracts at a second DEX.
# These are fictional instruments in a controlled fixture, never market prices.
_MARKETS = (
    ("", "BTC", "pr91-btc-usdt", "USDT", "100", "3"),
    ("", "ETH", "pr91-eth-usdt", "USDT", "20", "18"),
    ("", "SOL", "pr91-sol-usdt", "USDT", "5", "75"),
    ("", "AVAX", "pr91-avax-usdt", "USDT", "30", "11"),
    ("", "LINK", "pr91-link-usdt", "USDT", "10", "90"),
    ("", "DOGE", "pr91-doge-usdt", "USDT", "2", "220"),
    ("", "ADA", "pr91-ada-usdt", "USDT", "1.25", "150"),
    ("", "ARB", "pr91-arb-usdt", "USDT", "8", "8"),
    ("", "OP", "pr91-op-usdt", "USDT", "3", "35"),
    ("", "SUI", "pr91-sui-usdt", "USDT", "4", "80"),
    ("synthetic", "BTC", "pr91-btc-usdc", "USDC", "101", "5"),
    ("", "XRP", "pr91-xrp-usdt", "USDT", "2.5", "100"),
    ("synthetic", "ETH", "pr91-eth-usdc", "USDC", "21", "6"),
    ("", "BNB", "pr91-bnb-usdt", "USDT", "150", "5"),
    ("synthetic", "SOL", "pr91-sol-usdc", "USDC", "6", "90"),
)
_MEMBERS = tuple(f"pr91-protocol-{letter}" for letter in "abcdefghijk")
_DEXES = ("", "synthetic")
_RISK_CUTS = (*range(0, 10), 11, 13, 15, 17, 19, 21, 23, 25, 27, 29)


def _active_position(member: int, market: int, vintage: int) -> int:
    """Signed eligibility, not a market-flow or member classification shortcut."""
    if member == 0:
        return int(market % 4 != 0)
    if member == 1:
        return -int(market % 3 != 0)
    if member == 2:
        return (1 if market % 2 == 0 else -1) if market % 5 else 0
    if member == 3:
        return (-1 if market % 3 == 0 else 1) if market % 4 != 1 else 0
    if member == 4:
        return int(market % 3 != 1)
    if member == 5:
        return -int(market % 4 != 2)
    if member == 6:
        return (1 if market % 3 == 1 else -1) if market % 5 != 2 else 0
    if member == 10 and vintage == 0:
        return 1 if market in (0, 2, 10) else 0
    return 0  # confirmed flat, failed, partial, or exited


def _position_records(known: int, revision: int) -> list[dict]:
    records = []
    for member in _MEMBERS:
        records.extend(
            (
                pr8._record(
                    "roster",
                    member,
                    pr8.START_NS,
                    known,
                    {"member_id": member, "dexes": list(_DEXES), "public": True},
                ),
                pr8._record(
                    "membership",
                    member,
                    pr8.START_NS,
                    known,
                    {
                        "member_id": member,
                        "effective_from_ns": pr8.START_NS,
                        "effective_to_ns": None,
                        "known_ns": pr8.START_NS,
                        "revision": "pr91-membership-1",
                        "state": "active",
                        "reason": "Fictional public-protocol-shaped controlled inventory",
                    },
                ),
            )
        )
    exit_ns = pr8.START_NS + 20 * pr8.MINUTE_NS
    records.append(
        pr8._record(
            "membership",
            "pr91-exit",
            exit_ns,
            known,
            {
                "member_id": _MEMBERS[10],
                "effective_from_ns": exit_ns,
                "effective_to_ns": None,
                "known_ns": exit_ns,
                "revision": "pr91-membership-2",
                "state": "exited",
                "reason": "Explicit historical exit, not missing or zero inventory",
            },
        )
    )
    for vintage, cutoff in enumerate((pr8.EARLIER_NS, pr8.END_NS)):
        valid = cutoff - 1_000_000_000
        for member_index, member in enumerate(_MEMBERS):
            for dex_index, dex in enumerate(_DEXES):
                if member_index == 9 and dex_index == 1:
                    continue  # genuinely missing account state: never infer an empty DEX
                positions = []
                for market_index, (
                    market_dex,
                    coin,
                    contract,
                    _,
                    price,
                    base_size,
                ) in enumerate(_MARKETS):
                    sign = _active_position(member_index, market_index, vintage)
                    if market_dex != dex or not sign:
                        continue
                    # Rotate broad sector regimes and native-size scales, retaining
                    # actual quote partitions; the catalog never computes FX.
                    regime = 3 if market_index % 2 == vintage else 1
                    multiplier = 1 + (member_index * 2 + market_index * 3) % 5
                    size = sign * int(base_size) * regime * multiplier
                    if vintage and revision and member_index == 0 and market_index == 1:
                        size += 200  # same valid snapshot; only later actual knowledge
                    threshold = (
                        str(max(Decimal(1), Decimal(price) - 4 - member_index))
                        if sign > 0
                        else str(Decimal(price) + 5 + member_index)
                    )
                    positions.append(
                        {
                            "coin": coin,
                            "contract_id": contract,
                            "signed_size": str(size),
                            "base_unit": coin,
                            "liquidation_px": None
                            if (member_index, market_index) in ((2, 2), (6, 10))
                            else threshold,
                            "margin_mode": "cross" if member_index == 3 else "isolated",
                        }
                    )
                digest = hashlib.sha256(
                    json.dumps(positions, sort_keys=True).encode()
                ).hexdigest()
                records.append(
                    pr8._record(
                        "account",
                        f"{member}-{dex_index}-{vintage}",
                        valid,
                        known,
                        {
                            "member_id": member,
                            "dex": dex,
                            "source_ns": valid,
                            "sent_ns": valid,
                            "received_ns": valid
                            + (
                                2_000_000
                                if revision and vintage and member_index == 0
                                else 1_000_000
                            ),
                            "receipt_seq": vintage * 100
                            + member_index * 2
                            + dex_index
                            + 1
                            + (1000 if revision else 0),
                            "status": "failed" if member_index == 8 else "ok",
                            "positions": positions if member_index != 8 else [],
                            "source": pr8.SOURCE,
                            "payload_sha256": digest
                            if member_index != 8
                            else hashlib.sha256(b"[]").hexdigest(),
                            "mode": "standard",
                            "revision_of": None,
                        },
                    )
                )
        for market_index, (dex, coin, contract, quote, price, _) in enumerate(_MARKETS):
            # The mark's native source time is no later than the account sample.
            # All marks share a bounded event-time skew and an actual envelope.
            marked = str(Decimal(price) * Decimal("1.05")) if vintage else price
            records.append(
                pr8._record(
                    "mark",
                    f"pr91-mark-{market_index}-{vintage}",
                    valid,
                    known,
                    {
                        "dex": dex,
                        "coin": coin,
                        "contract_id": contract,
                        "base_unit": coin,
                        "quote_unit": quote,
                        "price": marked,
                        "source_ns": valid,
                        "received_ns": valid + 1_000_000,
                        "source": pr8.SOURCE,
                        "version": f"pr91-mark-{vintage}",
                        "clock_domain": "venue",
                    },
                )
            )
    return records


def _scenario_records(known: int) -> list[dict]:
    template = pr8._scenario_records(known)[0]["payload"]
    records = []
    for alternative in ("base", "reserve"):
        for step, minute in enumerate(_RISK_CUTS):
            cut = pr8.START_NS + minute * pr8.MINUTE_NS
            p = deepcopy(template)
            p["scenario_id"] = f"pr91-{alternative}-sensitivity"
            p["population"] = "pr91-fictional-balanced-prior"
            p["input_vintage"] = "pr91-authored-v1"
            p["cutoff_ns"] = p["known_ns"] = cut
            p["mark"] = {
                "price": str(100 + step % 4),
                "event_ns": cut,
                "known_ns": cut,
                "source": pr8.SOURCE,
            }
            p["grid"] = {
                "price_origin": "0",
                "price_width": "2",
                "price_count": 120,
                "time_origin_ns": pr8.START_NS,
                "time_step_ns": pr8.MINUTE_NS,
            }
            p["oi_base"] = "40"
            p["lots"] = []
            for side in ("long", "short"):
                located = sum(1 + (index + step) % 5 for index in range(9))
                for index in range(9):
                    size = 1 + (index + step) % 5
                    if alternative == "reserve" and index == 0:
                        size += 1
                    reserve = (
                        4
                        + 5 * index
                        + step % 4
                        + (3 if alternative == "reserve" else 0)
                    )
                    p["lots"].append(
                        {
                            "lot_id": f"pr91-{side}-located-{index}",
                            "side": side,
                            "created_ns": pr8.START_NS,
                            "size_base": str(size),
                            "entry": str(100 + index % 3),
                            "collateral_quote": str(size * reserve),
                            "closing_reserve_rate": "0.003"
                            if alternative == "reserve"
                            else "0.001",
                            "margin_mode": "isolated",
                        }
                    )
                p["lots"].extend(
                    (
                        {
                            "lot_id": f"pr91-{side}-unknown",
                            "side": side,
                            "created_ns": pr8.START_NS,
                            "size_base": str(
                                40 - located - 3 - (alternative == "reserve")
                            ),
                            "entry": None,
                            "collateral_quote": None,
                            "closing_reserve_rate": "0",
                            "margin_mode": "isolated",
                        },
                        {
                            "lot_id": f"pr91-{side}-unsupported",
                            "side": side,
                            "created_ns": pr8.START_NS,
                            "size_base": "3",
                            "entry": "100",
                            "collateral_quote": "24",
                            "closing_reserve_rate": "0.001",
                            "margin_mode": "cross",
                        },
                    )
                )
            p["assumptions"] = [
                pr8.NOTICE,
                "Each side conserves 40 BTC: nine disjoint located bands, unknown entry or collateral, three unsupported cross-margin BTC. No accounts inferred.",
                "Reserve alternatives are not additive. Missing cuts are unavailable, not zero; source clocks synthetic, publication knowledge actual.",
            ]
            records.append(
                pr8._record(
                    "scenario",
                    f"pr91-{alternative}-{minute}",
                    cut,
                    known,
                    p,
                )
            )
    return records


def _sensor_records(known: int) -> list[dict]:
    records = []
    for venue in ("binance", "bybit"):
        for leg in ("spot", "perp"):
            for minute in range(30):
                start = pr8.START_NS + minute * pr8.MINUTE_NS
                gap = (venue, leg, minute) in {
                    ("bybit", "perp", 12),
                    ("binance", "spot", 19),
                }
                identity = f"pr91-{venue}-{leg}-{minute}"
                records.append(
                    pr8._record(
                        "flow_coverage",
                        identity,
                        start,
                        known,
                        {
                            "venue": venue,
                            "leg": leg,
                            "start_ns": start,
                            "end_ns": start + pr8.MINUTE_NS,
                            "status": "gap" if gap else "full",
                            "procedure": "controlled-authoring",
                            "clock": "controlled-receive",
                            "basis": "event",
                        },
                    )
                )
                if gap:
                    continue
                for tick in range(2):
                    event = start + (10 + tick * 25) * 1_000_000_000
                    maker = (
                        minute + tick + (leg == "perp") + (venue == "bybit")
                    ) % 5 in (0, 1)
                    quantity = (
                        1
                        + (
                            minute * 7
                            + tick * 3
                            + (venue == "bybit") * 4
                            + (leg == "perp") * 2
                        )
                        % 17
                    )
                    price = 96 + minute % 8 + tick + (venue == "bybit")
                    message = (
                        {
                            "e": "aggTrade",
                            "s": "BTCUSDT",
                            "a": 100 + minute * 2 + tick,
                            "f": minute * 4 + tick * 2,
                            "l": minute * 4 + tick * 2 + 1,
                            "p": str(price),
                            "q": str(quantity),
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
                                    "i": f"{identity}-{tick}",
                                    "T": event // 1_000_000,
                                    "S": "Sell" if maker else "Buy",
                                    "p": str(price),
                                    "v": str(quantity),
                                    "BT": False,
                                    "RPI": False,
                                }
                            ],
                        }
                    )
                    records.append(
                        pr8._record(
                            "print",
                            f"{identity}-{tick}",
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
    """Publish only real bounded codecs and catalog vintages under a private root."""
    previous = os.umask(0o077)
    try:
        return pr8._populate(
            Path(root),
            position_records=_position_records,
            scenario_records=_scenario_records,
            forced_records=pr9._forced_records,
            sensor_records=_sensor_records,
        )
    finally:
        os.umask(previous)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        required=True,
        type=Path,
        help="Absent absolute root under a user-owned private parent outside Git",
    )
    args = parser.parse_args(argv)
    try:
        populate(args.root)
    except (EvidenceError, ResourceLimit, ValueError, OSError) as error:
        parser.exit(2, f"PR9.1 controlled population refused: {type(error).__name__}\n")
    print(pr8.NOTICE + "; PR9.1 catalog and receipt written privately")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
