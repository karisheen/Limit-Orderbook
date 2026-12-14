"""Project a verified, bounded public Reservoir subset into an offline study.

Only the six pinned local range bodies are accepted. No network, provider access,
account data, fill identifiers, interpolation, or synthetic observations.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import TemporaryFile

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq


REVISION = "6b40203b4363771c26d4b1ecfda7dca92263e3d4"
DAY = datetime(2026, 11, 17, tzinfo=timezone.utc)
BAR_START = int((DAY.timestamp() + 40 * 60) * 1000)
START = int((DAY.timestamp() + 4 * 3600 + 6 * 60) * 1000)
END = int((DAY.timestamp() + 4 * 3600 + 10 * 60 + 30) * 1000)
BAR_END = int((DAY.timestamp() + 4 * 3600 + 10 * 60) * 1000)
SYMBOLS = ("BTC", "ETH", "SOL", "HYPE", "AAVE", "PENDLE")


@dataclass(frozen=True)
class Range:
    name: str
    length: int
    sha256: str
    offset: int = 0


CANDLES = Range(
    "candles.parquet",
    7_606_853,
    "b7fe651dcc8ed71be6ed092e20468e755963dd303ad62867a7efe9948331b291",
)
BOOK_PREFIX = Range(
    "book-prefix",
    33_557_263,
    "26c769c9944b0a55d83fd998f58dde7a9a928d61adcdb272b883a7ce49a8bbde",
)
BOOK_FOOTER = Range(
    "book-footer",
    3_878,
    "baa8c42de2076057fad42a1a01d0fdaf4cd1e051bfad4aecc5cc48f13a9f0c03",
    76_646_805 - 3_878,
)
FILLS_PREFIX = Range(
    "fills-prefix",
    9_056_994,
    "fa4897b1d0e065b82acde8bc0f11f72e380158f0c3f4d1f8935e136d85f142bc",
)
FILLS_CROSSED = Range(
    "crossed",
    101_033,
    "69cb40246ccae5c7f5c6314668a982d6904ceade0e1581e00bc3fb6b2d5c12aa",
    50_736_740,
)
FILLS_FOOTER = Range(
    "fills-footer",
    21_128,
    "dac4135849af976e980e9298239656e3b3218df4c09eb701a4529825f2f02a70",
    354_687_179 - 21_128,
)
RANGES = (CANDLES, BOOK_PREFIX, BOOK_FOOTER, FILLS_PREFIX, FILLS_CROSSED, FILLS_FOOTER)
BOOK_SIZE = 76_646_805
FILLS_SIZE = 354_687_179
CANDLE_COLUMNS = (
    "minute",
    "dex",
    "asset_class",
    "coin",
    "open",
    "high",
    "low",
    "close",
    "volume",
)
BOOK_COLUMNS = ("coin", "dex", "time", "block_time_ms", "block_number", "bids", "asks")
FILL_COLUMNS = (
    "coin",
    "dex",
    "asset_class",
    "price",
    "size",
    "side",
    "timestamp",
    "crossed",
)


def verify_range(path: Path, spec: Range) -> None:
    """Verify exact body length and digest before trusting any Parquet metadata."""
    if not path.is_file() or path.stat().st_size != spec.length:
        raise ValueError(f"{spec.name}: missing or incorrect range length")
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != spec.sha256:
        raise ValueError(f"{spec.name}: SHA256 mismatch")


def sparse_parquet(directory: Path, size: int, pieces: tuple[Range, ...]):
    """Construct a sparse, seekable Parquet view; never allocate missing row groups."""
    temporary = TemporaryFile(mode="w+b")
    try:
        for piece in pieces:
            temporary.seek(piece.offset)
            with (directory / piece.name).open("rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    temporary.write(chunk)
        temporary.truncate(size)
        temporary.seek(0)
        return temporary
    except BaseException:
        temporary.close()
        raise


def decimal_text(value: Decimal) -> str:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError("nonfinite or nondecimal source value")
    if value == 0:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def positive(value: object, field: str, *, allow_zero: bool = False) -> str:
    if not isinstance(value, (str, Decimal)):
        raise ValueError(f"{field}: expected exact decimal")
    if isinstance(value, str) and not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError(f"{field}: expected fixed-point decimal text")
    try:
        number = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"{field}: invalid decimal") from exc
    if not number.is_finite() or number < 0 or (number == 0 and not allow_zero):
        raise ValueError(f"{field}: invalid magnitude")
    return value if isinstance(value, str) else decimal_text(value)


def utc_ms(value: datetime, field: str) -> int:
    if not isinstance(value, datetime):
        raise ValueError(f"{field}: expected timestamp")
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)  # source L2 time is UTC-naive
    elif value.utcoffset() != timezone.utc.utcoffset(value):
        raise ValueError(f"{field}: not UTC")
    delta = value - DAY
    microseconds = (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
    if microseconds % 1000:
        raise ValueError(f"{field}: submillisecond precision")
    return BAR_START - 40 * 60_000 + microseconds // 1000


def _filter(
    batch: pa.RecordBatch,
    *,
    time_column: str,
    lower: int,
    upper: int,
    upper_inclusive: bool,
    extra: dict[str, object],
) -> pa.Table:
    """Apply all predicates in Arrow before materializing even one Python row."""
    table = pa.Table.from_batches([batch])
    timestamp = table[time_column]
    if not pa.types.is_timestamp(timestamp.type):
        raise ValueError(f"{time_column}: unexpected Parquet type")
    if timestamp.type.unit not in ("ms", "us"):
        raise ValueError(f"{time_column}: unsupported timestamp precision")
    multiplier = 1000 if timestamp.type.unit == "us" else 1
    ticks = pc.cast(timestamp, pa.int64())
    mask = pc.is_in(table["coin"], value_set=pa.array(SYMBOLS))
    mask = pc.and_(mask, pc.greater_equal(ticks, lower * multiplier))
    limit = pc.less_equal if upper_inclusive else pc.less
    mask = pc.and_(mask, limit(ticks, upper * multiplier))
    for column, value in extra.items():
        mask = pc.and_(mask, pc.equal(table[column], value))
    return table.filter(pc.fill_null(mask, False))


def _ensure_covered(
    reader: pq.ParquetFile, columns: tuple[str, ...], pieces: tuple[Range, ...]
) -> None:
    """Never decode a selected column from an unwritten sparse-file hole."""
    if reader.metadata.num_row_groups < 1:
        raise ValueError("missing first row group")
    group = reader.metadata.row_group(0)
    for index in range(group.num_columns):
        chunk = group.column(index)
        if chunk.path_in_schema.split(".", 1)[0] not in columns:
            continue
        offsets = (chunk.dictionary_page_offset, chunk.data_page_offset)
        start = min(offset for offset in offsets if offset is not None and offset >= 0)
        end = start + chunk.total_compressed_size
        if not any(
            piece.offset <= start and end <= piece.offset + piece.length
            for piece in pieces
        ):
            raise ValueError(f"{chunk.path_in_schema}: column outside verified ranges")


def _rows(
    reader: pq.ParquetFile,
    columns: tuple[str, ...],
    *,
    row_group: int | None,
    time_column: str,
    lower: int,
    upper: int,
    upper_inclusive: bool,
    extra: dict[str, object],
):
    if row_group is not None and reader.metadata.num_row_groups < 1:
        raise ValueError("missing first row group")
    for batch in reader.iter_batches(
        batch_size=4096,
        row_groups=[row_group] if row_group is not None else None,
        columns=columns,
        use_threads=False,
    ):
        selected = _filter(
            batch,
            time_column=time_column,
            lower=lower,
            upper=upper,
            upper_inclusive=upper_inclusive,
            extra=extra,
        )
        # Selection is bounded to the 270-second/six-symbol study interval.
        yield from selected.to_pylist()


def _level_list(levels: object, side: str) -> list[list[object]]:
    if not isinstance(levels, list) or not 1 <= len(levels) <= 20:
        raise ValueError(f"{side}: expected 1–20 published levels")
    result = []
    previous = None
    for level in levels:
        if not isinstance(level, dict) or set(level) != {"px", "sz", "n"}:
            raise ValueError(f"{side}: unexpected level shape")
        price = positive(level["px"], "level px")
        size = positive(level["sz"], "level sz")
        count = level["n"]
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise ValueError(f"{side}: invalid order count")
        numerical = Decimal(price)
        if previous is not None and (
            (side == "bids" and numerical >= previous)
            or (side == "asks" and numerical <= previous)
        ):
            raise ValueError(f"{side}: duplicate or unordered price")
        result.append([price, size, count])
        previous = numerical
    return result


def _append_candles(markets: dict[str, dict], rows) -> None:
    for row in rows:
        symbol = row["coin"]
        timestamp = utc_ms(row["minute"], "minute")
        if timestamp % 60_000 or not BAR_START <= timestamp < BAR_END:
            raise ValueError("candle minute outside aligned interval")
        series = markets[symbol]["candles"]
        if series and timestamp <= series[-1][0]:
            raise ValueError("duplicate or out-of-order candle")
        opening, high, low, close = (
            positive(row[name], name) for name in ("open", "high", "low", "close")
        )
        volume = positive(row["volume"], "volume", allow_zero=True)
        if not Decimal(low) <= Decimal(opening) <= Decimal(high) or not Decimal(
            low
        ) <= Decimal(close) <= Decimal(high):
            raise ValueError("inconsistent OHLC")
        series.append([timestamp, opening, high, low, close, volume])


def _append_books(markets: dict[str, dict], rows) -> None:
    for row in rows:
        symbol = row["coin"]
        timestamp = utc_ms(row["time"], "book time")
        block_time = row["block_time_ms"]
        if (
            isinstance(block_time, bool)
            or not isinstance(block_time, int)
            or block_time != timestamp
        ):
            raise ValueError("book time differs from block_time_ms")
        number = row["block_number"]
        if isinstance(number, bool) or not isinstance(number, int) or number < 0:
            raise ValueError("invalid block number")
        bids = _level_list(row["bids"], "bids")
        asks = _level_list(row["asks"], "asks")
        if Decimal(bids[0][0]) >= Decimal(asks[0][0]):
            raise ValueError("crossed or locked published book")
        series = markets[symbol]["books"]
        if series and timestamp < series[-1][0]:
            raise ValueError("out-of-order book")
        series.append([timestamp, str(number), bids, asks])


def _append_trades(markets: dict[str, dict], rows) -> None:
    for row in rows:
        symbol = row["coin"]
        timestamp = utc_ms(row["timestamp"], "fill timestamp")
        side = row["side"]
        if side not in ("buy", "sell"):
            raise ValueError("unexpected fill direction")
        price = positive(row["price"], "fill price")
        size = positive(row["size"], "fill size")
        series = markets[symbol]["trades"]
        if series and timestamp < series[-1][0]:
            raise ValueError("out-of-order fill")
        series.append([timestamp, side, price, size])


def project(directory: Path) -> dict:
    """Check every pinned body, then read only allowed fields and row groups."""
    for piece in RANGES:
        verify_range(directory / piece.name, piece)
    markets = {
        symbol: {
            "symbol": symbol,
            "quote": "USDC" if symbol == "HYPE" else "USDT",
            "candles": [],
            "books": [],
            "trades": [],
        }
        for symbol in SYMBOLS
    }
    with (directory / CANDLES.name).open("rb") as source:
        _append_candles(
            markets,
            _rows(
                pq.ParquetFile(source, pre_buffer=False),
                CANDLE_COLUMNS,
                row_group=None,
                time_column="minute",
                lower=BAR_START,
                upper=BAR_END,
                upper_inclusive=False,
                extra={"dex": "hyperliquid", "asset_class": "perp"},
            ),
        )
    with sparse_parquet(directory, BOOK_SIZE, (BOOK_PREFIX, BOOK_FOOTER)) as source:
        reader = pq.ParquetFile(source, pre_buffer=False)
        _ensure_covered(reader, BOOK_COLUMNS, (BOOK_PREFIX, BOOK_FOOTER))
        _append_books(
            markets,
            _rows(
                reader,
                BOOK_COLUMNS,
                row_group=0,
                time_column="time",
                lower=START,
                upper=END,
                upper_inclusive=True,
                extra={"dex": "hyperliquid"},
            ),
        )
    with sparse_parquet(
        directory, FILLS_SIZE, (FILLS_PREFIX, FILLS_CROSSED, FILLS_FOOTER)
    ) as source:
        reader = pq.ParquetFile(source, pre_buffer=False)
        _ensure_covered(
            reader, FILL_COLUMNS, (FILLS_PREFIX, FILLS_CROSSED, FILLS_FOOTER)
        )
        _append_trades(
            markets,
            _rows(
                reader,
                FILL_COLUMNS,
                row_group=0,
                time_column="timestamp",
                lower=START,
                upper=END,
                upper_inclusive=True,
                extra={"dex": "hyperliquid", "asset_class": "perp", "crossed": True},
            ),
        )
    return {
        "revision": REVISION,
        "startMs": START,
        "endMs": END,
        "markets": list(markets.values()),
    }


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python -m tools.reservoir_study INPUT_DIR", file=sys.stderr)
        return 2
    try:
        result = project(Path(args[0]))
        sys.stdout.write(
            json.dumps(result, separators=(",", ":"), ensure_ascii=False) + "\n"
        )
    except (OSError, ValueError, pa.ArrowException) as exc:
        print(f"reservoir study: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
