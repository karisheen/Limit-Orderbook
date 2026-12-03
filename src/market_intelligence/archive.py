"""Bounded, offline Binance Vision BTCUSDT archive-to-Parquet conversion.

No timestamps in this module represent receipt or delivery. Decimal limits are
an explicit supported dialect, not a statement about exchange tick sizes.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import stat
import struct
import sys
import zipfile
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import IO, BinaryIO

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

_VERSION = "binance-vision-btcusdt-v2"
_DAY_NS = 86_400_000_000_000
_MINUTE_NS = 60_000_000_000
_EPOCH = date(1970, 1, 1)
_INT64 = 2**63 - 1
_AGG_HEADER = (
    "agg_trade_id",
    "price",
    "quantity",
    "first_trade_id",
    "last_trade_id",
    "transact_time",
    "is_buyer_maker",
)
_TRADE_HEADER = ("id", "price", "qty", "quote_qty", "time", "is_buyer_maker")
_KLINE_HEADER = (
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "close_time",
    "quote_volume",
    "count",
    "taker_buy_volume",
    "taker_buy_quote_volume",
    "ignore",
)


class ArchiveError(ValueError):
    """Invalid source, unsupported dialect, or exhausted conversion budget."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ArchiveError(message)


@dataclass(frozen=True, slots=True)
class ArchiveSpec:
    leg: str
    product: str
    period: str

    def __post_init__(self) -> None:
        _require(self.leg in ("spot", "um"), "unsupported archive leg")
        _require(self.product in ("aggTrades", "trades", "1m"), "unsupported product")
        _require(
            isinstance(self.period, str)
            and re.fullmatch(r"[0-9]{4}-[0-9]{2}(?:-[0-9]{2})?", self.period)
            is not None,
            "period must be YYYY-MM or YYYY-MM-DD",
        )
        try:
            start, end = self.dates
        except (ValueError, OverflowError) as exc:
            raise ArchiveError("invalid calendar period") from exc
        _require(
            0
            <= (start - _EPOCH).days * _DAY_NS
            < (end - _EPOCH).days * _DAY_NS
            <= _INT64,
            "period outside supported epoch-nanosecond range",
        )

    @property
    def dates(self) -> tuple[date, date]:
        if len(self.period) == 10:
            start = date.fromisoformat(self.period)
            return start, start + timedelta(days=1)
        start = date.fromisoformat(self.period + "-01")
        end = (
            date(start.year + 1, 1, 1)
            if start.month == 12
            else date(start.year, start.month + 1, 1)
        )
        return start, end

    @property
    def basename(self) -> str:
        return f"BTCUSDT-{self.product}-{self.period}.zip"

    @property
    def source_time_unit(self) -> str:
        return (
            "us" if self.leg == "spot" and self.dates[0] >= date(2025, 1, 1) else "ms"
        )

    @property
    def start_ns(self) -> int:
        return (self.dates[0] - _EPOCH).days * _DAY_NS

    @property
    def end_ns(self) -> int:
        return (self.dates[1] - _EPOCH).days * _DAY_NS


def _amount(units: int, scale: int = 8) -> str:
    magnitude = abs(units)
    base = 10**scale
    return f"{'-' if units < 0 else ''}{magnitude // base}.{magnitude % base:0{scale}d}"


def _encode(values: list | dict) -> bytes:
    return (json.dumps(values, separators=(",", ":"), ensure_ascii=True) + "\n").encode(
        "ascii"
    )


def _header(spec: ArchiveSpec) -> tuple[str, ...]:
    if spec.product == "1m":
        return _KLINE_HEADER
    if spec.product == "aggTrades":
        return _AGG_HEADER + (("is_best_match",) if spec.leg == "spot" else ())
    return _TRADE_HEADER + (("is_best_match",) if spec.leg == "spot" else ())


