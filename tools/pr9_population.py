"""Author bounded TEST ONLY PR9 inventory; no external inputs or network.

Run ``python -m tools.pr9_population --root /private/parent/absent-catalog``.
The destination must be absent, outside Git, under a user-owned 0700 parent.
Catalogs, authored inputs and publication receipts remain in that private root.
PR8's default corpus is unchanged. Inner clocks are fictional simulation clocks;
knowledge revisions use the real catalog publication clock, not backdated time.
"""

from __future__ import annotations

import argparse
from decimal import Decimal
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path

from src.market_intelligence.evidence import EvidenceError
from src.market_intelligence.policy import ResourceLimit
from tools import pr8_population as pr8

# Six comparable USDT markets and two incompatible USDC markets. Native
# DEX, coin, contract, base and quote identity is never a display-symbol join.
_MARKETS = (
    ("", "BTC", "pr9-btc-usdt", "BTC", "USDT", 100, 102),
    ("", "ETH", "pr9-eth-usdt", "ETH", "USDT", 20, 22),
    ("", "SOL", "pr9-sol-usdc", "SOL", "USDC", 5, 6),
    ("synthetic", "BTC", "pr9-btc-usdc", "BTC", "USDC", 101, 103),
    ("", "AVAX", "pr9-avax-usdt", "AVAX", "USDT", 30, 32),
    ("", "LINK", "pr9-link-usdt", "LINK", "USDT", 10, 12),
    ("", "DOGE", "pr9-doge-usdt", "DOGE", "USDT", 2, 3),
    ("", "ADA", "pr9-ada-usdt", "ADA", "USDT", Decimal("1.25"), Decimal("1.5")),
)
_MEMBERS = tuple(f"pr9-protocol-{letter}" for letter in "abcdefg")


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
                    {"member_id": member, "dexes": ["", "synthetic"], "public": True},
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
                        "revision": "pr9-membership-1",
                        "state": "active",
                        "reason": "Authored fictional public-protocol-shaped inventory",
                    },
                ),
            )
        )
    exit_ns = pr8.START_NS + 20 * pr8.MINUTE_NS
    records.append(
        pr8._record(
            "membership",
            "pr9-exit",
            exit_ns,
            known,
            {
                "member_id": _MEMBERS[-1],
                "effective_from_ns": exit_ns,
                "effective_to_ns": None,
                "known_ns": exit_ns,
                "revision": "pr9-membership-2",
                "state": "exited",
                "reason": "Authored attrition, not silently missing inventory",
            },
        )
    )
    for vintage, cut in enumerate((pr8.EARLIER_NS, pr8.END_NS)):
        valid = cut - 1_000_000_000
        # Classification must inspect ALL eligible signs, including other DEXes
        # and incompatible quote units. Member d becomes Mixed at the later cut.
        sizes = (
            (2 + vintage * (1 + revision), 3, 4, 5, 2, 3, 4, Decimal("1.25")),
            (-2, -3, -4, -5, -2, -3, -4, Decimal("-0.75")),
            (1, -2, 3, -4, 1, -2, 3, Decimal("-0.25")),
            (2, 0, 0, -3 if vintage else 0, 0, 0, 0, Decimal("0.5")),
            (0,) * len(_MARKETS),  # failed, not flat
            (0,) * len(_MARKETS),  # confirmed empty
            (1,) * len(_MARKETS),  # historical inventory; later exited
        )
        for member_index, member in enumerate(_MEMBERS):
            for dex_index, dex in enumerate(("", "synthetic")):
                positions = []
                for market_index, market in enumerate(_MARKETS):
                    market_dex, coin, contract, base, _, old_price, price = market
                    size = sizes[member_index][market_index]
                    if market_dex != dex or not size:
                        continue
                    mark = price if vintage else old_price
                    threshold = (
                        max(1, mark - 8 - member_index)
                        if size > 0
                        else mark + 7 + member_index
                    )
                    positions.append(
                        {
                            "coin": coin,
                            "contract_id": contract,
                            "signed_size": str(size),
                            "base_unit": base,
                            "liquidation_px": None
                            if member_index == 2 and market_index == 2
                            else str(threshold),
                            "margin_mode": "cross" if member_index == 2 else "isolated",
                        }
                    )
                payload = {
                    "member_id": member,
                    "dex": dex,
                    "source_ns": valid,
                    "sent_ns": valid,
                    "received_ns": valid + 1_000_000,
                    "receipt_seq": vintage * 100 + member_index * 2 + dex_index + 1,
                    "status": "failed" if member_index == 4 else "ok",
                    "positions": positions,
                    "source": pr8.SOURCE,
                    "payload_sha256": hashlib.sha256(
                        json.dumps(positions, sort_keys=True).encode()
                    ).hexdigest(),
                    "mode": "standard",
                    "revision_of": None,
                }
                records.append(
                    pr8._record(
                        "account",
                        f"{member}-{dex_index}-{vintage}",
                        valid,
                        known,
                        payload,
                    )
                )
        for market_index, (
            dex,
            coin,
            contract,
            base,
            quote,
            old_price,
            price,
        ) in enumerate(_MARKETS):
            records.append(
                pr8._record(
                    "mark",
                    f"pr9-mark-{market_index}-{vintage}",
                    valid,
                    known,
                    {
                        "dex": dex,
                        "coin": coin,
                        "contract_id": contract,
                        "base_unit": base,
                        "quote_unit": quote,
                        "price": str(price if vintage else old_price),
                        "source_ns": valid,
                        "received_ns": valid + 1_000_000,
                        "source": pr8.SOURCE,
                        "version": f"pr9-mark-{vintage}",
                        "clock_domain": "venue",
                    },
                )
            )
    return records


