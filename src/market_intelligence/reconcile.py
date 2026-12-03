"""Bounded ordered archive reconciliation (never arrival evidence)."""

from __future__ import annotations

from collections.abc import Generator, Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, localcontext
from io import BytesIO
from pathlib import Path

import pyarrow.parquet as pq

PRODUCTS = ("aggTrades", "trades", "1m")
LEGS = ("spot", "um")
MINUTES = 1440
MAX_PARQUET_BYTES = 768 * 1024 * 1024


class InvalidStructure(ValueError):
    """A source cannot support an unambiguous day-level comparison."""


def _decimal(value: Decimal | int) -> str:
    return format(value, "f")


def _compare(
    left: Mapping[int, tuple[Decimal, Decimal]],
    right: Mapping[int, tuple[Decimal, Decimal]],
) -> dict:
    return {
        "both_present": len(left.keys() & right.keys()),
        "left_only": len(left.keys() - right.keys()),
        "right_only": len(right.keys() - left.keys()),
        "left_only_nonzero_bins": sum(
            left[k][0] != 0 or left[k][1] != 0 for k in left.keys() - right.keys()
        ),
        "right_only_nonzero_bins": sum(
            right[k][0] != 0 or right[k][1] != 0 for k in right.keys() - left.keys()
        ),
        "different_volume_bins": sum(
            left[k][0] != right[k][0] for k in left.keys() & right.keys()
        ),
        "different_buy_bins": sum(
            left[k][1] != right[k][1] for k in left.keys() & right.keys()
        ),
        "different_economic_bins": sum(
            left[k] != right[k] for k in left.keys() & right.keys()
        ),
        "left_total_base": _decimal(sum((x[0] for x in left.values()), Decimal(0))),
        "right_total_base": _decimal(sum((x[0] for x in right.values()), Decimal(0))),
        "left_buy_base": _decimal(sum((x[1] for x in left.values()), Decimal(0))),
        "right_buy_base": _decimal(sum((x[1] for x in right.values()), Decimal(0))),
    }


@dataclass(frozen=True, slots=True)
class _Trade:
    event_ns: int
    id: int
    price: Decimal
    quantity: Decimal
    buyer_maker: bool
    first_id: int
    last_id: int


def _trades(
    source: Path | BytesIO, aggregate: bool, start: int
) -> Generator[_Trade, None, None]:
    columns = ["event_ns", "id", "price", "quantity", "buyer_maker"]
    if aggregate:
        columns += ["first_id", "last_id"]
    previous_id = previous_last = -1
    with pq.ParquetFile(source, pre_buffer=False) as file:
        for batch in file.iter_batches(
            batch_size=8192, columns=columns, use_threads=False
        ):
            # Only two small projected batches are live during the merge.
            values = [column.to_pylist() for column in batch.columns]
            for row in zip(*values):
                event_ns, identity, price, quantity, maker = row[:5]
                first, last = row[5:] if aggregate else (identity, identity)
                if (
                    type(event_ns) is not int
                    or type(identity) is not int
                    or type(first) is not int
                    or type(last) is not int
                    or not isinstance(price, Decimal)
                    or not isinstance(quantity, Decimal)
                    or type(maker) is not bool
                    or not price.is_finite()
                    or not quantity.is_finite()
                    or price <= 0
                    or quantity <= 0
                    or not start <= event_ns < start + 86_400_000_000_000
                    or identity <= previous_id
                    or first < 0
                    or last < first
                ):
                    raise InvalidStructure("invalid or unordered canonical trade")
                if aggregate and first <= previous_last:
                    raise InvalidStructure("overlapping aggregate ranges")
                previous_id, previous_last = identity, last
                yield _Trade(event_ns, identity, price, quantity, maker, first, last)


def _add(
    minutes: dict[int, tuple[Decimal, Decimal]],
    minute: int,
    quantity: Decimal,
    maker: bool,
) -> None:
    volume, buy = minutes.get(minute, (Decimal(0), Decimal(0)))
    minutes[minute] = (volume + quantity, buy if maker else buy + quantity)


