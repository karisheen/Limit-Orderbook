#!/usr/bin/env python3
"""TEST ONLY: authored native depth evidence, never captured market history.

Run ``python tools/pr91_native_population.py ABSENT_PRIVATE_ROOT``. The root
must be absent, under an owned private directory, and outside every worktree.
Uses verified demo metadata and the ordinary recorder/adapters without network
access. Only the private receipt contains recording identities.
"""

from __future__ import annotations

import argparse
import asyncio
from decimal import Decimal
import os
from pathlib import Path
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import pr3_native_population as native


SESSION = "pr91-native-depth-v1"
CLOCK = "pr91-native-depth-clock-v1"
DISPLAY_DELIVERY = 1672
DISPLAY_TICK = 276
WINDOW_NS = 180_000_000_000


def mid(tick: int) -> int:
    # One-dollar steps every three observations; no categorical interpolation.
    phase = tick % 72
    return 60000 + min(phase, 72 - phase) // 3 - 6


def levels(tick: int, venue: str) -> dict[tuple[str, str], str]:
    # Coinbase has full-depth updates. Hyperliquid's actual slow20 contract must
    # remain 20/side, not a fabricated deeper subscription or adapter override.
    depth = 40 if venue == "coinbase" else 20
    center = mid(tick)
    result = {}
    for side_index, (side, sign) in enumerate((("bid", -1), ("ask", 1))):
        moving_wall = 4 + (tick // 3 + side_index * 3) % 7
        outer_wall = 13 + (tick // 6 + side_index) % 4
        phase = (tick + side_index * 8) % 24
        pulse = max(0, min(phase + 1, 16 - phase, 6))
        for level in range(depth):
            # Actual missing orders recur at the outer edge; the shared encoder
            # emits explicit zero-quantity Coinbase removals, never a UI mask.
            if level >= 30 and (tick + level + side_index * 5) % 17 == 0:
                continue
            distance = level + 1
            milli = 15 + (tick * 7 + level * 13 + side_index * 17) % 65
            near = abs(distance - moving_wall)
            if near <= 1:
                milli += (3 - near) * (210 + tick % 5 * 25)
            outer = abs(distance - outer_wall)
            if outer <= 1:
                milli += (2 - outer) * pulse * 45
            # A weaker far layer is distinct from the nearby dominant wall.
            if 25 <= distance <= 27:
                milli += (4 - abs(distance - 26)) * (45 + tick % 4 * 10)
            result[side, f"{center + sign * distance}.00"] = (
                f"{Decimal(milli) / 1000:.3f}"
            )
    return result


PROFILE = native.PopulationProfile(
    session=SESSION,
    clock=CLOCK,
    stream_prefix="pr91",
    # Both explicit continuity losses and native reconnect snapshots occur
    # inside the 180-second window at D1672. Delivery cadence/count stay PR3's.
    gap_ticks=(252, 264),
    mid_price=mid,
    book_levels=levels,
    trade_at_touch=True,
    author_path=Path(__file__).resolve(),
    print_receipt=False,
)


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
    resolved = parent.resolve()
    for ancestor in (resolved, *resolved.parents):
        marker = ancestor / ".git"
        if marker.exists() or marker.is_symlink():
            raise ValueError(
                "native population output must remain outside every Git worktree"
            )
    root.mkdir(mode=0o700)


async def generate(root: Path) -> None:
    _private_root(root)
    previous = os.umask(0o077)
    try:
        await native.generate(root, profile=PROFILE)
    finally:
        os.umask(previous)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory",
        type=Path,
        metavar="ABSENT_PRIVATE_ROOT",
        help="absent absolute path under a private owned parent outside every worktree",
    )
    asyncio.run(generate(parser.parse_args(argv).directory))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
