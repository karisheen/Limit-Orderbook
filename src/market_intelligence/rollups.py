"""Immutable daily archive summaries, built offline; never market-completeness proof.

The qualified codec's ordered typed digest is reused, not approximated by a new
row hash. Streaming fixed-width Arrow batches do not load a year or spill to disk.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .archive import ArchiveSpec, _Digest, _schema


DAY_NS = 86_400_000_000_000
MINUTE_NS = 60_000_000_000
ROLLUP_VERSION = "archive-rollup-v1"
_EPOCH = date(1970, 1, 1)
_BATCH_ROWS = 8192
_MAX_PARENT_BYTES = 64 * 1024**3
_MAX_ROLLUP_BYTES = 8 * 1024 * 1024
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_AMOUNTS = (
    "native_buy",
    "native_sell",
    "native_unknown",
    "quote_buy",
    "quote_sell",
    "quote_unknown",
)
_SCHEMA = pa.schema(
    [
        pa.field("grain", pa.string(), nullable=False),
        pa.field("start_ns", pa.int64(), nullable=False),
        pa.field("end_ns", pa.int64(), nullable=False),
        pa.field("native_rows", pa.int64(), nullable=False),
        pa.field("observed_minutes", pa.int64(), nullable=False),
        *[
            pa.field(name, pa.decimal128(38, 8 if name.startswith("native_") else 16))
            for name in _AMOUNTS
        ],
        pa.field("day_logical_sha256", pa.string(), nullable=False),
    ]
)


@dataclass
class _DayState:
    start_ns: int
    end_ns: int
    digest: _Digest
    native_rows: int = 0
    observed_minutes: int = 0
    last_minute: int | None = None
    first_event_ns: int | None = None
    last_event_ns: int | None = None
    amounts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_AMOUNTS, 0))


class RollupError(ValueError):
    """Unqualified, changed, inconsistent or over-budget archive/rollup."""


def _require(condition, message):
    if not condition:
        raise RollupError(message)


def _hash(handle, limit, check):
    handle.seek(0)
    digest = hashlib.sha256()
    size = 0
    while True:
        check()
        block = handle.read(1024 * 1024)
        if not block:
            break
        size += len(block)
        _require(size <= limit, "file byte budget exceeded")
        digest.update(block)
    handle.seek(0)
    return digest.hexdigest(), size


def _units(value, scale: int) -> int:
    """Decimal conversion independent of the ambient decimal context."""
    number = Decimal(value)
    _require(number.is_finite(), "nonfinite decimal")
    sign, digits, exponent = number.as_tuple()
    if not isinstance(exponent, int):
        raise RollupError("nonfinite decimal")
    _require(
        len(digits) <= 76 and -76 <= exponent <= 76, "decimal representation budget"
    )
    coefficient = 0
    for digit in digits:
        coefficient = coefficient * 10 + digit
    shift = exponent + scale
    if shift >= 0:
        coefficient *= 10**shift
    else:
        coefficient, remainder = divmod(coefficient, 10**-shift)
        _require(remainder == 0, "decimal scale mismatch")
    return -coefficient if sign else coefficient


def _decimal(value, scale):
    sign = "-" if value < 0 else ""
    whole, fraction = divmod(abs(value), 10**scale)
    return Decimal(f"{sign}{whole}.{fraction:0{scale}d}")


def _add(mapping: dict[str, int], name: str, value: int) -> None:
    total = mapping.get(name, 0) + value
    _require(abs(total) < 10**38, "exact decimal(38) sum overflow")
    mapping[name] = total


def _sum(array):
    value = pc.sum(pc.cast(array, pa.decimal256(76, array.type.scale))).as_py()
    return 0 if value is None else _units(value, array.type.scale)


def _columns(batch):
    return {name: batch.column(index) for index, name in enumerate(batch.schema.names)}


def _daily_amounts(batch, product):
    columns = _columns(batch)
    if product == "1m":
        buy, volume = _sum(columns["buy_volume"]), _sum(columns["volume"])
        quote_buy, quote_volume = (
            _sum(columns["buy_quote_volume"]),
            _sum(columns["quote_volume"]),
        )
        _require(
            0 <= buy <= volume and 0 <= quote_buy <= quote_volume,
            "invalid kline taker volume",
        )
        return buy, volume - buy, 0, quote_buy, quote_volume - quote_buy, 0
    maker = columns["buyer_maker"]
    buy = pc.invert(maker)
    quantity, notional = columns["quantity"], columns["notional"]
    _require(
        pc.all(pc.equal(pc.multiply(columns["price"], quantity), notional)).as_py()
        is True,
        "typed trade notional mismatch",
    )
    return (
        _sum(pc.filter(quantity, buy)),
        _sum(pc.filter(quantity, maker)),
        0,
        _sum(pc.filter(notional, buy)),
        _sum(pc.filter(notional, maker)),
        0,
    )


def _validate_parent(meta):
    _require(isinstance(meta, dict), "parent metadata required")
    spec = ArchiveSpec(meta.get("leg"), meta.get("product"), meta.get("period"))
    _require(
        meta.get("schema_version") == "binance-vision-btcusdt-v2"
        and meta.get("source") == "binance-vision"
        and meta.get("symbol") == "BTCUSDT"
        and meta.get("crc_verified") is True
        and meta.get("full_readback") is True
        and meta.get("proof_sha256") == meta.get("readback_sha256"),
        "qualified codec parent required",
    )
    for name in (
        "parquet_sha256",
        "source_sha256",
        "checksum_sha256",
        "logical_sha256",
        "proof_sha256",
    ):
        _require(
            isinstance(meta.get(name), str) and _HASH.fullmatch(meta[name]),
            "parent hash required",
        )
    _require(
        meta.get("start_ns") == spec.start_ns and meta.get("end_ns") == spec.end_ns,
        "parent period boundaries mismatch",
    )
    _require(
        type(meta.get("rows")) is int and 0 < meta["rows"] <= 2**63 - 1,
        "parent row count outside int64",
    )
    _require(
        isinstance(meta.get("sums"), dict) and isinstance(meta.get("days"), dict),
        "parent semantic metadata required",
    )
    return spec


def _minute_amounts(
    batch: pa.RecordBatch, product: str, minutes: dict[int, dict[str, int]]
) -> None:
    """Vectorized grouping; only bounded minute aggregates cross into Python."""
    columns = _columns(batch)
    minute_index = pc.divide(columns["event_ns"], pa.scalar(MINUTE_NS, pa.int64()))
    if product == "1m":
        # At most one qualified native kline per minute; no Decimal subtraction
        # under the caller's context and no expanded raw trades.
        buy = pc.cast(columns["buy_volume"], pa.decimal128(38, 8))
        quote_buy = pc.cast(columns["buy_quote_volume"], pa.decimal128(38, 16))
        sell = pc.cast(
            pc.subtract(
                pc.cast(columns["volume"], pa.decimal256(38, 8)),
                pc.cast(buy, pa.decimal256(38, 8)),
            ),
            pa.decimal128(38, 8),
        )
        quote_sell = pc.cast(
            pc.subtract(
                pc.cast(columns["quote_volume"], pa.decimal256(38, 16)),
                pc.cast(quote_buy, pa.decimal256(38, 16)),
            ),
            pa.decimal128(38, 16),
        )
    else:
        maker = columns["buyer_maker"]
        quantity = pc.cast(columns["quantity"], pa.decimal128(38, 8))
        notional = pc.cast(columns["notional"], pa.decimal128(38, 16))
        buy = pc.if_else(maker, pa.scalar(0, quantity.type), quantity)
        sell = pc.if_else(maker, quantity, pa.scalar(0, quantity.type))
        quote_buy = pc.if_else(maker, pa.scalar(0, notional.type), notional)
        quote_sell = pc.if_else(maker, notional, pa.scalar(0, notional.type))
    table = pa.table(
        {
            "minute": minute_index,
            "native_buy": buy,
            "native_sell": sell,
            "quote_buy": quote_buy,
            "quote_sell": quote_sell,
        }
    )
    grouped = table.group_by("minute", use_threads=False).aggregate(
        [
            ("minute", "count"),
            ("native_buy", "sum"),
            ("native_sell", "sum"),
            ("quote_buy", "sum"),
            ("quote_sell", "sum"),
        ]
    )
    for row in grouped.to_pylist():
        target = minutes.get(row["minute"])
        if target is None:
            target = {"native_rows": 0, **dict.fromkeys(_AMOUNTS, 0)}
            minutes[row["minute"]] = target
        target["native_rows"] += row["minute_count"]
        for name in ("native_buy", "native_sell", "quote_buy", "quote_sell"):
            _add(
                target,
                name,
                _units(row[name + "_sum"], 8 if name.startswith("native_") else 16),
            )


def _minute_table(
    day: _DayState, minutes: dict[int, dict[str, int]], schema: pa.Schema
) -> pa.Table:
    """Expand only Arrow columns; missing minutes never become Python row dicts."""
    count = (day.end_ns - day.start_ns) // MINUTE_NS
    minute_indices = pa.array(
        range(day.start_ns // MINUTE_NS, day.end_ns // MINUTE_NS), type=pa.int64()
    )
    indices = pc.index_in(
        minute_indices, value_set=pa.array(minutes.keys(), type=pa.int64())
    )
    starts = pc.multiply(minute_indices, pa.scalar(MINUTE_NS, pa.int64()))
    columns = [
        pa.repeat("minute", count),
        starts,
        pc.add(starts, pa.scalar(MINUTE_NS, pa.int64())),
        pc.fill_null(
            pc.take(
                pa.array(
                    [value["native_rows"] for value in minutes.values()],
                    type=pa.int64(),
                ),
                indices,
            ),
            0,
        ),
        pc.cast(pc.is_valid(indices), pa.int64()),
    ]
    for name in _AMOUNTS:
        amount_type = schema.field(name).type
        values = pa.array(
            [_decimal(value[name], amount_type.scale) for value in minutes.values()],
            type=amount_type,
        )
        columns.append(pc.take(values, indices))
    columns.append(pa.repeat(day.digest.hexdigest(), count))
    return pa.Table.from_arrays(columns, schema=schema)


def build_rollup(
    parent_path: Path, parent_meta: dict, destination: Path, check
) -> dict:
    """Verify and stream a qualified daily/monthly parent into a minute/day fact.

    Caller publishes the returned metadata and file under its ``key``. Parent
    SHA is the exact Parquet object's hash, distinct from source ZIP and logical
    day hashes. ``file_complete`` never means full economic/market coverage.
    """
    check()
    spec = _validate_parent(parent_meta)
    _require(
        isinstance(parent_path, Path) and isinstance(destination, Path),
        "Path inputs required",
    )
    _require(
        not destination.exists() and not destination.is_symlink(),
        "destination already exists",
    )
    expected_schema = _schema(spec, {})
    fixed_schema = pa.schema(
        [
            field
            for field in expected_schema
            if field.name not in ("source_row", "source_values")
        ]
    )
    days: dict[str, _DayState] = {}
    minutes: dict[int, dict[str, int]] = {}
    for start in range(spec.start_ns, spec.end_ns, DAY_NS):
        label = (_EPOCH + timedelta(days=start // DAY_NS)).isoformat()
        days[label] = _DayState(start, start + DAY_NS, _Digest(fixed_schema))
    _require(set(parent_meta["days"]) == set(days), "parent day register mismatch")
    logical = _Digest(fixed_schema)
    sums: dict[str, int] = {}
    rows = 0
    previous_event = None
    with parent_path.open("rb") as source:
        size = os.fstat(source.fileno()).st_size
        _require(
            0 < size <= _MAX_PARENT_BYTES and size == parent_meta.get("parquet_bytes"),
            "parent Parquet size or byte budget mismatch",
        )
        parent_hash, parent_bytes = _hash(source, _MAX_PARENT_BYTES, check)
        _require(
            (parent_hash, parent_bytes)
            == (parent_meta["parquet_sha256"], parent_meta.get("parquet_bytes")),
            "parent Parquet hash or size mismatch",
        )
        with pq.ParquetFile(
            source,
            pre_buffer=False,
            page_checksum_verification=True,
            thrift_string_size_limit=8 * 1024**2,
            thrift_container_size_limit=1_000_000,
        ) as parquet:
            _require(
                parquet.schema_arrow.equals(expected_schema, check_metadata=False),
                "parent schema mismatch",
            )
            embedded = json.loads(
                (parquet.schema_arrow.metadata or {}).get(b"archive", b"{}")
            )
            _require(
                all(
                    embedded.get(name) == parent_meta.get(name)
                    for name in (
                        "schema_version",
                        "leg",
                        "product",
                        "period",
                        "source_sha256",
                        "checksum_sha256",
                    )
                ),
                "parent embedded provenance mismatch",
            )
            _require(
                parquet.metadata.num_rows == parent_meta["rows"]
                and parquet.num_row_groups == parent_meta.get("row_groups"),
                "parent row count mismatch",
            )
            for group in range(parquet.num_row_groups):
                check()
                info = parquet.metadata.row_group(group)
                _require(
                    info.num_rows <= 65_536 and info.total_byte_size <= 128 * 1024**2,
                    "parent row-group budget exceeded",
                )
                for batch in parquet.iter_batches(
                    batch_size=_BATCH_ROWS,
                    row_groups=[group],
                    columns=fixed_schema.names,
                    use_threads=False,
                ):
                    check()
                    logical.update(batch)
                    columns = _columns(batch)
                    events = columns["event_ns"]
                    first, last = events[0].as_py(), events[-1].as_py()
                    _require(
                        spec.start_ns <= first <= last < spec.end_ns
                        and (previous_event is None or previous_event <= first)
                        and pc.all(
                            pc.greater_equal(
                                events.slice(1), events.slice(0, len(events) - 1)
                            )
                        ).as_py()
                        is not False,
                        "parent event ordering or boundary mismatch",
                    )
                    previous_event = last
                    for field in fixed_schema:
                        if pa.types.is_decimal(field.type):
                            _add(sums, field.name, _sum(columns[field.name]))
                    _minute_amounts(batch, spec.product, minutes)
                    for day_number in range(first // DAY_NS, last // DAY_NS + 1):
                        left = (
                            0
                            if day_number == first // DAY_NS
                            else pc.sum(
                                pc.cast(
                                    pc.less(events, day_number * DAY_NS), pa.int64()
                                )
                            ).as_py()
                        )
                        right = (
                            len(events)
                            if day_number == last // DAY_NS
                            else pc.sum(
                                pc.cast(
                                    pc.less(events, (day_number + 1) * DAY_NS),
                                    pa.int64(),
                                )
                            ).as_py()
                        )
                        if left == right:
                            continue
                        part = batch.slice(left, right - left)
                        day = days[(_EPOCH + timedelta(days=day_number)).isoformat()]
                        part_events = part.column(
                            part.schema.get_field_index("event_ns")
                        )
                        minute_indices = pc.divide(
                            part_events, pa.scalar(MINUTE_NS, pa.int64())
                        )
                        transitions = (
                            pc.sum(
                                pc.cast(
                                    pc.not_equal(
                                        minute_indices.slice(1),
                                        minute_indices.slice(
                                            0, len(minute_indices) - 1
                                        ),
                                    ),
                                    pa.int64(),
                                )
                            ).as_py()
                            or 0
                        )
                        day.observed_minutes += transitions + int(
                            day.last_minute != minute_indices[0].as_py()
                        )
                        day.last_minute = minute_indices[-1].as_py()
                        if day.first_event_ns is None:
                            day.first_event_ns = part_events[0].as_py()
                        day.last_event_ns = part_events[-1].as_py()
                        day.native_rows += part.num_rows
                        day.digest.update(part)
                        for name, value in zip(
                            _AMOUNTS, _daily_amounts(part, spec.product)
                        ):
                            _add(day.amounts, name, value)
                    rows += batch.num_rows
        _require(
            _hash(source, _MAX_PARENT_BYTES, check) == (parent_hash, parent_bytes),
            "parent changed during rollup",
        )
    _require(
        rows == parent_meta["rows"]
        and logical.hexdigest() == parent_meta["logical_sha256"],
        "parent logical digest mismatch",
    )
    _require(set(sums) == set(parent_meta["sums"]), "parent sum register mismatch")
    for name, value in sums.items():
        _require(
            value
            == _units(parent_meta["sums"][name], fixed_schema.field(name).type.scale),
            "parent logical sum mismatch",
        )
    output_rows = []
    minutes_by_day: dict[int, dict[int, dict[str, int]]] = {}
    for index, amounts in minutes.items():
        day_minutes = minutes_by_day.get(index // 1440)
        if day_minutes is None:
            day_minutes = {}
            minutes_by_day[index // 1440] = day_minutes
        day_minutes[index] = amounts
    del minutes
    for label, day in days.items():
        minute_values = minutes_by_day.get(day.start_ns // DAY_NS, {}).values()
        _require(
            sum(value["native_rows"] for value in minute_values) == day.native_rows
            and len(minute_values) == day.observed_minutes
            and all(
                sum(value[name] for value in minute_values) == day.amounts[name]
                for name in _AMOUNTS
            ),
            "minute/day conservation mismatch",
        )
        check()
        original = parent_meta["days"][label]
        digest = day.digest.hexdigest()
        _require(
            original.get("rows") == day.native_rows
            and original.get("logical_sha256") == digest
            and original.get("first_event_ns") == day.first_event_ns
            and original.get("last_event_ns") == day.last_event_ns,
            "parent semantic day mismatch",
        )
        output_rows.append(
            {
                "grain": "day",
                "start_ns": day.start_ns,
                "end_ns": day.end_ns,
                "native_rows": day.native_rows,
                "observed_minutes": day.observed_minutes,
                **{
                    name: _decimal(
                        day.amounts[name], 8 if name.startswith("native_") else 16
                    )
                    if day.native_rows
                    else None
                    for name in _AMOUNTS
                },
                "day_logical_sha256": digest,
            }
        )
    metadata = {
        "schema_version": ROLLUP_VERSION,
        "key": f"rollup:{spec.leg}:{spec.product}:{spec.period}",
        "source": "binance-vision",
        "symbol": "BTCUSDT",
        "leg": spec.leg,
        "product": spec.product,
        "period": spec.period,
        "start_ns": spec.start_ns,
        "end_ns": spec.end_ns,
        "parent_sha256": parent_hash,
        "source_sha256": parent_meta["source_sha256"],
        "checksum_sha256": parent_meta["checksum_sha256"],
        "parent_logical_sha256": logical.hexdigest(),
        "parent_rows": rows,
        "rows": len(output_rows) * 1441,
        "daily_rows": len(output_rows),
        "minute_rows": len(output_rows) * 1440,
        "grains": ["day", "minute"],
        "file_complete": True,
        "full_market_coverage": False,
        "coverage_claim": "validated rows only; empty days and archive seams are not proven complete",
        "units": {"native": "BTC", "quote": "USDT", "time": "ns"},
        "days": {
            label: {
                "rows": day.native_rows,
                "logical_sha256": day.digest.hexdigest(),
            }
            for label, day in days.items()
        },
    }
    schema = _SCHEMA.with_metadata(
        {b"rollup": json.dumps(metadata, sort_keys=True).encode("ascii")}
    )
    day_table = pa.Table.from_pylist(output_rows, schema=schema)
    created = False
    try:
        with os.fdopen(
            os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
        ) as stream:
            created = True
            with pq.ParquetWriter(
                stream,
                schema,
                compression="zstd",
                use_dictionary=False,
                write_page_checksum=True,
            ) as writer:
                writer.write_table(day_table, row_group_size=31)
                for day in days.values():
                    check()
                    writer.write_table(
                        _minute_table(
                            day, minutes_by_day.get(day.start_ns // DAY_NS, {}), schema
                        ),
                        row_group_size=1440,
                    )
        check()
        with destination.open("rb") as stream:
            sha, size = _hash(stream, _MAX_ROLLUP_BYTES, check)
        # Read each physical group once and compare every typed cell, including
        # missing bins. Reopening/scanning the entire companion per source day
        # needlessly rebuilt all 1440 minute dictionaries twice.
        with pq.ParquetFile(
            destination,
            pre_buffer=False,
            page_checksum_verification=True,
            thrift_string_size_limit=128 * 1024,
            thrift_container_size_limit=8192,
        ) as parquet:
            _require(
                parquet.schema_arrow.equals(schema, check_metadata=True)
                and parquet.metadata.num_rows == metadata["rows"]
                and parquet.num_row_groups == len(days) + 1
                and parquet.read_row_group(0, use_threads=False).equals(day_table),
                "rollup readback mismatch",
            )
            for group, day in enumerate(days.values(), 1):
                check()
                expected = _minute_table(
                    day, minutes_by_day.get(day.start_ns // DAY_NS, {}), schema
                )
                _require(
                    parquet.read_row_group(group, use_threads=False).equals(expected),
                    "minute rollup readback mismatch",
                )
    except BaseException:
        if created:
            destination.unlink(missing_ok=True)
        raise
    return {**metadata, "parquet_sha256": sha, "parquet_bytes": size}


def scan_rollup(path, *, start_ns, end_ns, check, grain="day") -> list[dict]:
    """Read complete UTC minute/day bins; caller verifies catalog bytes first.

    Null amounts on empty bins mean missing observations, not known zero.
    File completeness and observed counts never certify complete market data.
    Row groups separate daily summaries from each source day's minute bins.
    """
    check()
    _require(
        type(start_ns) is int and type(end_ns) is int and 0 <= start_ns < end_ns,
        "invalid rollup time window",
    )
    _require(grain in ("day", "minute"), "invalid rollup grain")
    width = DAY_NS if grain == "day" else MINUTE_NS
    _require(
        Path(path).stat().st_size <= _MAX_ROLLUP_BYTES, "rollup byte budget exceeded"
    )
    with pq.ParquetFile(
        path,
        pre_buffer=False,
        page_checksum_verification=True,
        thrift_string_size_limit=128 * 1024,
        thrift_container_size_limit=8192,
    ) as parquet:
        _require(
            parquet.schema_arrow.equals(_SCHEMA, check_metadata=False)
            and 1441 <= parquet.metadata.num_rows <= 31 * 1441
            and 2 <= parquet.num_row_groups <= 32,
            "rollup schema or row budget mismatch",
        )
        meta = json.loads((parquet.schema_arrow.metadata or {}).get(b"rollup", b"{}"))
        _require(
            meta.get("schema_version") == ROLLUP_VERSION
            and meta.get("file_complete") is True
            and meta.get("full_market_coverage") is False,
            "rollup provenance missing",
        )
        spec = ArchiveSpec(meta.get("leg"), meta.get("product"), meta.get("period"))
        day_count = (spec.end_ns - spec.start_ns) // DAY_NS
        _require(
            meta.get("start_ns") == spec.start_ns
            and meta.get("end_ns") == spec.end_ns
            and meta.get("rows") == day_count * 1441
            and meta.get("daily_rows") == day_count
            and meta.get("minute_rows") == day_count * 1440
            and meta.get("grains") == ["day", "minute"]
            and meta["rows"] == parquet.metadata.num_rows
            and parquet.num_row_groups == day_count + 1,
            "rollup source period mismatch",
        )
        for name in (
            "parent_sha256",
            "source_sha256",
            "checksum_sha256",
            "parent_logical_sha256",
        ):
            _require(
                isinstance(meta.get(name), str) and _HASH.fullmatch(meta[name]),
                "rollup hash missing",
            )
        result = []
        for group in range(parquet.num_row_groups):
            check()
            info = parquet.metadata.row_group(group)
            group_grain = "day" if group == 0 else "minute"
            group_start = (
                spec.start_ns if group == 0 else spec.start_ns + (group - 1) * DAY_NS
            )
            group_end = spec.end_ns if group == 0 else group_start + DAY_NS
            stats = info.column(0).statistics
            _require(
                info.num_rows == (day_count if group == 0 else 1440)
                and info.total_byte_size <= 1024 * 1024
                and stats is not None
                and stats.has_min_max
                and stats.min == stats.max == group_grain,
                "rollup row-group bounds mismatch",
            )
            if group_grain != grain or group_start >= end_ns or group_end <= start_ns:
                continue
            expected_start = group_start
            for batch in parquet.iter_batches(
                batch_size=1440, row_groups=[group], use_threads=False
            ):
                check()
                columns = _columns(batch)
                starts = pa.array(
                    range(
                        expected_start, expected_start + batch.num_rows * width, width
                    ),
                    type=pa.int64(),
                )
                _require(
                    columns["grain"].equals(pa.repeat(grain, batch.num_rows))
                    and columns["start_ns"].equals(starts)
                    and columns["end_ns"].equals(pc.add(starts, pa.scalar(width))),
                    "rollup bin boundary mismatch",
                )
                expected_start += batch.num_rows * width
                native_rows = columns["native_rows"]
                observed_minutes = columns["observed_minutes"]
                _require(
                    native_rows.null_count == observed_minutes.null_count == 0
                    and pc.all(pc.greater_equal(native_rows, 0)).as_py()
                    and pc.all(pc.greater_equal(observed_minutes, 0)).as_py()
                    and pc.all(
                        pc.less_equal(observed_minutes, width // MINUTE_NS)
                    ).as_py()
                    and pc.all(pc.less_equal(observed_minutes, native_rows)).as_py(),
                    "rollup observation counts invalid",
                )
                observed = pc.greater(native_rows, 0)
                _require(
                    observed.equals(pc.greater(observed_minutes, 0)),
                    "rollup observation state mismatch",
                )
                _require(
                    all(
                        pc.all(
                            pc.if_else(
                                observed,
                                pc.fill_null(pc.greater_equal(columns[name], 0), False),
                                pc.is_null(columns[name]),
                            )
                        ).as_py()
                        for name in _AMOUNTS
                    ),
                    "rollup amount state mismatch",
                )
                # A minute group has one provenance value, not 1440 Python
                # date/hash checks. Daily groups have at most 31 source days.
                day_starts = (
                    range(
                        expected_start - batch.num_rows * width, expected_start, width
                    )
                    if grain == "day"
                    else (group_start,)
                )
                source_days = [
                    meta.get("days", {}).get(
                        (_EPOCH + timedelta(days=start // DAY_NS)).isoformat(), {}
                    )
                    for start in day_starts
                ]
                hashes = [day.get("logical_sha256") for day in source_days]
                _require(
                    all(
                        isinstance(value, str) and _HASH.fullmatch(value)
                        for value in hashes
                    ),
                    "rollup day provenance mismatch",
                )
                expected_hashes = (
                    pa.array(hashes, type=pa.string())
                    if grain == "day"
                    else pa.repeat(hashes[0], batch.num_rows)
                )
                _require(
                    columns["day_logical_sha256"].equals(expected_hashes)
                    and (
                        grain != "day"
                        or (
                            all(type(day.get("rows")) is int for day in source_days)
                            and native_rows.equals(
                                pa.array(
                                    [day["rows"] for day in source_days],
                                    type=pa.int64(),
                                )
                            )
                        )
                    ),
                    "rollup day provenance mismatch",
                )
                selected = batch.filter(
                    pc.and_(
                        pc.greater_equal(columns["start_ns"], start_ns),
                        pc.less_equal(columns["end_ns"], end_ns),
                    )
                )
                provenance = {
                    name: meta[name]
                    for name in (
                        "leg",
                        "product",
                        "parent_sha256",
                        "source_sha256",
                        "checksum_sha256",
                        "parent_logical_sha256",
                    )
                }
                for row in selected.to_pylist():
                    result.append(
                        {
                            **row,
                            **provenance,
                            "expected_minutes": width // MINUTE_NS,
                            "file_complete": True,
                            "full_market_coverage": False,
                            "coverage": "validated_rows_only"
                            if row["native_rows"] > 0
                            else "missing",
                        }
                    )
    return result