def _schema(spec: ArchiveSpec, provenance: dict) -> pa.Schema:
    integer = pa.int64()
    decimal = pa.decimal128(18, 8)
    quote = pa.decimal128(38, 16)
    fields = [("event_ns", integer), ("source_time", integer)]
    if spec.product == "1m":
        fields += [
            (name, decimal) for name in ("open", "high", "low", "close", "volume")
        ]
        fields += [
            ("source_close_time", integer),
            ("close_ns", integer),
            ("quote_volume", quote),
            ("trade_count", integer),
            ("buy_volume", decimal),
            ("buy_quote_volume", quote),
            ("ignore", quote),
        ]
    else:
        fields += [("id", integer), ("price", decimal), ("quantity", decimal)]
        if spec.product == "aggTrades":
            fields += [("first_id", integer), ("last_id", integer)]
        else:
            fields += [("quote_quantity", quote)]
        fields += [("buyer_maker", pa.bool_())]
        if spec.leg == "spot":
            fields += [("best_match", pa.bool_())]
        fields += [("signed_quantity", decimal), ("notional", pa.decimal128(38, 16))]
    # Keep all provider tokens, including decimal trailing zeros, in source order.
    fields += [
        ("source_row", integer),
        ("source_values", pa.list_(pa.field("element", pa.string(), nullable=False))),
    ]
    return pa.schema(
        [pa.field(name, kind, nullable=False) for name, kind in fields],
        metadata={b"archive": json.dumps(provenance, sort_keys=True).encode("ascii")},
    )


def _all(values: pa.Array, message: str) -> None:
    _require(values.null_count == 0 and pc.all(values).as_py() is not False, message)


def _sequence(size: int, start: int = 0) -> pa.Array:
    return pc.add(
        pc.cumulative_sum(pa.repeat(pa.scalar(1, pa.int64()), size)), start - 1
    )


