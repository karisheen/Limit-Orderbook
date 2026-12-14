"""Authored, offline vectors for the pinned Reservoir projection (not observations)."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from tools import reservoir_study as study


DAY = datetime(2026, 11, 17, tzinfo=timezone.utc)
T0 = DAY + timedelta(hours=4, minutes=6)
TEND = DAY + timedelta(hours=4, minutes=10, seconds=30)


def _book(
    time, *, coin="BTC", dex="hyperliquid", bids=None, asks=None, block_time_ms=None
):
    ms = int(time.timestamp() * 1000)
    return {
        "coin": coin,
        "dex": dex,
        "time": time.replace(tzinfo=None),
        "block_time_ms": ms if block_time_ms is None else block_time_ms,
        "block_number": 12345678901234567890,
        "bids": bids if bids is not None else [{"px": "99.00", "sz": "1.2300", "n": 2}],
        "asks": asks if asks is not None else [{"px": "101.00", "sz": "0.500", "n": 1}],
        "account": "private-authored-placeholder",
    }


def _fill(
    time,
    *,
    coin="BTC",
    dex="hyperliquid",
    asset_class="perp",
    crossed=True,
    side="buy",
    price="100.0000000000",
    size="0.2500000000",
):
    return {
        "coin": coin,
        "dex": dex,
        "asset_class": asset_class,
        "price": Decimal(price),
        "size": Decimal(size),
        "side": side,
        "timestamp": time,
        "crossed": crossed,
        "wallet": "private-authored-placeholder",
        "trade_id": "unpublished-id",
    }


def _candle(time, *, coin="BTC", dex="hyperliquid", asset_class="perp"):
    return {
        "minute": time,
        "dex": dex,
        "asset_class": asset_class,
        "coin": coin,
        "open": Decimal("100.1000000000"),
        "high": Decimal("102.0000000000"),
        "low": Decimal("99.0000000000"),
        "close": Decimal("101.2300000000"),
        "volume": Decimal("0.0000000000"),
        "unpublished": "forbidden",
    }


BOOK_SCHEMA = pa.schema(
    [
        ("coin", pa.string()),
        ("dex", pa.string()),
        ("time", pa.timestamp("us")),
        ("block_time_ms", pa.int64()),
        ("block_number", pa.uint64()),
        (
            "bids",
            pa.list_(
                pa.struct(
                    [("px", pa.string()), ("sz", pa.string()), ("n", pa.uint32())]
                )
            ),
        ),
        (
            "asks",
            pa.list_(
                pa.struct(
                    [("px", pa.string()), ("sz", pa.string()), ("n", pa.uint32())]
                )
            ),
        ),
        ("account", pa.string()),
    ]
)
FILL_SCHEMA = pa.schema(
    [
        ("coin", pa.string()),
        ("dex", pa.string()),
        ("asset_class", pa.string()),
        ("price", pa.decimal128(20, 10)),
        ("size", pa.decimal128(20, 10)),
        ("side", pa.string()),
        ("timestamp", pa.timestamp("ms", tz="UTC")),
        ("crossed", pa.bool_()),
        ("wallet", pa.string()),
        ("trade_id", pa.string()),
    ]
)
CANDLE_SCHEMA = pa.schema(
    [
        ("minute", pa.timestamp("us", tz="UTC")),
        ("dex", pa.string()),
        ("asset_class", pa.string()),
        ("coin", pa.string()),
        *(
            (field, pa.decimal128(38 if field == "volume" else 20, 10))
            for field in ("open", "high", "low", "close", "volume")
        ),
        ("unpublished", pa.string()),
    ]
)


def _pinned_test_ranges(tmp_path, monkeypatch, books, fills, candles):
    """Replace only expected bytes with hashes of local authored Parquet fixtures."""
    book_path, fill_path, candle_path = (
        tmp_path / "book-prefix",
        tmp_path / "fills-prefix",
        tmp_path / "candles.parquet",
    )
    pq.write_table(
        pa.Table.from_pylist(books, schema=BOOK_SCHEMA),
        book_path,
        row_group_size=len(books) - 1,
    )
    pq.write_table(
        pa.Table.from_pylist(fills, schema=FILL_SCHEMA),
        fill_path,
        row_group_size=len(fills) - 1,
    )
    pq.write_table(
        pa.Table.from_pylist(candles, schema=CANDLE_SCHEMA),
        candle_path,
        row_group_size=2,
    )
    book_size, fill_size = book_path.stat().st_size, fill_path.stat().st_size
    (tmp_path / "book-footer").write_bytes(b"")
    (tmp_path / "crossed").write_bytes(b"")
    (tmp_path / "fills-footer").write_bytes(b"")

    def pin(name, offset=0):
        body = (tmp_path / name).read_bytes()
        return study.Range(name, len(body), hashlib.sha256(body).hexdigest(), offset)

    specs = (
        pin("candles.parquet"),
        pin("book-prefix"),
        pin("book-footer", book_size),
        pin("fills-prefix"),
        pin("crossed"),
        pin("fills-footer", fill_size),
    )
    monkeypatch.setattr(study, "RANGES", specs)
    (
        study_candle,
        study_book,
        study_book_footer,
        study_fill,
        study_crossed,
        study_fill_footer,
    ) = specs
    monkeypatch.setattr(study, "CANDLES", study_candle)
    monkeypatch.setattr(study, "BOOK_PREFIX", study_book)
    monkeypatch.setattr(study, "BOOK_FOOTER", study_book_footer)
    monkeypatch.setattr(study, "FILLS_PREFIX", study_fill)
    monkeypatch.setattr(study, "FILLS_CROSSED", study_crossed)
    monkeypatch.setattr(study, "FILLS_FOOTER", study_fill_footer)
    monkeypatch.setattr(study, "BOOK_SIZE", book_size)
    monkeypatch.setattr(study, "FILLS_SIZE", fill_size)


def test_project_filters_boundary_and_publishes_only_allowed_fields(
    tmp_path, monkeypatch
):
    books = [
        _book(T0 - timedelta(milliseconds=1)),
        _book(T0),
        _book(TEND, bids=[{"px": "98.000", "sz": "2.00", "n": 1}]),
        _book(TEND, coin="XRP"),
        _book(TEND, dex="other"),
        _book(TEND + timedelta(milliseconds=1)),
        _book(T0, bids=[]),  # row group 1 must never be read
    ]
    fills = [
        _fill(T0 - timedelta(milliseconds=1)),
        _fill(T0),
        _fill(T0, side="sell", price="99", size="0.5"),
        _fill(TEND),
        _fill(TEND, crossed=False),
        _fill(TEND, asset_class="spot"),
        _fill(TEND, dex="other"),
        _fill(TEND, coin="XRP"),
        _fill(TEND + timedelta(milliseconds=1)),
        _fill(T0, side="invalid"),  # row group 1 must never be read
    ]
    candles = [
        _candle(DAY + timedelta(minutes=39)),
        _candle(DAY + timedelta(minutes=40)),
        _candle(DAY + timedelta(hours=4, minutes=9)),
        _candle(DAY + timedelta(hours=4, minutes=10)),
        _candle(DAY + timedelta(minutes=41), coin="XRP"),
        _candle(DAY + timedelta(minutes=41), asset_class="spot"),
    ]
    _pinned_test_ranges(tmp_path, monkeypatch, books, fills, candles)
    result = study.project(tmp_path)
    assert set(result) == {"revision", "startMs", "endMs", "markets"}
    assert result["revision"] == study.REVISION
    assert [market["symbol"] for market in result["markets"]] == list(study.SYMBOLS)
    assert [market["quote"] for market in result["markets"]] == [
        "USDT",
        "USDT",
        "USDT",
        "USDC",
        "USDT",
        "USDT",
    ]
    btc = result["markets"][0]
    assert set(btc) == {"symbol", "quote", "candles", "books", "trades"}
    assert [bar[0] for bar in btc["candles"]] == [
        study.BAR_START,
        study.BAR_END - 60_000,
    ]
    assert btc["candles"][0][1:] == ["100.1", "102", "99", "101.23", "0"]
    assert btc["books"] == [
        [
            study.START,
            "12345678901234567890",
            [["99.00", "1.2300", 2]],
            [["101.00", "0.500", 1]],
        ],
        [
            study.END,
            "12345678901234567890",
            [["98.000", "2.00", 1]],
            [["101.00", "0.500", 1]],
        ],
    ]
    assert btc["trades"] == [
        [study.START, "buy", "100", "0.25"],
        [study.START, "sell", "99", "0.5"],
        [study.END, "buy", "100", "0.25"],
    ]
    assert all(
        not market["books"] and not market["trades"] and not market["candles"]
        for market in result["markets"][1:]
    )
    encoded = json.dumps(result, separators=(",", ":"))
    assert "wallet" not in encoded and "trade_id" not in encoded
    assert "account" not in encoded and "unpublished" not in encoded


def test_range_rejects_same_length_modified_body(tmp_path):
    body = b"verified authored bytes"
    source = tmp_path / "body"
    source.write_bytes(body)
    spec = study.Range("body", len(body), hashlib.sha256(body).hexdigest())
    study.verify_range(source, spec)
    source.write_bytes(b"V" + body[1:])
    with pytest.raises(ValueError, match="SHA256 mismatch"):
        study.verify_range(source, spec)


def test_all_six_ranges_verified_before_parquet_is_opened(tmp_path, monkeypatch):
    for piece in study.RANGES:
        (tmp_path / piece.name).write_bytes(b"x")

    def fail_if_parquet_opened(*args, **kwargs):
        raise AssertionError("unverified file reached Parquet reader")

    monkeypatch.setattr(study.pq, "ParquetFile", fail_if_parquet_opened)
    with pytest.raises(ValueError, match="range length"):
        study.project(tmp_path)
    assert study.main([str(tmp_path)]) == 1


@pytest.mark.parametrize(
    "mutate,match",
    [
        (lambda row: row.update(block_time_ms=study.START + 1), "block_time_ms"),
        (lambda row: row.update(bids=[]), "1–20"),
        (lambda row: row.update(bids=[{"px": "102", "sz": "1", "n": 1}]), "crossed"),
        (lambda row: row.update(bids=[{"px": "99", "sz": "0", "n": 1}]), "magnitude"),
        (
            lambda row: row.update(bids=[{"px": "9.9e1", "sz": "1", "n": 1}]),
            "fixed-point",
        ),
        (
            lambda row: row.update(bids=[{"px": "99", "sz": "1", "n": 1}] * 2),
            "unordered",
        ),
    ],
)
def test_book_rejects_invalid_timestamp_and_depth(mutate, match):
    row = _book(T0)
    mutate(row)
    with pytest.raises(ValueError, match=match):
        study._append_books({"BTC": {"books": []}}, [row])


@pytest.mark.parametrize(
    "side,price,size,match",
    [
        ("maker", "100", "1", "direction"),
        ("buy", "0", "1", "magnitude"),
        ("buy", "100", "-1", "magnitude"),
        ("sell", "NaN", "1", "magnitude"),
    ],
)
def test_fill_rejects_invalid_side_and_nonpositive_decimals(side, price, size, match):
    row = _fill(T0, side=side, price=price, size=size)
    with pytest.raises(ValueError, match=match):
        study._append_trades({"BTC": {"trades": []}}, [row])


def test_ordering_rejects_backwards_but_preserves_equal_timestamp():
    markets = {"BTC": {"trades": [], "books": [], "candles": []}}
    study._append_trades(markets, [_fill(T0), _fill(T0, side="sell")])
    assert [trade[1] for trade in markets["BTC"]["trades"]] == ["buy", "sell"]
    with pytest.raises(ValueError, match="out-of-order fill"):
        study._append_trades(markets, [_fill(T0 - timedelta(milliseconds=1))])
    study._append_books(markets, [_book(T0), _book(T0)])
    with pytest.raises(ValueError, match="out-of-order book"):
        study._append_books(markets, [_book(T0 - timedelta(milliseconds=1))])
    study._append_candles(markets, [_candle(DAY + timedelta(minutes=40))])
    with pytest.raises(ValueError, match="duplicate"):
        study._append_candles(markets, [_candle(DAY + timedelta(minutes=40))])


def test_sparse_column_outside_verified_bytes_is_rejected(tmp_path):
    table = pa.Table.from_pylist([_book(T0)], schema=BOOK_SCHEMA)
    file = tmp_path / "book.parquet"
    pq.write_table(table, file)
    with file.open("rb") as source:
        reader = pq.ParquetFile(source, pre_buffer=False)
        with pytest.raises(ValueError, match="outside verified ranges"):
            study._ensure_covered(
                reader, study.BOOK_COLUMNS, (study.Range("partial", 4, "unused"),)
            )


def test_source_timestamps_reject_submillisecond_and_non_utc():
    with pytest.raises(ValueError, match="submillisecond"):
        study.utc_ms(T0 + timedelta(microseconds=1), "timestamp")
    with pytest.raises(ValueError, match="not UTC"):
        study.utc_ms(T0.astimezone(timezone(timedelta(hours=1))), "timestamp")


def test_invalid_ohlc_rejected_without_filling_missing_minutes():
    markets = {"BTC": {"candles": []}}
    study._append_candles(
        markets,
        [
            _candle(DAY + timedelta(minutes=40)),
            _candle(DAY + timedelta(minutes=43)),
        ],
    )
    assert [bar[0] for bar in markets["BTC"]["candles"]] == [
        study.BAR_START,
        study.BAR_START + 180_000,
    ]
    bad = _candle(DAY + timedelta(minutes=44))
    bad["low"] = Decimal("103")
    with pytest.raises(ValueError, match="OHLC"):
        study._append_candles(markets, [bad])
