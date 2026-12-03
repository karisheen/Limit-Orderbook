"""Authored controlled archives; actual codec -> immutable minute/day companion."""

from copy import deepcopy
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
import hashlib
import io
import os
import stat
import zipfile

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from src.market_intelligence.archive import ArchiveSpec, convert
from src.market_intelligence.rollups import (
    DAY_NS,
    MINUTE_NS,
    RollupError,
    build_rollup,
    scan_rollup,
)


EPOCH = date(1970, 1, 1)
AMOUNTS = (
    "native_buy",
    "native_sell",
    "native_unknown",
    "quote_buy",
    "quote_sell",
    "quote_unknown",
)


def ns(day):
    return (day - EPOCH).days * DAY_NS


def check():
    pass


def parent(tmp_path, spec, records, *, name="parent", batch_rows=8192):
    """Records are (event_ns, price, quantity, buyer_maker) for trade products."""
    lines = []
    factor = 1000 if spec.source_time_unit == "us" else 1_000_000
    for index, (event, price, quantity, maker) in enumerate(records, 1):
        native = event // factor
        flag = "true" if maker else "false"
        if spec.product == "aggTrades":
            line = f"{index},{price},{quantity},{index},{index},{native},{flag}"
        else:
            with localcontext() as context:
                context.prec = 80
                quote = Decimal(price) * Decimal(quantity)
            line = f"{index},{price},{quantity},{quote:f},{native},{flag}"
        if spec.leg == "spot":
            line += ",true"
        lines.append(line)
    return parent_body(
        tmp_path, spec, "\n".join(lines) + "\n", name=name, batch_rows=batch_rows
    )


def parent_body(tmp_path, spec, body, *, name="parent", batch_rows=8192):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as container:
        container.writestr(spec.basename[:-4] + ".csv", body)
    checksum = (
        hashlib.sha256(archive.getvalue()).hexdigest().encode()
        + b"  "
        + spec.basename.encode()
        + b"\n"
    )
    archive.seek(0)
    path = tmp_path / f"{name}.parquet"
    meta = convert(spec, archive, checksum, path, batch_rows=batch_rows)
    return path, meta


def build(tmp_path, path, meta, name="rollup"):
    output = tmp_path / f"{name}.parquet"
    result = build_rollup(path, meta, output, check)
    return output, result


def scan(path, start, end, grain="day"):
    return scan_rollup(path, start_ns=start, end_ns=end, grain=grain, check=check)


def total(rows, field):
    return sum(
        (Fraction(row[field]) for row in rows if row[field] is not None), Fraction()
    )