def _scenario_records(known: int) -> list[dict]:
    # Reuse the real codec-ready isolated-linear model, schedule and clocks.
    # Two alternatives sample identical cuts, with distinct located and unknown
    # masses and reserves. The domain projector solves every economic bin.
    records = [
        record
        for record in pr8._scenario_records(known)
        if record["payload"]["scenario_id"] == "controlled-low-reserve"
    ]
    sizes_by_cut = (
        (1, 1, 3, 1, 3, 2, 3),
        (1, 2, 4, 2, 3, 1, 1),
        (1, 3, 5, 1, 1, 1, 2),
        (2, 3, 2, 1, 2, 1, 3),
        (1, 1, 4, 1, 2, 2, 4),
        (1, 2, 5, 1, 3, 1, 1),
    )
    for step, (record, sizes) in enumerate(zip(records, sizes_by_cut, strict=True)):
        p = record["payload"]
        p["scenario_id"] = "pr9-disjoint-inventory"
        p["population"] = "pr9-balanced-fictional-inventory"
        p["input_vintage"] = "pr9-authored-v1"
        p["oi_base"] = "20"
        p["lots"] = []
        for side in ("long", "short"):
            # Seven genuine lots solve into four separated price bands per side.
            # Duplicate thresholds combine native mass, never duplicate tiles.
            for index, (size, entry, reserve) in enumerate(
                zip(
                    sizes,
                    (98, 98, 100, 102, 102, 104, 104),
                    (4, 4, 12, 22, 22, 34, 34),
                    strict=True,
                )
            ):
                p["lots"].append(
                    {
                        "lot_id": f"pr9-{side}-lot-{index}",
                        "side": side,
                        "created_ns": pr8.START_NS,
                        "size_base": str(size),
                        "entry": str(entry),
                        "collateral_quote": str(size * (reserve + step)),
                        "closing_reserve_rate": "0.001",
                        "margin_mode": "isolated",
                    }
                )
            for suffix, size, entry, collateral, mode in (
                ("unknown", 19 - sum(sizes), None, None, "isolated"),
                ("unsupported", 1, "100", "10", "cross"),
            ):
                p["lots"].append(
                    {
                        "lot_id": f"pr9-{side}-{suffix}",
                        "side": side,
                        "created_ns": pr8.START_NS,
                        "size_base": str(size),
                        "entry": entry,
                        "collateral_quote": collateral,
                        "closing_reserve_rate": "0.001",
                        "margin_mode": mode,
                    }
                )
        p["grid"]["price_width"] = "2"
        p["grid"]["price_count"] = 100
        p["assumptions"] = [
            pr8.NOTICE,
            "Disjoint lots; each side totals 20 BTC. Unknown entry or collateral and cross margin stay unlocated. Reserve rate 0.001.",
            "Repeated thresholds are distinct lots. Synthetic clocks; actual catalog knowledge. Snapshots and alternatives are not additive.",
        ]
        record["key"] = f"pr9-scenario-{step}"
    alternatives = []
    for step, record in enumerate(records):
        alternative = deepcopy(record)
        p = alternative["payload"]
        p["scenario_id"] = "pr9-reserve-alternative"
        p["assumptions"] = [
            pr8.NOTICE,
            "Alternative reserve rate 0.003; three extra quote units of collateral per base. One located BTC replaces one unknown BTC per side.",
            "Each side totals 20 BTC at the same baseline times. Synthetic clocks; actual catalog knowledge. Alternatives and snapshots are not additive.",
        ]
        for lot in p["lots"]:
            size = int(lot["size_base"])
            if lot["entry"] is None:
                lot["size_base"] = str(size - 1)
            elif lot["margin_mode"] == "isolated":
                collateral_per_base = int(lot["collateral_quote"]) // size
                if lot["lot_id"].endswith("-lot-0"):
                    size += 1
                lot["size_base"] = str(size)
                lot["collateral_quote"] = str(size * (collateral_per_base + 3))
                lot["closing_reserve_rate"] = "0.003"
        alternative["key"] = f"pr9-alternative-{step}"
        alternatives.append(alternative)
    records.extend(alternatives)
    return records