def _leg(
    sources: Mapping[tuple[str, str], Path | BytesIO], leg: str, start: int
) -> tuple[dict, dict[int, tuple[Decimal, Decimal]]]:
    agg: dict[int, tuple[Decimal, Decimal]] = {}
    raw: dict[int, tuple[Decimal, Decimal]] = {}
    assigned: dict[int, tuple[Decimal, Decimal]] = {}
    bars: dict[int, tuple[Decimal, Decimal]] = {}
    with pq.ParquetFile(sources[leg, "1m"], pre_buffer=False) as file:
        for batch in file.iter_batches(
            batch_size=1440,
            columns=["event_ns", "volume", "buy_volume"],
            use_threads=False,
        ):
            for event, volume, buy in zip(
                *(column.to_pylist() for column in batch.columns)
            ):
                if (
                    type(event) is not int
                    or not start <= event < start + 86_400_000_000_000
                    or (event - start) % 60_000_000_000
                    or not isinstance(volume, Decimal)
                    or not isinstance(buy, Decimal)
                    or not volume.is_finite()
                    or not buy.is_finite()
                    or not 0 <= buy <= volume
                ):
                    raise InvalidStructure("invalid canonical UTC bar")
                minute = (event - start) // 60_000_000_000
                if minute in bars:
                    raise InvalidStructure("duplicate UTC bar")
                bars[minute] = (volume, buy)
    if len(bars) != MINUTES:
        raise InvalidStructure("expected 1440 unique aligned UTC bars")
    agg_n = raw_n = missing = bad_groups = gapped = crossed = 0
    unassigned = unmatched_price_side = moved_rows = 0
    moved_volume = crossed_volume = Decimal(0)
    min_lag: int | None = None
    max_lag: int | None = None
    first_agg: int | None = None
    last_agg: int | None = None
    first_raw: int | None = None
    last_raw: int | None = None

    def account_raw(trade: _Trade) -> int:
        nonlocal raw_n, first_raw, last_raw
        raw_n += 1
        if first_raw is None:
            first_raw = trade.id
        last_raw = trade.id
        minute = (trade.event_ns - start) // 60_000_000_000
        _add(raw, minute, trade.quantity, trade.buyer_maker)
        return minute

    with (
        closing(_trades(sources[leg, "aggTrades"], True, start)) as aggregates,
        closing(_trades(sources[leg, "trades"], False, start)) as members,
    ):
        member = next(members, None)
        for group in aggregates:
            agg_n += 1
            if first_agg is None:
                first_agg = group.id
            last_agg = group.id
            minute = (group.event_ns - start) // 60_000_000_000
            _add(agg, minute, group.quantity, group.buyer_maker)
            while member is not None and member.id < group.first_id:
                account_raw(member)
                unassigned += 1
                member = next(members, None)
            count = bad = 0
            quantity = Decimal(0)
            member_minutes: set[int] = set()
            while member is not None and member.id <= group.last_id:
                raw_minute = account_raw(member)
                member_minutes.add(raw_minute)
                count += 1
                quantity += member.quantity
                bad += (
                    member.price != group.price
                    or member.buyer_maker != group.buyer_maker
                )
                _add(assigned, minute, member.quantity, member.buyer_maker)
                if raw_minute != minute:
                    moved_rows += 1
                    moved_volume += member.quantity
                lag = group.event_ns - member.event_ns
                min_lag = lag if min_lag is None else min(min_lag, lag)
                max_lag = lag if max_lag is None else max(max_lag, lag)
                member = next(members, None)
            missing += count == 0
            bad_groups += count == 0 or quantity != group.quantity or bad != 0
            gapped += count > 0 and count != group.last_id - group.first_id + 1
            unmatched_price_side += bad
            if len(member_minutes) > 1:
                crossed += 1
                crossed_volume += group.quantity
        while member is not None:
            account_raw(member)
            unassigned += 1
            member = next(members, None)
    agg_bars, raw_bars, retimed_agg = (
        _compare(agg, bars),
        _compare(raw, bars),
        _compare(assigned, agg),
    )
    qualified = not (
        missing
        or bad_groups
        or unassigned
        or unmatched_price_side
        or any(
            comparison[field]
            for comparison in (raw_bars, retimed_agg)
            for field in (
                "different_economic_bins",
                "left_only_nonzero_bins",
                "right_only_nonzero_bins",
            )
        )
    )
    return {
        "economic_coverage": "qualified" if qualified else "mismatch",
        "aggregate_rows": agg_n,
        "raw_rows": raw_n,
        "bar_rows": len(bars),
        "aggregate_id_span": {
            "first": str(first_agg) if first_agg is not None else None,
            "last": str(last_agg) if last_agg is not None else None,
        },
        "raw_id_span": {
            "first": str(first_raw) if first_raw is not None else None,
            "last": str(last_raw) if last_raw is not None else None,
        },
        "repeated_raw_ids": 0,
        "groups_missing_raw": missing,
        "groups_economic_mismatch": bad_groups,
        "groups_count_different_from_id_span": gapped,
        "groups_crossing_raw_minutes": crossed,
        "crossed_group_base": _decimal(crossed_volume),
        "unassigned_raw_rows": unassigned,
        "price_or_side_mismatched_raw_rows": unmatched_price_side,
        "members_moved_by_aggregate_clock": moved_rows,
        "moved_base": _decimal(moved_volume),
        "min_aggregate_minus_member_ns": str(min_lag) if min_lag is not None else None,
        "max_aggregate_minus_member_ns": str(max_lag) if max_lag is not None else None,
        "aggregate_vs_bars": agg_bars,
        "raw_native_time_vs_bars": raw_bars,
        "assigned_on_aggregate_time_vs_aggregates": retimed_agg,
        "observed_aggregate_minutes": len(agg),
        "observed_raw_minutes": len(raw),
    }, agg