def _parse_batch(
    spec: ArchiveSpec, tokens: pa.RecordBatch, source_row: int, schema: pa.Schema
) -> pa.RecordBatch:
    """Convert and validate entire columns; never materialize Python source rows."""
    factor = 1000 if spec.source_time_unit == "us" else 1_000_000
    columns: dict[str, pa.Array] = {}

    def uint(index: int) -> pa.Array:
        text = tokens.column(index)
        _all(
            pc.match_substring_regex(text, r"^[0-9]{1,19}$"), "invalid unsigned integer"
        )
        return pc.cast(text, pa.int64(), safe=True)

    def decimal(name: str, index: int, *, positive: bool = False) -> pa.Array:
        kind = schema.field(name).type
        text = tokens.column(index)
        _all(
            pc.match_substring_regex(
                text,
                rf"^[0-9]{{1,{kind.precision - kind.scale}}}(?:\.[0-9]{{1,{kind.scale}}})?$",
            ),
            "decimal syntax/scale drift (no signs, exponents or rounding)",
        )
        value = pc.cast(text, kind, safe=True)
        if positive:
            _all(pc.greater(value, 0), "nonpositive price/quantity")
        columns[name] = value
        return value

    def boolean(index: int) -> pa.Array:
        text = tokens.column(index)
        _all(
            pc.is_in(text, value_set=pa.array(["true", "false", "True", "False"])),
            "invalid boolean",
        )
        return pc.equal(pc.utf8_lower(text), "true")

    native = uint(
        0 if spec.product == "1m" else 5 if spec.product == "aggTrades" else 4
    )
    # Check native bounds before multiplying, so wrong units cannot wrap int64.
    _all(
        pc.and_(
            pc.greater_equal(native, spec.start_ns // factor),
            pc.less(native, spec.end_ns // factor),
        ),
        "timestamp unit/date outside half-open period",
    )
    event = pc.multiply_checked(native, factor)
    columns.update(event_ns=event, source_time=native)
    if spec.product == "1m":
        _all(
            pc.equal(pc.multiply(pc.divide(event, _MINUTE_NS), _MINUTE_NS), event),
            "kline open is not minute aligned",
        )
        o, h, low, c = (
            decimal(name, index, positive=True)
            for index, name in enumerate(("open", "high", "low", "close"), 1)
        )
        _all(
            pc.and_(
                pc.less_equal(low, pc.min_element_wise(o, c)),
                pc.less_equal(pc.max_element_wise(o, c), h),
            ),
            "inconsistent OHLC bounds",
        )
        volume = decimal("volume", 5)
        close_time = uint(6)
        _all(
            pc.equal(close_time, pc.add_checked(native, _MINUTE_NS // factor - 1)),
            "invalid inclusive kline close",
        )
        columns.update(
            source_close_time=close_time,
            close_ns=pc.multiply_checked(close_time, factor),
        )
        quote = decimal("quote_volume", 7)
        columns["trade_count"] = uint(8)
        buy = decimal("buy_volume", 9)
        buy_quote = decimal("buy_quote_volume", 10)
        decimal("ignore", 11)
        _all(
            pc.and_(pc.less_equal(buy, volume), pc.less_equal(buy_quote, quote)),
            "kline buy volume exceeds total",
        )
    else:
        columns["id"] = uint(0)
        price = decimal("price", 1, positive=True)
        quantity = decimal("quantity", 2, positive=True)
        if spec.product == "aggTrades":
            columns["first_id"], columns["last_id"] = uint(3), uint(4)
            _all(
                pc.less_equal(columns["first_id"], columns["last_id"]),
                "reversed constituent ID range",
            )
            maker_index = 6
        else:
            decimal("quote_quantity", 3)
            maker_index = 5
        maker = boolean(maker_index)
        columns["buyer_maker"] = maker
        if spec.leg == "spot":
            columns["best_match"] = boolean(maker_index + 1)
        columns["signed_quantity"] = pc.if_else(maker, pc.negate(quantity), quantity)
        columns["notional"] = pc.cast(
            pc.multiply_checked(price, quantity),
            schema.field("notional").type,
            safe=True,
        )
    size, width = tokens.num_rows, tokens.num_columns
    columns["source_row"] = _sequence(size, source_row)
    # Parquet's existing list schema is row-major; transpose native Arrow buffers.
    indices = _sequence(size * width)
    row = pc.divide(indices, width)
    column = pc.subtract(indices, pc.multiply(row, width))
    values = pc.take(
        pa.concat_arrays(tokens.columns), pc.add(pc.multiply(column, size), row)
    )
    offsets = pc.cast(pc.multiply(_sequence(size + 1), width), pa.int32())
    columns["source_values"] = pa.ListArray.from_arrays(
        offsets, values, type=schema.field("source_values").type
    )
    return pa.RecordBatch.from_arrays(
        [columns[field.name] for field in schema], schema=schema
    )


def _fixed_buffer(array: pa.Array) -> memoryview:
    width = array.type.bit_width // 8
    return memoryview(array.buffers()[1])[
        array.offset * width : (array.offset + len(array)) * width
    ]


class _Digest:
    """Versioned, ordered column streams, independent of batch/row-group boundaries.

    Fixed-width values use Arrow's little-endian representation (bool is uint8).
    Lists hash lengths, token byte lengths and token bytes in separate streams.
    The final envelope binds schema, row count and every stream's SHA256.
    """

    def __init__(self, schema: pa.Schema, *, proof: bool = False) -> None:
        self.fields = [
            field
            for field in schema
            if proof or field.name not in ("source_row", "source_values")
        ]
        self.streams = [
            [hashlib.sha256() for _ in range(3 if pa.types.is_list(field.type) else 1)]
            for field in self.fields
        ]
        self.rows = 0

    def update(self, batch: pa.RecordBatch) -> None:
        self.rows += batch.num_rows
        for field, streams in zip(self.fields, self.streams):
            array = batch.column(batch.schema.get_field_index(field.name))
            _require(
                array.null_count == 0, "full Parquet readback mismatch: null value"
            )
            if pa.types.is_list(field.type):
                streams[0].update(_fixed_buffer(pc.list_value_length(array)))
                values = pc.list_flatten(array)
                _require(
                    values.null_count == 0, "full Parquet readback mismatch: null token"
                )
                streams[1].update(_fixed_buffer(pc.binary_length(values)))
                _, offsets, data = values.buffers()
                start = struct.unpack_from("<i", offsets, values.offset * 4)[0]
                end = struct.unpack_from(
                    "<i", offsets, (values.offset + len(values)) * 4
                )[0]
                streams[2].update(memoryview(data)[start:end])
            else:
                if pa.types.is_boolean(field.type):
                    array = pc.cast(array, pa.uint8())
                streams[0].update(_fixed_buffer(array))

    def hexdigest(self) -> str:
        return hashlib.sha256(
            _encode(
                {
                    "basis": "arrow-column-stream-v2",
                    "rows": self.rows,
                    "columns": [
                        [
                            field.name,
                            str(field.type),
                            [stream.hexdigest() for stream in streams],
                        ]
                        for field, streams in zip(self.fields, self.streams)
                    ],
                }
            )
        ).hexdigest()


def _csv_batches(
    source: IO[bytes],
    first: bytes,
    names: tuple[str, ...],
    *,
    batch_rows: int,
    max_batch_bytes: int,
    max_row_bytes: int,
) -> Iterator[pa.RecordBatch]:
    # Bound both CSV decoding and Arrow allocations before parsing. One short
    # unfinished physical line is carried; the parser never reads ahead.
    limit = min(max_batch_bytes, 1024 * 1024)
    pending = first
    eof = False
    while pending or not eof:
        if not eof and len(pending) < limit:
            block = source.read(limit - len(pending))
            eof = not block
            pending += block
            if block and len(pending) < limit:
                continue
        end = len(pending) if eof else pending.rfind(b"\n") + 1
        if not end:
            _require(len(pending) <= max_row_bytes, "CSV row byte budget exceeded")
            # A full block without LF can be a valid final unterminated row.
            extra = source.read(1)
            if not extra:
                eof = True
                continue
            _require(
                len(pending) < max_batch_bytes, "batch byte budget smaller than row"
            )
            _require(len(pending) < max_row_bytes, "CSV row byte budget exceeded")
            pending += extra
            continue
        data, pending = pending[:end], pending[end:]
        _require(len(data) <= max_batch_bytes, "batch byte budget smaller than row")
        _require(data.isascii(), "invalid ASCII CSV")
        lines = pc.split_pattern(pa.scalar(data, pa.binary()), pattern="\n").values
        if data.endswith(b"\n"):
            lengths = pc.add(pc.binary_length(lines.slice(0, len(lines) - 1)), 1)
        else:
            lengths = pc.binary_length(lines)
            if len(lines) > 1:
                _all(
                    pc.less_equal(
                        pc.add(lengths.slice(0, len(lines) - 1), 1), max_row_bytes
                    ),
                    "CSV row byte budget exceeded",
                )
        _all(pc.less_equal(lengths, max_row_bytes), "CSV row byte budget exceeded")
        table = pacsv.read_csv(
            pa.py_buffer(data),
            read_options=pacsv.ReadOptions(
                column_names=list(names),
                use_threads=False,
                block_size=max(1, len(data)),
            ),
            parse_options=pacsv.ParseOptions(
                ignore_empty_lines=False, newlines_in_values=False
            ),
            convert_options=pacsv.ConvertOptions(
                column_types={name: pa.string() for name in names},
                strings_can_be_null=False,
            ),
        )
        yield from table.to_batches(max_chunksize=batch_rows)


def _integer_sum(values: pa.Array) -> int:
    return int(pc.sum(pc.cast(values, pa.decimal256(76, 0))).as_py())


def _endpoints(batch: pa.RecordBatch, index: int) -> dict[str, int | None]:
    return {
        name: batch.column(batch.schema.get_field_index(name))[index].as_py()
        if name in batch.schema.names
        else None
        for name in ("event_ns", "id", "first_id", "last_id")
    }


def _continuity(
    spec: ArchiveSpec, batch: pa.RecordBatch, previous: pa.RecordBatch | None
) -> tuple[int, int, int]:
    key = "event_ns" if spec.product == "1m" else "id"

    def pair(name: str) -> tuple[pa.Array, pa.Array]:
        column = batch.column(batch.schema.get_field_index(name))
        before = column.slice(0, len(column) - 1)
        if previous is not None:
            before = pa.concat_arrays(
                [previous.column(previous.schema.get_field_index(name)), before]
            )
            return before, column
        return before, column.slice(1)

    before_key, after_key = pair(key)
    difference = pc.subtract(after_key, before_key)
    duplicates = pc.equal(difference, 0)
    if pc.any(duplicates).as_py():
        equal = duplicates
        for field in batch.schema:
            if field.name not in ("source_row", "source_values"):
                before, after = pair(field.name)
                equal = pc.and_(equal, pc.equal(after, before))
        raise ArchiveError(
            "identical duplicate" if pc.any(equal).as_py() else "duplicate conflict"
        )
    _all(pc.greater(difference, 0), "ID/time regression")
    gaps = 0
    if spec.leg == "um" and spec.product == "trades":
        gaps = _integer_sum(pc.subtract(difference, 1)) if len(difference) else 0
    else:
        _all(
            pc.equal(difference, _MINUTE_NS if spec.product == "1m" else 1),
            "ID/minute hole",
        )
    before_event, after_event = pair("event_ns")
    _all(pc.greater_equal(after_event, before_event), "event-time regression")
    raw_gaps = raw_overlaps = 0
    if spec.product == "aggTrades" and len(difference):
        _, after_first = pair("first_id")
        before_last, _ = pair("last_id")
        delta = pc.subtract(pc.subtract(after_first, before_last), 1)
        raw_gaps = _integer_sum(pc.max_element_wise(delta, 0))
        raw_overlaps = int(pc.sum(pc.cast(pc.less(delta, 0), pa.int64())).as_py())
    return gaps, raw_gaps, raw_overlaps


def _hash_stream(handle: BinaryIO, limit: int) -> tuple[str, int]:
    handle.seek(0)
    digest = hashlib.sha256()
    size = 0
    while block := handle.read(min(1024 * 1024, limit - size + 1)):
        size += len(block)
        _require(size <= limit, "archive byte budget exceeded")
        digest.update(block)
    handle.seek(0)
    return digest.hexdigest(), size


def _vet_directory(source: BinaryIO, size: int) -> None:
    """Bound metadata before ZipFile allocates its directory, including ZIP64."""
    source.seek(max(0, size - 65_557))
    tail = source.read(65_557)
    end = tail.rfind(b"PK\x05\x06")
    fields = None
    while end >= 0:
        if end + 22 <= len(tail):
            candidate = struct.unpack_from("<4s4H2IH", tail, end)
            if end + 22 + candidate[7] == len(tail):
                fields = candidate
                break
        end = tail.rfind(b"PK\x05\x06", 0, end)
    _require(fields is not None, "missing ZIP end directory")
    assert fields is not None
    _, disk, directory_disk, disk_count, count, directory_size, offset, _ = fields
    _require(disk == directory_disk == 0, "multi-disk ZIP unsupported")
    absolute_end = max(0, size - 65_557) + end
    if (
        count == 65_535
        or disk_count == 65_535
        or directory_size == 0xFFFFFFFF
        or offset == 0xFFFFFFFF
    ):
        _require(absolute_end >= 20, "missing ZIP64 locator")
        source.seek(absolute_end - 20)
        locator = source.read(20)
        _require(len(locator) == 20, "truncated ZIP64 locator")
        signature, zip64_disk, zip64_offset, disks = struct.unpack("<4sIQI", locator)
        _require(
            signature == b"PK\x06\x07" and zip64_disk == 0 and disks == 1,
            "invalid ZIP64 locator",
        )
        _require(
            zip64_offset + 56 <= absolute_end - 20, "invalid ZIP64 directory offset"
        )
        source.seek(zip64_offset)
        record = source.read(56)
        _require(len(record) == 56, "truncated ZIP64 directory")
        (
            signature,
            record_size,
            _,
            _,
            disk,
            directory_disk,
            disk_count,
            count,
            directory_size,
            offset,
        ) = struct.unpack("<4sQ2H2I4Q", record)
        _require(
            signature == b"PK\x06\x06" and 44 <= record_size <= 4096,
            "invalid ZIP64 directory",
        )
        _require(disk == directory_disk == 0, "multi-disk ZIP64 unsupported")
    _require(count == disk_count == 1, "expected exactly one CSV member")
    _require(
        0 < directory_size <= 131_072 and offset + directory_size <= absolute_end,
        "ZIP central directory budget/bounds exceeded",
    )
    source.seek(0)


def _days(spec: ArchiveSpec, schema: pa.Schema) -> dict:
    start, end = spec.dates
    result = {}
    while start < end:
        result[start.isoformat()] = {
            "rows": 0,
            "first_id": None,
            "last_id": None,
            "first_event_ns": None,
            "last_event_ns": None,
            "first_constituent_id": None,
            "last_constituent_id": None,
            "digest": _Digest(schema),
        }
        start += timedelta(days=1)
    return result


def convert(
    spec: ArchiveSpec,
    archive: Path | io.BytesIO,
    checksum: bytes,
    destination: Path | io.BytesIO,
    *,
    batch_rows: int = 32_768,
    max_rows: int = 100_000_000,
    max_decoded_bytes: int = 32 * 1024**3,
    max_row_bytes: int = 4096,
    max_batch_bytes: int = 16 * 1024**2,
    max_archive_bytes: int = 8 * 1024**3,
) -> dict:
    """Validate a named ZIP and create a new Parquet fact, never overwrite one.

    Paths must not exist; streams must be empty, seekable BytesIOs and remain
    caller-owned. Failures remove only this call's new output. Limits include
    headers and actual decoded bytes, not just ZIP declarations. Every output
    value and source token is independently read back before success.
    """
    _require(isinstance(spec, ArchiveSpec), "ArchiveSpec required")
    for name, value in (
        ("batch_rows", batch_rows),
        ("max_rows", max_rows),
        ("max_decoded_bytes", max_decoded_bytes),
        ("max_row_bytes", max_row_bytes),
        ("max_batch_bytes", max_batch_bytes),
        ("max_archive_bytes", max_archive_bytes),
    ):
        _require(type(value) is int and value > 0, f"{name} must be a positive integer")
    _require(batch_rows <= 65_536, "batch_rows exceeds hard cap")
    _require(max_row_bytes <= 65_536, "max_row_bytes exceeds hard cap")
    _require(max_batch_bytes <= 64 * 1024**2, "max_batch_bytes exceeds hard cap")
    _require(isinstance(archive, (Path, io.BytesIO)), "archive must be Path or BytesIO")
    _require(
        isinstance(destination, (Path, io.BytesIO)),
        "destination must be Path or BytesIO",
    )
    _require(archive is not destination, "source and destination must differ")
    if isinstance(archive, Path):
        _require(archive.name == spec.basename, "archive basename mismatch")
    if isinstance(destination, Path):
        _require(not os.path.lexists(destination), "destination must not exist")
    else:
        _require(destination.getbuffer().nbytes == 0, "destination must be empty")
    _require(
        isinstance(checksum, bytes) and len(checksum) <= 4096,
        "invalid/oversized checksum",
    )
    match = re.fullmatch(rb"([0-9a-fA-F]{64}) [ *]([^\r\n]+)\r?\n?", checksum)
    _require(match is not None, "checksum must contain exactly one SHA256/name line")
    assert match is not None
    _require(match[2] == spec.basename.encode("ascii"), "checksum filename mismatch")
    created = False
    stream_position = archive.tell() if isinstance(archive, io.BytesIO) else None
    try:
        with ExitStack() as stack:
            source = (
                stack.enter_context(archive.open("rb"))
                if isinstance(archive, Path)
                else archive
            )
            source_sha, source_bytes = _hash_stream(source, max_archive_bytes)
            _require(
                source_sha == match[1].decode("ascii").lower(),
                "SHA256 mismatch before ZIP decode",
            )
            _vet_directory(source, source_bytes)
            container = stack.enter_context(zipfile.ZipFile(source, allowZip64=True))
            members = container.infolist()
            _require(len(members) == 1, "expected exactly one CSV member")
            member = members[0]
            _require(
                member.filename == spec.basename[:-4] + ".csv", "wrong ZIP member name"
            )
            mode = member.external_attr >> 16
            _require(
                not member.is_dir() and not stat.S_ISLNK(mode), "non-regular ZIP member"
            )
            _require(not member.flag_bits & 1, "encrypted ZIP unsupported")
            _require(
                member.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                "unsupported ZIP codec",
            )
            _require(
                0 < member.file_size <= max_decoded_bytes,
                "decoded byte budget exceeded",
            )
            csv_source = stack.enter_context(container.open(member))
            first_line = csv_source.readline(max_row_bytes + 1)
            _require(bool(first_line), "empty CSV")
            _require(len(first_line) <= max_row_bytes, "CSV row byte budget exceeded")
            try:
                first_values = next(
                    csv.reader([first_line.decode("ascii")], strict=True)
                )
            except (UnicodeDecodeError, csv.Error) as exc:
                raise ArchiveError("invalid ASCII CSV header") from exc
            header_present = tuple(first_values) == _header(spec)
            provenance = {
                "schema_version": _VERSION,
                "leg": spec.leg,
                "product": spec.product,
                "period": spec.period,
                "symbol": "BTCUSDT",
                "source": "binance-vision",
                "source_basename": spec.basename,
                "source_sha256": source_sha,
                "checksum_sha256": hashlib.sha256(checksum).hexdigest(),
                "source_time_unit": spec.source_time_unit,
                "event_time_unit": "ns",
                "time_basis": "bucket-open"
                if spec.product == "1m"
                else "exchange-event",
                "receive_time": None,
                "delivery_time": None,
                "header": {
                    "present": header_present,
                    "columns": list(_header(spec)) if header_present else None,
                },
                "source_columns": list(_header(spec)),
                "units": {
                    "price": "USDT/BTC",
                    "quantity": "BTC",
                    "volume": "BTC",
                    "quote_quantity": "USDT",
                    "quote_volume": "USDT",
                    "notional": "USDT",
                },
            }
            schema = _schema(spec, provenance)
            output: BinaryIO
            if isinstance(destination, Path):
                output = stack.enter_context(destination.open("xb+"))
            else:
                output = destination
                output.seek(0)
            created = True
            days = _days(spec, schema)
            logical = _Digest(schema)
            proof = _Digest(schema, proof=True)
            sums: dict[str, int] = {}
            rows = 0
            previous_batch: pa.RecordBatch | None = None
            first_record: dict[str, int | None] | None = None
            previous: dict[str, int | None] | None = None
            raw_gaps = raw_overlaps = id_gap_span = 0
            row_groups = 0
            with pq.ParquetWriter(
                output,
                schema,
                compression="zstd",
                compression_level=3,
                use_dictionary=False,
                write_statistics=True,
                write_page_checksum=True,
                version="2.6",
            ) as writer:
                for tokens in _csv_batches(
                    csv_source,
                    b"" if header_present else first_line,
                    _header(spec),
                    batch_rows=batch_rows,
                    max_batch_bytes=max_batch_bytes,
                    max_row_bytes=max_row_bytes,
                ):
                    _require(
                        csv_source.tell() <= max_decoded_bytes,
                        "decoded byte budget exceeded",
                    )
                    _require(
                        rows + tokens.num_rows <= max_rows, "row count budget exceeded"
                    )
                    batch = _parse_batch(
                        spec, tokens, rows + 1 + int(header_present), schema
                    )
                    gaps, raw_gap, overlaps = _continuity(spec, batch, previous_batch)
                    id_gap_span += gaps
                    raw_gaps += raw_gap
                    raw_overlaps += overlaps
                    for field in schema:
                        if pa.types.is_decimal(field.type):
                            value = pc.sum(
                                pc.cast(
                                    batch.column(schema.get_field_index(field.name)),
                                    pa.decimal256(76, field.type.scale),
                                )
                            ).as_py()
                            increment = int(format(value, "f").replace(".", ""))
                            total = sums.get(field.name, 0) + increment
                            _require(
                                abs(total) < 10**38,
                                f"{field.name} exact sum decimal(38) overflow",
                            )
                            sums[field.name] = total
                    logical.update(batch)
                    proof.update(batch)
                    if first_record is None:
                        first_record = _endpoints(batch, 0)
                    previous = _endpoints(batch, -1)
                    # Retain one row, not the preceding batch's backing buffers.
                    last_index = pa.array([batch.num_rows - 1], type=pa.int32())
                    continuity_schema = pa.schema(
                        [
                            field
                            for field in schema
                            if field.name not in ("source_row", "source_values")
                        ]
                    )
                    previous_batch = pa.RecordBatch.from_arrays(
                        [
                            pc.take(
                                batch.column(schema.get_field_index(field.name)),
                                last_index,
                            )
                            for field in continuity_schema
                        ],
                        schema=continuity_schema,
                    )
                    events = batch.column(schema.get_field_index("event_ns"))
                    first_event, last_event = events[0].as_py(), events[-1].as_py()
                    for day_number in range(
                        first_event // _DAY_NS, last_event // _DAY_NS + 1
                    ):
                        left = (
                            0
                            if day_number == first_event // _DAY_NS
                            else int(
                                pc.sum(
                                    pc.cast(
                                        pc.less(events, day_number * _DAY_NS),
                                        pa.int64(),
                                    )
                                ).as_py()
                            )
                        )
                        right = (
                            batch.num_rows
                            if day_number == last_event // _DAY_NS
                            else int(
                                pc.sum(
                                    pc.cast(
                                        pc.less(events, (day_number + 1) * _DAY_NS),
                                        pa.int64(),
                                    )
                                ).as_py()
                            )
                        )
                        if left == right:
                            continue
                        day_batch = batch.slice(left, right - left)
                        day = days[(_EPOCH + timedelta(days=day_number)).isoformat()]
                        begin, finish = (
                            _endpoints(day_batch, 0),
                            _endpoints(day_batch, -1),
                        )
                        if not day["rows"]:
                            day.update(
                                first_id=begin["id"],
                                first_event_ns=begin["event_ns"],
                                first_constituent_id=begin["first_id"],
                            )
                        day.update(
                            last_id=finish["id"],
                            last_event_ns=finish["event_ns"],
                            last_constituent_id=finish["last_id"],
                        )
                        day["rows"] += day_batch.num_rows
                        day["digest"].update(day_batch)
                    writer.write_batch(batch, row_group_size=batch.num_rows)
                    row_groups += 1
                    rows += batch.num_rows
                _require(rows > 0, "no data rows")
            # The bounded reader consumes EOF (and therefore verifies ZIP CRC).
            decoded_bytes = csv_source.tell()
            _require(decoded_bytes <= max_decoded_bytes, "decoded byte budget exceeded")
            _require(
                decoded_bytes == member.file_size,
                "decoded size differs from ZIP declaration",
            )
            output.flush()
            output.seek(0)
            readback_hash = _Digest(schema, proof=True)
            readback_rows = 0
            with pq.ParquetFile(
                output, page_checksum_verification=True, pre_buffer=False
            ) as parquet:
                _require(
                    parquet.schema_arrow.equals(schema, check_metadata=True),
                    "Parquet schema readback mismatch",
                )
                for group in range(parquet.num_row_groups):
                    for batch in parquet.iter_batches(
                        batch_size=batch_rows, row_groups=[group], use_threads=False
                    ):
                        # Keep readback within the same row/byte-bounded row groups.
                        readback_hash.update(batch)
                        readback_rows += batch.num_rows
            _require(
                readback_rows == rows
                and readback_hash.hexdigest() == proof.hexdigest(),
                "full Parquet readback mismatch",
            )
            # Detect source mutation during conversion, including bytes outside the CSV.
            _require(
                _hash_stream(source, max_archive_bytes) == (source_sha, source_bytes),
                "source changed during conversion",
            )
            output.seek(0)
            parquet_sha = hashlib.sha256()
            parquet_bytes = 0
            while block := output.read(1024 * 1024):
                parquet_sha.update(block)
                parquet_bytes += len(block)
            if isinstance(destination, Path):
                os.fsync(output.fileno())
            else:
                output.seek(0)
            for day in days.values():
                day["logical_sha256"] = day.pop("digest").hexdigest()
            assert first_record is not None and previous is not None
            return {
                **provenance,
                "rows": rows,
                "start_ns": spec.start_ns,
                "end_ns": spec.end_ns,
                "first_event_ns": first_record["event_ns"],
                "last_event_ns": previous["event_ns"],
                "first_id": first_record.get("id"),
                "last_id": previous.get("id"),
                "first_constituent_id": first_record.get("first_id"),
                "last_constituent_id": previous.get("last_id"),
                "source_bytes": source_bytes,
                "decoded_bytes": decoded_bytes,
                "member": member.filename,
                "zip_crc32": f"{member.CRC:08x}",
                "crc_verified": True,
                "row_groups": row_groups,
                "parquet_bytes": parquet_bytes,
                "parquet_sha256": parquet_sha.hexdigest(),
                "logical_sha256": logical.hexdigest(),
                "proof_sha256": proof.hexdigest(),
                "readback_sha256": readback_hash.hexdigest(),
                "full_readback": True,
                "logical_hash_basis": "arrow-column-stream-v2; ordered typed full schema excluding source_row/source_values; little-endian fixed-width values, uint8 bool; SHA256 schema/row-count/column-digest envelope",
                "days": days,
                "sums": {
                    name: _amount(value, schema.field(name).type.scale)
                    for name, value in sums.items()
                },
                "schema": [
                    {
                        "name": field.name,
                        "type": str(field.type),
                        "nullable": field.nullable,
                    }
                    for field in schema
                ],
                "continuity": {
                    "id_holes": id_gap_span,
                    "duplicates": 0,
                    "raw_id_gap_span": raw_gaps,
                    "id_hole_basis": "ID span only, not a missing-execution count",
                    "raw_id_overlap_runs": raw_overlaps,
                    "neighbor_seams_verified": False,
                },
                "coverage_claim": "validated rows only; empty periods and neighboring archive seams are not proven complete",
            }
    except pa.ArrowException as exc:
        raise ArchiveError(f"invalid columnar CSV/value: {exc}") from exc
    except (zipfile.BadZipFile, EOFError) as exc:
        raise ArchiveError(f"invalid ZIP/CRC: {exc}") from exc
    finally:
        # A return completes successfully only when full readback metadata exists.
        failed = sys.exc_info()[0] is not None
        if created and failed:
            if isinstance(destination, Path):
                destination.unlink(missing_ok=True)
            else:
                destination.seek(0)
                destination.truncate(0)
        if isinstance(archive, io.BytesIO) and stream_position is not None:
            archive.seek(stream_position)