def _forced_records(known: int) -> list[dict]:
    templates = pr8._forced_records(known)[:2]
    records = []
    sequence = 0
    for index, minute in enumerate((0, 2, 4, 6, 8, 10, 12, 14, 18, 22, 26, 29)):
        # Independent reports share a minute/price cell but have distinct event
        # clocks and quantities. Report-count mass therefore varies without
        # declaring transport duplicates to be independent executions.
        for repeat in range(1 + index % 3):
            sequence += 1
            valid = pr8.START_NS + minute * pr8.MINUTE_NS + (repeat + 1) * 1_000_000_000
            ms = valid // 1_000_000
            for template in templates:
                record = deepcopy(template)
                p = record["payload"]
                venue = p["venue"]
                record.update(key=f"pr9-{venue}-{sequence}", valid_ns=valid)
                p["delivery"].update(
                    session="pr9-forced",
                    sequence=sequence,
                    received_ns=valid + 2_000_000,
                    known_ns=valid + 2_000_000,
                )
                if venue == "binance":
                    p["message"]["E"] = ms + 1
                    p["message"]["o"].update(
                        S="SELL" if index % 2 == 0 else "BUY",
                        q=str(10 + index + repeat),
                        l=str(1 + repeat),
                        z=str(4 + repeat),
                        p=str(90 + index * 2),
                        ap=f"{89 + index * 2}.5",
                        T=ms,
                    )
                else:
                    p["message"]["ts"] = ms + 1
                    p["message"]["data"] = [
                        {
                            "s": "BTCUSDT",
                            "S": "Buy",
                            "v": str(2 + repeat),
                            "p": str(80 + index * 2),
                            "T": ms,
                        },
                        {
                            "s": "BTCUSDT",
                            "S": "Sell",
                            "v": str(3 + repeat),
                            "p": str(110 + index * 2),
                            "T": ms,
                        },
                    ]
                records.append(record)
    return records


def populate(root: Path) -> dict:
    """Publish two real knowledge vintages with PR8's private bounded producer."""
    previous = os.umask(0o077)
    try:
        return pr8._populate(
            Path(root),
            position_records=_position_records,
            scenario_records=_scenario_records,
            forced_records=_forced_records,
        )
    finally:
        os.umask(previous)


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
        populate(args.root)
    except EvidenceError:
        parser.exit(
            2,
            "PR9 authored evidence failed validation; no publication receipt was completed\n",
        )
    except ResourceLimit:
        parser.exit(
            2,
            "PR9 authored evidence exceeds bounded work limits; no publication receipt was completed\n",
        )
    except ValueError:
        parser.exit(
            2,
            "PR9 population refused; require an absent absolute root under a private owned parent outside Git; authoring bounds also apply\n",
        )
    except OSError:
        parser.exit(
            2,
            "PR9 private output could not be accessed or written; check private parent permissions and available storage\n",
        )
    # Do not print private paths, receipts, publication IDs or authored members.
    print(pr8.NOTICE + "; PR9 catalog and receipt written privately")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
