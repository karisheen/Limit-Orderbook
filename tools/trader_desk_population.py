#!/usr/bin/env python3
"""TEST ONLY: invented auction practice, not market history or calibrated economics.

Run ``python tools/trader_desk_population.py ABSENT_PRIVATE_ROOT``; use an absent
absolute path under an owned 0700 parent outside every worktree. No network.
The private receipt's end-tick-251 cut is D1518, before gaps at ticks252/264;
native recovery follows at ticks253/265. Replay raw and normalized independently.
Five-second observations span 24 minutes, with liquid buy/sell, quiet known,
and quiet ambiguous regimes. Coinbase spot is USD-quoted; Hyperliquid perpetual
is USDT-quoted and USDC-settled (quanto). No FX conversion is supplied: native
amounts are not economically comparable. PR91's adverse control is unchanged.
"""

from __future__ import annotations

import argparse
import asyncio
from decimal import Decimal
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import pr3_native_population as native
from tools.pr91_native_population import _private_root

SESSION = "trader-desk-practice-v1"
CLOCK = "trader-desk-practice-clock-v1"
ANCHORS = (60000, 60036, 59988, 59996, 60052, 60004, 60012)
JITTER = (0, 1, -2, 0, 3, 1, -1, 2, -3, -1, 0, 2, 1)


def mid(tick: int) -> int:
    leg, step = divmod(tick, 48)
    leg = min(leg, 5)
    step = 48 if tick == native.LAST_TICK else step
    return (
        ANCHORS[leg]
        + (ANCHORS[leg + 1] - ANCHORS[leg]) * step // 48
        + JITTER[(tick * 7 + tick // 11) % len(JITTER)]
    )


def levels(tick: int, venue: str) -> dict[tuple[str, str], str]:
    center, quiet = mid(tick), tick // 48 in (2, 5, 6)
    result = {}
    for side, sign in (("bid", -1), ("ask", 1)):
        wall = 3 + (tick // 5 + (4 if sign == 1 else 0)) % 9
        for distance in range(1, (40 if venue == "coinbase" else 20) + 1):
            if distance > 28 and (tick + distance) % 13 == 0:
                continue
            milli = (12 if quiet else 55) + (tick * 7 + distance * 11) % 43
            milli += max(0, 3 - abs(distance - wall)) * (35 if quiet else 170)
            result[side, f"{center + sign * distance}.00"] = (
                f"{Decimal(milli) / 1000:.3f}"
            )
    return result


def trade_values(tick: int, venue: str, index: int) -> tuple[str, str, str]:
    leg = min(tick // 48, 5)
    dominant = "sell" if leg in (1, 4) else "buy"
    side = dominant if index < 2 else ("buy" if dominant == "sell" else "sell")
    if leg == 5 and index == 2:
        side = "unknown"  # Genuine unclassified native side, never inferred away.
    milli = (1 if leg in (2, 5) else 12) * (3 if index < 2 else 1)
    milli += (tick + index + (1 if venue == "hyperliquid" else 0)) % 3
    price = mid(tick) + (1 if side == "buy" else -1 if side == "sell" else 0)
    return f"{price}.00", f"{Decimal(milli) / 1000:.3f}", side


PROFILE = native.PopulationProfile(
    session=SESSION,
    clock=CLOCK,
    stream_prefix="trader-desk-practice",
    gap_ticks=(252, 264),
    mid_price=mid,
    book_levels=levels,
    trade_values=trade_values,
    author_path=Path(__file__).resolve(),
    print_receipt=False,
)


async def generate(root: Path) -> None:
    _private_root(root)
    previous = os.umask(0o077)
    try:
        await native.generate(root, profile=PROFILE)
    finally:
        os.umask(previous)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, metavar="ABSENT_PRIVATE_ROOT")
    asyncio.run(generate(parser.parse_args(argv).directory))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