def reconcile_day(
    day: str,
    parquet: Mapping[tuple[str, str], Path | BytesIO],
    *,
    metadata: Mapping[tuple[str, str], dict] | None = None,
) -> dict:
    """Merge validated ordered canonical products without tables, sorts or spill.

    Working storage is two projected 8192-row batches and UTC-minute totals.
    Unordered inputs fail closed; ID spans never substitute for actual members.
    """
    if set(parquet) != {(leg, product) for leg in LEGS for product in PRODUCTS}:
        raise InvalidStructure("exactly six distinct leg/product inputs required")
    try:
        selected = date.fromisoformat(day)
        if selected.isoformat() != day:
            raise ValueError("noncanonical date")
    except ValueError as exc:
        raise InvalidStructure("expected ISO UTC day") from exc
    start = (
        int(
            datetime(
                selected.year, selected.month, selected.day, tzinfo=timezone.utc
            ).timestamp()
        )
        * 1_000_000_000
    )
    if (
        sum(
            x.getbuffer().nbytes if isinstance(x, BytesIO) else x.stat().st_size
            for x in parquet.values()
        )
        > MAX_PARQUET_BYTES
    ):
        raise InvalidStructure("six-product Parquet memory budget exceeded")
    with localcontext() as context:
        # Canonical decimal(38) sums plus signed arithmetic remain exact.
        context.prec = 50
        reports: dict[str, dict] = {}
        minute_sets: dict[str, dict[int, tuple[Decimal, Decimal]]] = {}
        for leg in LEGS:
            reports[leg], minute_sets[leg] = _leg(parquet, leg, start)
        paired: dict = {"status": "withheld_economic_coverage"}
        if all(reports[leg]["economic_coverage"] == "qualified" for leg in LEGS):
            spot, um = minute_sets["spot"], minute_sets["um"]
            common = spot.keys() & um.keys()
            comparable = {m for m in common if spot[m][0] > 0 and um[m][0] > 0}
            increments = [
                (2 * spot[m][1] - spot[m][0], 2 * um[m][1] - um[m][0])
                for m in comparable
            ]
            paired = {
                "status": "descriptive_only",
                "common_present_bins": len(common),
                "expected_utc_bins": MINUTES,
                "comparable_nonzero_volume_bins": len(comparable),
                "opposite_signed_increment_bins": sum(
                    (s < 0 < u) or (u < 0 < s) for s, u in increments
                ),
                "zero_increment_on_either_leg_bins": sum(
                    s == 0 or u == 0 for s, u in increments
                ),
                "spot_base_on_comparable_bins": _decimal(
                    sum((spot[m][0] for m in comparable), Decimal(0))
                ),
                "um_base_on_comparable_bins": _decimal(
                    sum((um[m][0] for m in comparable), Decimal(0))
                ),
                "spot_signed_base_on_comparable_bins": _decimal(
                    sum((s for s, _ in increments), Decimal(0))
                ),
                "um_signed_base_on_comparable_bins": _decimal(
                    sum((u for _, u in increments), Decimal(0))
                ),
                "denominator": "comparable_nonzero_volume_bins; zero increments are not opposite",
            }
    return {
        "status": "completed",
        "day_utc": day,
        "clock": "archive event_ns UTC; bars open UTC minute; no receive/arrival/knowledge time",
        "source": "independent same-publisher spot and USD-M historical archive products; not market completeness",
        "units": {"price": "USDT/BTC", "quantity": "BTC", "time": "nanoseconds UTC"},
        "coverage_treatment": "empty aggregate/raw minutes remain absent; zero-volume bars are observed zeros; no interpolation",
        "expected_bins": MINUTES,
        "input_metadata": {
            f"{leg}/{product}": {
                field: str(value)
                if field in ("start_ns", "end_ns") and value is not None
                else value
                for field, value in (metadata or {}).get((leg, product), {}).items()
                if field
                in (
                    "source_sha256",
                    "checksum_sha256",
                    "rows",
                    "start_ns",
                    "end_ns",
                    "period",
                    "product",
                    "leg",
                )
            }
            for leg in LEGS
            for product in PRODUCTS
        },
        "legs": reports,
        "paired": paired,
    }