@pytest.mark.parametrize("leg", ["spot", "um"])
@pytest.mark.parametrize("product", ["aggTrades", "trades"])
def test_exact_buy_only_day_zero_sale_and_parent_binding(tmp_path, leg, product):
    spec = ArchiveSpec(leg, product, "2025-01-01")
    path, meta = parent(
        tmp_path, spec, [(spec.start_ns, "100.00000001", "1.00000001", False)]
    )
    with localcontext() as context:
        context.prec = 3
        output, rollup = build(tmp_path, path, meta)
    row = scan(output, spec.start_ns, spec.end_ns)[0]
    assert row["native_buy"] == Decimal("1.00000001")
    assert row["quote_buy"] == Decimal("100.0000010100000001")
    assert (
        row["native_sell"]
        == row["quote_sell"]
        == row["native_unknown"]
        == row["quote_unknown"]
        == 0
    )
    assert row["native_rows"] == row["observed_minutes"] == 1
    assert row["product"] == product and row["leg"] == leg
    assert row["coverage"] == "validated_rows_only"
    assert row["file_complete"] and not row["full_market_coverage"]
    assert row["parent_sha256"] == meta["parquet_sha256"]
    assert row["day_logical_sha256"] == meta["days"]["2025-01-01"]["logical_sha256"]
    assert rollup["key"] == f"rollup:{leg}:{product}:2025-01-01"
    assert rollup["checksum_sha256"] == meta["checksum_sha256"]
    assert rollup["parquet_sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    minute = scan(output, spec.start_ns, spec.start_ns + MINUTE_NS, "minute")[0]
    assert all(minute[field] == row[field] for field in AMOUNTS)
    assert minute["expected_minutes"] == 1 and row["expected_minutes"] == 1440


@pytest.mark.parametrize("leg", ["spot", "um"])
def test_kline_native_rows_are_bars_and_taker_split_not_close_price_volume(
    tmp_path, leg
):
    spec = ArchiveSpec(leg, "1m", "2025-01-01")
    factor = 1000 if spec.source_time_unit == "us" else 1_000_000
    native = spec.start_ns // factor
    close = native + MINUTE_NS // factor - 1
    body = f"{native},2,3,1,2.5,4,{close},8,29,1,2,0\n"
    path, meta = parent_body(tmp_path, spec, body)
    output, _ = build(tmp_path, path, meta)
    day = scan(output, spec.start_ns, spec.end_ns)[0]
    minute = scan(output, spec.start_ns, spec.start_ns + MINUTE_NS, "minute")[0]
    assert day["product"] == "1m"
    assert day["native_rows"] == 1  # Not the 29 reported executions.
    assert [day[field] for field in AMOUNTS] == [
        Decimal(1),
        Decimal(3),
        Decimal(0),
        Decimal(2),
        Decimal(6),
        Decimal(0),
    ]
    assert all(minute[field] == day[field] for field in AMOUNTS)
    assert day["quote_buy"] + day["quote_sell"] == Decimal(
        8
    )  # Not close * volume = 10.


@pytest.mark.parametrize("read_batch_rows,parent_batch_rows", [(1, 2), (4, 4)])
def test_daily_minute_boundaries_gaps_and_cross_batch_conservation(
    tmp_path, monkeypatch, read_batch_rows, parent_batch_rows
):
    from src.market_intelligence import rollups

    monkeypatch.setattr(rollups, "_BATCH_ROWS", read_batch_rows)
    spec = ArchiveSpec("spot", "aggTrades", "2025-01")
    start = spec.start_ns
    records = [
        (start + DAY_NS - 2000, "10", "1", False),
        (start + DAY_NS - 1000, "20", "2", True),
        (start + DAY_NS, "30", "3", False),
        (start + 3 * DAY_NS, "40", "4", True),
    ]
    path, meta = parent(tmp_path, spec, records, batch_rows=parent_batch_rows)
    output, result = build(tmp_path, path, meta)
    days = scan(output, start, start + 4 * DAY_NS)
    assert [row["native_rows"] for row in days] == [2, 1, 0, 1]
    assert [row["observed_minutes"] for row in days] == [1, 1, 0, 1]
    assert days[2]["coverage"] == "missing"
    assert all(days[2][field] is None for field in AMOUNTS)
    assert result["daily_rows"] == 31 and result["minute_rows"] == 44640
    minutes = scan(
        output, start + DAY_NS - MINUTE_NS, start + DAY_NS + MINUTE_NS, "minute"
    )
    assert [row["native_rows"] for row in minutes] == [2, 1]
    for field in AMOUNTS:
        assert total(minutes, field) == total(days[:2], field)
    assert total(days, "native_buy") + total(days, "native_sell") == Fraction(
        meta["sums"]["quantity"]
    )
    assert total(days, "quote_buy") + total(days, "quote_sell") == Fraction(
        meta["sums"]["notional"]
    )
    for day in days:
        complete = scan(output, day["start_ns"], day["end_ns"], "minute")
        assert [row["start_ns"] for row in complete] == list(
            range(day["start_ns"], day["end_ns"], MINUTE_NS)
        )
        assert sum(row["native_rows"] for row in complete) == day["native_rows"]
        assert (
            sum(row["observed_minutes"] for row in complete) == day["observed_minutes"]
        )
        for field in AMOUNTS:
            assert total(complete, field) == total([day], field)
        if not day["native_rows"]:
            assert all(
                row["coverage"] == "missing"
                and all(row[field] is None for field in AMOUNTS)
                for row in complete
            )
    assert scan(output, start + 1, start + DAY_NS) == []
    assert scan(output, start + DAY_NS - MINUTE_NS + 1, start + DAY_NS, "minute") == []
    assert scan(output, start, start + MINUTE_NS - 1, "minute") == []


def test_week_crosses_month_and_year_by_direct_day_sum(tmp_path):
    week_start = ns(date(2024, 12, 30))
    week_end = week_start + 7 * DAY_NS
    amounts = []
    selected = []
    for month in ("2024-12", "2025-01"):
        spec = ArchiveSpec("um", "aggTrades", month)
        events = [
            week_start + offset * DAY_NS
            for offset in range(7)
            if spec.start_ns <= week_start + offset * DAY_NS < spec.end_ns
        ]
        records = [
            (event, "100", str((event - week_start) // DAY_NS + 1), False)
            for event in events
        ]
        path, meta = parent(tmp_path, spec, records, name=month)
        output, _ = build(tmp_path, path, meta, name=f"rollup-{month}")
        selected.extend(scan(output, week_start, week_end))
        amounts.append(Fraction(meta["sums"]["quantity"]))
    assert [row["start_ns"] for row in selected] == [
        week_start + index * DAY_NS for index in range(7)
    ]
    assert total(selected, "native_buy") == sum(amounts) == 28
    assert total(selected, "quote_buy") == 2800
    assert sum(row["native_rows"] for row in selected) == 7


@pytest.fixture(scope="module")
def calendar_year(tmp_path_factory):
    """At most a month of raw authored rows in memory; includes a missing leap day."""
    root = tmp_path_factory.mktemp("rollup-calendar-year")
    result = []
    missing = date(2024, 2, 29)
    for month in range(1, 13):
        spec = ArchiveSpec("um", "trades", f"2024-{month:02d}")
        records = [
            (event, "17", "0.125", False)
            for event in range(spec.start_ns, spec.end_ns, DAY_NS)
            if event != ns(missing)
        ]
        path, meta = parent(root, spec, records, name=f"parent-{month}")
        output, rollup = build(root, path, meta, name=f"rollup-{month}")
        result.append((output, rollup, meta))
    return result


def test_true_calendar_year_conserves_selected_parent_sums_with_missing_day(
    calendar_year,
):
    start, end = ns(date(2024, 1, 1)), ns(date(2025, 1, 1))
    buy = quote = Fraction()
    parent_buy = parent_quote = Fraction()
    seen = rows = 0
    missing = []
    for path, _, parent_meta in calendar_year:
        days = scan(path, start, end)
        seen += len(days)
        rows += sum(day["native_rows"] for day in days)
        buy += total(days, "native_buy")
        quote += total(days, "quote_buy")
        parent_buy += Fraction(parent_meta["sums"]["quantity"])
        parent_quote += Fraction(parent_meta["sums"]["notional"])
        missing.extend(day for day in days if day["coverage"] == "missing")
    assert seen == 366 and rows == 365
    assert buy == parent_buy == Fraction(365, 8)
    assert quote == parent_quote == Fraction(365 * 17, 8)
    assert [day["start_ns"] for day in missing] == [ns(date(2024, 2, 29))]
    assert all(missing[0][field] is None for field in AMOUNTS)
    assert missing[0]["full_market_coverage"] is False
    # Incomplete calendar boundaries never leak an adjacent completed day.
    assert scan(calendar_year[0][0], start + 1, start + DAY_NS) == []


def test_source_revision_changes_parent_and_semantic_day_binding(tmp_path):
    spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
    old_path, old_meta = parent(
        tmp_path, spec, [(spec.start_ns, "100", "1", False)], name="old"
    )
    new_path, new_meta = parent(
        tmp_path, spec, [(spec.start_ns, "101", "1", False)], name="new"
    )
    old_output, old = build(tmp_path, old_path, old_meta, name="old-rollup")
    new_output, new = build(tmp_path, new_path, new_meta, name="new-rollup")
    assert old["parent_sha256"] != new["parent_sha256"]
    assert old["source_sha256"] != new["source_sha256"]
    assert old["days"] != new["days"]
    assert old["parquet_sha256"] != new["parquet_sha256"]
    assert scan(old_output, spec.start_ns, spec.end_ns)[0]["quote_buy"] == 100
    assert scan(new_output, spec.start_ns, spec.end_ns)[0]["quote_buy"] == 101


@pytest.mark.parametrize(
    "damage", ["bytes", "logical", "day", "sum", "source", "proof"]
)
def test_parent_byte_semantic_and_sum_rejections_leave_no_companion(tmp_path, damage):
    spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
    path, original = parent(tmp_path, spec, [(spec.start_ns, "100", "1", False)])
    meta = deepcopy(original)
    if damage == "bytes":
        with path.open("ab") as stream:
            stream.write(b"changed")
    elif damage == "logical":
        meta["logical_sha256"] = "0" * 64
    elif damage == "day":
        meta["days"][spec.period]["logical_sha256"] = "0" * 64
    elif damage == "sum":
        meta["sums"]["quantity"] = "2.00000000"
    elif damage == "source":
        meta["source_sha256"] = "0" * 64
    else:
        meta["full_readback"] = False
    output = tmp_path / "rollup.parquet"
    with pytest.raises(RollupError):
        build_rollup(path, meta, output, check)
    assert not output.exists()


def test_exact_decimal_overflow_is_rejected_even_when_physical_hash_matches(tmp_path):
    spec = ArchiveSpec("um", "aggTrades", "2025-01-01")
    path, meta = parent(
        tmp_path,
        spec,
        [(spec.start_ns, "9999999999.99999999", "9999999999.99999999", False)],
    )
    table = pq.read_table(path)
    forged = tmp_path / "overflow.parquet"
    pq.write_table(pa.concat_tables([table] * 101), forged, row_group_size=101)
    meta = {
        **meta,
        "rows": 101,
        "row_groups": 1,
        "parquet_sha256": hashlib.sha256(forged.read_bytes()).hexdigest(),
        "parquet_bytes": forged.stat().st_size,
    }
    output = tmp_path / "rollup.parquet"
    with pytest.raises(RollupError, match="overflow"):
        build_rollup(forged, meta, output, check)
    assert not output.exists()


def test_private_permissions_no_overwrite_and_cancellation_cleanup(tmp_path):
    spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
    path, meta = parent(tmp_path, spec, [(spec.start_ns, "100", "1", False)])
    previous = os.umask(0o022)
    try:
        output, _ = build(tmp_path, path, meta)
    finally:
        os.umask(previous)
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    saved = output.read_bytes()
    with pytest.raises(RollupError, match="exists"):
        build_rollup(path, meta, output, check)
    assert output.read_bytes() == saved
    cancelled = tmp_path / "cancelled.parquet"

    def cancel_after_create():
        if cancelled.exists():
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        build_rollup(path, meta, cancelled, cancel_after_create)
    assert not cancelled.exists()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == meta["parquet_sha256"]


def test_observed_zero_volume_kline_is_not_missing_minute(tmp_path):
    spec = ArchiveSpec("um", "1m", "2025-01-01")
    native = spec.start_ns // 1_000_000
    path, meta = parent_body(
        tmp_path, spec, f"{native},2,3,1,2,0,{native + 59999},0,0,0,0,0\n"
    )
    output, _ = build(tmp_path, path, meta)
    first, second = scan(output, spec.start_ns, spec.start_ns + 2 * MINUTE_NS, "minute")
    assert first["native_rows"] == first["observed_minutes"] == 1
    assert all(first[field] == Decimal(0) for field in AMOUNTS)
    assert first["coverage"] == "validated_rows_only"
    assert second["native_rows"] == second["observed_minutes"] == 0
    assert all(second[field] is None for field in AMOUNTS)
    assert second["coverage"] == "missing"


@pytest.mark.parametrize(
    "field,value,index,error",
    [
        ("start_ns", 0, 100, "bin boundary"),
        ("native_rows", -1, 100, "observation counts"),
        ("observed_minutes", 1, 100, "observation counts"),
        ("native_rows", 1, 100, "observation state"),
        ("native_buy", Decimal(0), 100, "amount state"),
        ("native_buy", None, 0, "amount state"),
        ("native_buy", Decimal(-1), 0, "amount state"),
        ("day_logical_sha256", "f" * 64, 100, "day provenance"),
    ],
)
def test_minute_scan_validates_entire_group_before_selecting_window(
    tmp_path, field, value, index, error
):
    spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
    path, meta = parent(tmp_path, spec, [(spec.start_ns, "10", "1", False)])
    output, _ = build(tmp_path, path, meta)
    with pq.ParquetFile(output) as parquet:
        daily = parquet.read_row_group(0)
        minutes = parquet.read_row_group(1)
    values = minutes[field].to_pylist()
    values[index] = value
    minutes = minutes.set_column(
        minutes.schema.get_field_index(field),
        minutes.schema.field(field),
        pa.array(values, type=minutes.schema.field(field).type),
    )
    damaged = tmp_path / "damaged.parquet"
    with pq.ParquetWriter(damaged, daily.schema, write_page_checksum=True) as writer:
        writer.write_table(daily)
        writer.write_table(minutes)
    # The malformed cell can be outside the requested, otherwise-valid minute.
    with pytest.raises(RollupError, match=error):
        scan(
            damaged, spec.start_ns + MINUTE_NS, spec.start_ns + 2 * MINUTE_NS, "minute"
        )
