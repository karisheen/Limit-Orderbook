"""Authored synthetic archives only; these are not observations of venue data."""

import hashlib
import io
import zipfile
from dataclasses import FrozenInstanceError
from decimal import Decimal, localcontext
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from src.market_intelligence.archive import ArchiveError, ArchiveSpec, convert


SPOT = "7,93576.00000000,0.00136000,42,42,1735689600000000,False,True\n"
UM = "7,93576.00,0.00136000,42,42,1735689600000,false\n"
HEAD = "agg_trade_id,price,quantity,first_trade_id,last_trade_id,transact_time,is_buyer_maker\n"


def packed(spec, body, *, name=None, extra=False, zip64=False):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        if zip64:
            with z.open(
                name or spec.basename[:-4] + ".csv", "w", force_zip64=True
            ) as member:
                member.write(body.encode("ascii"))
        else:
            z.writestr(name or spec.basename[:-4] + ".csv", body)
        if extra:
            z.writestr("unexpected.txt", "x")
    checksum = (
        hashlib.sha256(archive.getvalue()).hexdigest().encode()
        + b"  "
        + spec.basename.encode()
        + b"\n"
    )
    archive.seek(0)
    return archive, checksum


def run(body=SPOT, *, spec=None, **kwargs):
    spec = spec or ArchiveSpec("spot", "aggTrades", "2025-01-01")
    archive, checksum = packed(spec, body)
    destination = io.BytesIO()
    meta = convert(spec, archive, checksum, destination, **kwargs)
    return meta, pq.read_table(destination).to_pylist()


def test_spec_is_frozen_and_validates_calendar_bounds():
    spec = ArchiveSpec("spot", "1m", "2024-02")
    assert spec.basename == "BTCUSDT-1m-2024-02.zip"
    assert (spec.end_ns - spec.start_ns) // 86_400_000_000_000 == 29
    with pytest.raises(FrozenInstanceError):
        spec.leg = "um"
    for period in ("2025-02-29", "2025-13", "2025-1-01", "1969-12", "9999-12"):
        with pytest.raises(ArchiveError):
            ArchiveSpec("spot", "trades", period)
    for leg, product in (("cm", "trades"), ("spot", "5m")):
        with pytest.raises(ArchiveError):
            ArchiveSpec(leg, product, "2025-01-01")


@pytest.mark.parametrize("leg", ["spot", "um"])
@pytest.mark.parametrize("product", ["aggTrades", "trades", "1m"])
@pytest.mark.parametrize("period", ["2025-01-01", "2025-01"])
def test_all_six_products_daily_monthly_full_schema(leg, product, period):
    spec = ArchiveSpec(leg, product, period)
    native = 1735689600000000 if leg == "spot" else 1735689600000
    step = 60_000_000 if leg == "spot" else 60_000
    if product == "aggTrades":
        body = SPOT if leg == "spot" else HEAD + UM
    elif product == "trades":
        body = f"7,93576.00000000,0.00136000,127.26336000,{native},false" + (
            ",True\n" if leg == "spot" else "\n"
        )
    else:
        body = f"{native},2.00,3.00,1.00,2.50,4.00,{native + step - 1},8.00,2,1.00,2.00,0\n"
    meta, rows = run(body, spec=spec, batch_rows=1)
    assert meta["rows"] == 1
    assert meta["full_readback"] and meta["crc_verified"]
    assert meta["readback_sha256"] == meta["proof_sha256"]
    assert rows[0]["event_ns"] == 1735689600000000000
    assert rows[0]["source_values"] == body.splitlines()[-1].split(",")
    assert meta["source_time_unit"] == ("us" if leg == "spot" else "ms")
    if product == "1m":
        assert rows[0]["buy_volume"] == Decimal("1")
        assert rows[0]["ignore"] == Decimal("0")
        assert rows[0]["source_close_time"] == native + step - 1
        assert rows[0]["trade_count"] == 2
    else:
        assert rows[0]["price"] == Decimal("93576")
        assert rows[0]["notional"] == Decimal("127.2633600000000000")
        if product == "trades":
            assert rows[0]["quote_quantity"] == Decimal("127.26336")


def test_spot_2025_unit_switch_and_um_stays_milliseconds():
    old = ArchiveSpec("spot", "aggTrades", "2024-12-31")
    meta, _ = run(SPOT.replace("1735689600000000", "1735603200000"), spec=old)
    assert meta["source_time_unit"] == "ms"
    with pytest.raises(ArchiveError, match="timestamp unit/date"):
        run(SPOT.replace("1735689600000000", "1735689600000"))
    with pytest.raises(ArchiveError, match="timestamp unit/date"):
        run(
            UM.replace("1735689600000", "1735689600000000"),
            spec=ArchiveSpec("um", "aggTrades", "2025-01-01"),
        )


@pytest.mark.parametrize("timestamp", ["1735689599999999", "1735776000000000"])
def test_day_bounds_are_half_open(timestamp):
    with pytest.raises(ArchiveError, match="timestamp unit/date"):
        run(SPOT.replace("1735689600000000", timestamp))


@pytest.mark.parametrize(
    "change,reason",
    [
        (lambda text: text, "identical duplicate"),
        (lambda text: text.replace("0.00136000", "0.00272000"), "duplicate conflict"),
        (lambda text: text.replace("True", "False"), "duplicate conflict"),
        (lambda text: text.replace("7,93576", "9,93576"), "hole"),
        (lambda text: text.replace("7,93576", "6,93576"), "regression"),
    ],
)
def test_id_duplicates_conflicts_and_holes(change, reason):
    with pytest.raises(ArchiveError, match=reason):
        run(SPOT + change(SPOT))


@pytest.mark.parametrize(
    "text", ["0", "-1", "1e-8", "0.000000001", "10000000000", "NaN", "+1"]
)
def test_exact_decimal_rejections(text):
    with pytest.raises(ArchiveError, match="decimal|nonpositive"):
        run(SPOT.replace("0.00136000", text))


def test_decimal_context_does_not_round_products_or_sums():
    with localcontext() as context:
        context.prec = 6
        meta, rows = run(
            SPOT.replace("93576.00000000", "9999999999.99999999").replace(
                "0.00136000", "9999999999.99999999"
            )
        )
    assert rows[0]["notional"] == Decimal("99999999999999999800.0000000000000001")
    assert meta["sums"]["notional"] == "99999999999999999800.0000000000000001"


def test_exact_notional_sum_overflow_is_rejected_and_stream_rolled_back():
    spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
    body = "".join(
        f"{i},9999999999.99999999,9999999999.99999999,{i},{i},1735689600000000,True,True\n"
        for i in range(101)
    )
    archive, checksum = packed(spec, body)
    destination = io.BytesIO()
    with pytest.raises(ArchiveError, match="sum.*overflow"):
        convert(spec, archive, checksum, destination, batch_rows=3)
    assert not destination.getvalue()
    assert not destination.closed


@pytest.mark.parametrize(
    "change",
    [
        lambda row: row.rstrip() + ",extra\n",
        lambda row: row.replace(",False,True", ",false,1"),
        lambda row: "id,price,quantity,first,last,time,maker,best\n" + row,
        lambda row: row + HEAD,
        lambda row: row.replace(",42,42,", ",43,42,"),
    ],
)
def test_full_schema_drift_rejected(change):
    with pytest.raises(ArchiveError):
        run(change(SPOT))


def test_daily_monthly_logical_hashes_ignore_headers_and_source_row_offsets():
    daily, _ = run(SPOT)
    monthly, _ = run(
        HEAD.rstrip() + ",is_best_match\n" + SPOT,
        spec=ArchiveSpec("spot", "aggTrades", "2025-01"),
    )
    assert daily["days"]["2025-01-01"] == monthly["days"]["2025-01-01"]
    assert daily["logical_sha256"] == monthly["logical_sha256"]
    assert daily["proof_sha256"] != monthly["proof_sha256"]
    assert monthly["days"]["2025-01-02"]["rows"] == 0
    assert monthly["days"]["2025-01-02"]["first_id"] is None
    assert monthly["header"]["present"]
    assert not daily["header"]["present"]


def test_logical_hash_covers_nonprimary_fields_but_proof_preserves_lexemes():
    original, _ = run(SPOT)
    best_changed, _ = run(SPOT.replace("True", "False"))
    lexeme_changed, _ = run(SPOT.replace("93576.00000000", "93576"))
    assert original["logical_sha256"] != best_changed["logical_sha256"]
    assert original["logical_sha256"] == lexeme_changed["logical_sha256"]
    assert original["proof_sha256"] != lexeme_changed["proof_sha256"]
    spec = ArchiveSpec("um", "trades", "2025-01-01")
    row = "7,2,3,6.00,1735689600000,false\n"
    a, _ = run(row, spec=spec)
    b, _ = run(row.replace("6.00", "6.01"), spec=spec)
    assert a["logical_sha256"] != b["logical_sha256"]


def test_per_day_seam_endpoints_and_um_raw_span_is_only_diagnostic():
    spec = ArchiveSpec("um", "aggTrades", "2025-01")
    second = (
        UM.replace("7,93576", "8,93576")
        .replace(",42,42,", ",40,50,")
        .replace("1735689600000", "1735776000000")
    )
    meta, _ = run(UM + second, spec=spec)
    assert meta["days"]["2025-01-01"]["last_id"] == 7
    assert meta["days"]["2025-01-02"]["first_id"] == 8
    assert meta["days"]["2025-01-02"]["first_constituent_id"] == 40
    assert meta["continuity"]["raw_id_overlap_runs"] == 1
    assert not meta["continuity"]["neighbor_seams_verified"]


@pytest.mark.parametrize("kind", ["digest", "name", "bare", "multiple", "huge"])
def test_sidecars_are_exact_named_single_records(kind):
    spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
    archive, checksum = packed(spec, SPOT)
    if kind == "digest":
        checksum = b"0" * 64 + checksum[64:]
    elif kind == "name":
        checksum = checksum.replace(spec.basename.encode(), b"wrong.zip")
    elif kind == "bare":
        checksum = checksum[:64]
    elif kind == "multiple":
        checksum *= 2
    else:
        checksum = b"x" * 4097
    out = io.BytesIO()
    with pytest.raises(ArchiveError, match="SHA256|checksum"):
        convert(spec, archive, checksum, out)
    assert not out.getvalue()


@pytest.mark.parametrize("kwargs", [{"name": "../bad.csv"}, {"extra": True}])
def test_only_one_exact_member_is_allowed(kwargs):
    spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
    archive, checksum = packed(spec, SPOT, **kwargs)
    with pytest.raises(ArchiveError, match="member"):
        convert(spec, archive, checksum, io.BytesIO())


def test_zip64_streams_remain_open_and_input_position_is_preserved():
    spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
    archive, checksum = packed(spec, SPOT, zip64=True)
    archive.seek(5)
    out = io.BytesIO()
    assert convert(spec, archive, checksum, out)["rows"] == 1
    assert archive.tell() == 5
    assert not archive.closed and not out.closed
    assert pq.read_table(out)["id"].to_pylist() == [7]


def test_crc_corruption_fails_even_with_matching_sha256():
    spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED) as z:
        z.writestr(spec.basename[:-4] + ".csv", SPOT)
    damaged = archive.getvalue().replace(b"93576.00000000", b"93577.00000000")
    checksum = (
        hashlib.sha256(damaged).hexdigest().encode() + b"  " + spec.basename.encode()
    )
    with pytest.raises(ArchiveError, match="CRC"):
        convert(spec, io.BytesIO(damaged), checksum, io.BytesIO())


@pytest.mark.parametrize(
    "kwargs,reason",
    [
        ({"max_rows": 1}, "row count"),
        ({"max_decoded_bytes": 10}, "decoded byte"),
        ({"max_row_bytes": 10}, "row byte"),
        ({"max_archive_bytes": 10}, "archive byte"),
        ({"batch_rows": 65537}, "hard cap"),
        ({"max_batch_bytes": 10}, "batch byte"),
    ],
)
def test_resource_budgets_are_enforced(kwargs, reason):
    with pytest.raises(ArchiveError, match=reason):
        run(SPOT + SPOT.replace("7,93576", "8,93576"), **kwargs)


def test_byte_budget_flushes_batches_without_losing_rows():
    meta, rows = run(
        SPOT + SPOT.replace("7,93576", "8,93576"),
        max_batch_bytes=len(SPOT),
        batch_rows=10,
    )
    assert [row["id"] for row in rows] == [7, 8]
    assert meta["row_groups"] == 2


def test_existing_path_or_nonempty_stream_is_never_changed(tmp_path: Path):
    spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
    archive, checksum = packed(spec, SPOT)
    path = tmp_path / "existing.parquet"
    path.write_bytes(b"caller-owned")
    stream = io.BytesIO(b"caller-owned")
    for destination in (path, stream):
        with pytest.raises(ArchiveError, match="must not exist|must be empty"):
            convert(spec, archive, checksum, destination)
    assert path.read_bytes() == stream.getvalue() == b"caller-owned"


def test_path_conversion_and_failed_new_path_cleanup(tmp_path: Path):
    spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
    archive, checksum = packed(spec, SPOT)
    source = tmp_path / spec.basename
    source.write_bytes(archive.getvalue())
    destination = tmp_path / "new.parquet"
    meta = convert(spec, source, checksum, destination)
    assert (
        hashlib.sha256(destination.read_bytes()).hexdigest() == meta["parquet_sha256"]
    )
    invalid, checksum = packed(spec, SPOT + SPOT)
    source.write_bytes(invalid.getvalue())
    failed = tmp_path / "failed.parquet"
    with pytest.raises(ArchiveError, match="duplicate"):
        convert(spec, source, checksum, failed)
    assert not failed.exists()


@pytest.mark.parametrize(
    "replacement",
    [
        ("1735689659999999", "1735689660000000"),
        (",4.00,", ",0.00,"),
        (",3.00,1.00,", ",1.50,1.00,"),
        (",2.00,0\n", ",9.00,0\n"),
    ],
)
def test_kline_close_bounds_and_full_schema_constraints(replacement):
    body = "1735689600000000,2.00,3.00,1.00,2.50,4.00,1735689659999999,8.00,2,1.00,2.00,0\n"
    with pytest.raises(ArchiveError):
        run(body.replace(*replacement), spec=ArchiveSpec("spot", "1m", "2025-01-01"))


def test_um_raw_sparse_ids_and_sixteen_digit_quote_lexemes_are_preserved():
    spec = ArchiveSpec("um", "trades", "2025-01-01")
    body = "7,2,3,6.0000000000000001,1735689600000,false\n"
    meta, rows = run(body + body.replace("7,2,3", "9,2,3"), spec=spec)
    assert rows[0]["quote_quantity"] == Decimal("6.0000000000000001")
    assert meta["sums"]["quote_quantity"] == "12.0000000000000002"
    assert meta["continuity"]["id_holes"] == 1
    assert rows[1]["id"] == 9
    with pytest.raises(ArchiveError, match="scale"):
        run(body.replace("6.0000000000000001", "6.00000000000000001"), spec=spec)


def test_published_quote_sum_overflow_is_rejected():
    spec = ArchiveSpec("um", "trades", "2025-01-01")
    body = "7,2,3,9999999999999999999999.0000000000000000,1735689600000,false\n"
    with pytest.raises(ArchiveError, match="quote_quantity.*sum.*overflow"):
        run(body + body.replace("7,2,3", "8,2,3"), spec=spec)


def test_readback_checks_original_tokens_not_just_primary_fields(monkeypatch):
    import pyarrow as pa
    from src.market_intelligence import archive as codec

    original = codec.pq.ParquetFile

    class AlteredReadback:
        def __init__(self, *args, **kwargs):
            self.reader = original(*args, **kwargs)
            self.schema_arrow = self.reader.schema_arrow
            self.num_row_groups = self.reader.num_row_groups

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.reader.close()

        def iter_batches(self, **kwargs):
            for batch in self.reader.iter_batches(**kwargs):
                records = batch.to_pylist()
                records[0]["source_values"][1] = "93576"
                yield pa.RecordBatch.from_pylist(records, schema=batch.schema)

    monkeypatch.setattr(codec.pq, "ParquetFile", AlteredReadback)
    with pytest.raises(ArchiveError, match="readback mismatch"):
        run()


def test_zip64_end_directory_is_supported():
    import struct

    spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
    archive, _ = packed(spec, SPOT)
    data = archive.getvalue()
    end = len(data) - 22
    fields = list(struct.unpack("<4s4H2IH", data[end:]))
    zip64 = struct.pack(
        "<4sQ2H2I4Q", b"PK\x06\x06", 44, 45, 45, 0, 0, 1, 1, fields[5], fields[6]
    )
    locator = struct.pack("<4sIQI", b"PK\x06\x07", 0, end, 1)
    fields[3] = fields[4] = 65535
    fields[5] = fields[6] = 0xFFFFFFFF
    data = data[:end] + zip64 + locator + struct.pack("<4s4H2IH", *fields)
    checksum = (
        hashlib.sha256(data).hexdigest().encode() + b"  " + spec.basename.encode()
    )
    assert convert(spec, io.BytesIO(data), checksum, io.BytesIO())["rows"] == 1


def test_month_bounds_reject_next_month_and_allow_final_instant():
    spec = ArchiveSpec("spot", "aggTrades", "2025-01")
    meta, _ = run(
        SPOT.replace("1735689600000000", str(spec.end_ns // 1000 - 1)), spec=spec
    )
    assert meta["days"]["2025-01-31"]["rows"] == 1
    with pytest.raises(ArchiveError, match="half-open"):
        run(SPOT.replace("1735689600000000", str(spec.end_ns // 1000)), spec=spec)


def test_no_final_newline_is_consumed_to_eof():
    meta, rows = run(SPOT.rstrip("\n"))
    assert meta["crc_verified"]
    assert rows[0]["source_row"] == 1
    assert meta["decoded_bytes"] == len(SPOT) - 1


def test_kline_unused_field_is_typed_and_changes_logical_identity():
    spec = ArchiveSpec("um", "1m", "2025-01-01")
    body = "1735689600000,2,3,1,2.5,4,1735689659999,8,2,1,2,0\n"
    a, _ = run(body, spec=spec)
    b, rows = run(body.rstrip()[:-1] + "0.0000000000000001\n", spec=spec)
    assert rows[0]["ignore"] == Decimal("0.0000000000000001")
    assert a["logical_sha256"] != b["logical_sha256"]


def test_bad_digest_rejected_before_attempting_zip_decode():
    spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
    checksum = b"0" * 64 + b"  " + spec.basename.encode()
    with pytest.raises(ArchiveError, match="SHA256 mismatch before ZIP decode"):
        convert(spec, io.BytesIO(b"not a zip"), checksum, io.BytesIO())


@pytest.mark.parametrize("leg", ["spot", "um"])
@pytest.mark.parametrize("product", ["aggTrades", "trades", "1m"])
def test_two_batch_proofs_are_independent_of_rows_bytes_and_daily_monthly(leg, product):
    native = 1735689600000000 if leg == "spot" else 1735689600000
    minute = 60_000_000 if leg == "spot" else 60_000
    bodies = []
    for i in range(4):
        if product == "aggTrades":
            row = f"{7 + i},2.00,3.000,{42 + i},{42 + i},{native + i},false"
        elif product == "trades":
            row = f"{7 + i},2.00,3.000,6.0000000000000001,{native + i},false"
        else:
            event = native + i * minute
            row = f"{event},2.00,3.00,1.00,2.50,4.00,{event + minute - 1},8.00,2,1.00,2.00,0"
        bodies.append(row + (",True\n" if leg == "spot" and product != "1m" else "\n"))
    body = "".join(bodies)
    spec = ArchiveSpec(leg, product, "2025-01-01")
    single, expected = run(body, spec=spec, batch_rows=4)
    split, actual = run(body, spec=spec, batch_rows=2)
    byte_split, byte_rows = run(body, spec=spec, max_batch_bytes=len(bodies[0]) * 2)
    monthly, monthly_rows = run(
        body, spec=ArchiveSpec(leg, product, "2025-01"), batch_rows=3
    )
    for meta in (split, byte_split, monthly):
        assert meta["row_groups"] > 1
    expected_sums = (
        {
            "open": Decimal("8"),
            "high": Decimal("12"),
            "low": Decimal("4"),
            "close": Decimal("10"),
            "volume": Decimal("16"),
            "quote_volume": Decimal("32"),
            "buy_volume": Decimal("4"),
            "buy_quote_volume": Decimal("8"),
            "ignore": Decimal("0"),
        }
        if product == "1m"
        else {
            "price": Decimal("8"),
            "quantity": Decimal("12"),
            "signed_quantity": Decimal("12"),
            "notional": Decimal("24"),
        }
    )
    if product == "trades":
        expected_sums["quote_quantity"] = Decimal("24.0000000000000004")
    source_times = [native + i * (minute if product == "1m" else 1) for i in range(4)]
    event_times = [
        value * (1000 if leg == "spot" else 1_000_000) for value in source_times
    ]
    for meta, rows in (
        (single, expected),
        (split, actual),
        (byte_split, byte_rows),
        (monthly, monthly_rows),
    ):
        assert meta["rows"] == len(rows) == 4
        assert rows == expected
        assert [row["source_values"] for row in rows] == [
            line.rstrip("\n").split(",") for line in bodies
        ]
        assert [row["source_time"] for row in rows] == source_times
        assert [row["event_ns"] for row in rows] == event_times
        assert meta["first_event_ns"] == event_times[0]
        assert meta["last_event_ns"] == event_times[-1]
        if product != "1m":
            assert [row["id"] for row in rows] == [7, 8, 9, 10]
            assert meta["first_id"] == 7
            assert meta["last_id"] == 10
        assert {
            name: Decimal(value) for name, value in meta["sums"].items()
        } == expected_sums
        assert meta["days"]["2025-01-01"]["rows"] == 4
        assert meta["readback_sha256"] == meta["proof_sha256"]
        for name in (
            "logical_sha256",
            "proof_sha256",
            "readback_sha256",
            "sums",
            "continuity",
        ):
            assert meta[name] == single[name]
        assert meta["days"]["2025-01-01"] == single["days"]["2025-01-01"]


@pytest.mark.parametrize(
    "replacement,reason",
    [
        (("8,93576", "7,93576"), "identical duplicate"),
        (("8,93576", "9,93576"), "hole"),
        (("8,93576", "6,93576"), "regression"),
        (("1735689600000001", "1735689599999999"), "timestamp unit/date"),
    ],
)
def test_continuity_and_bounds_across_batch_seam(replacement, reason):
    second = SPOT.replace("7,93576", "8,93576")
    if reason != "identical duplicate":
        second = second.replace("1735689600000000", "1735689600000001")
    second = second.replace(*replacement)
    with pytest.raises(ArchiveError, match=reason):
        run(SPOT + second, batch_rows=1)


@pytest.mark.parametrize("batch_rows", [1, 2])
def test_event_order_and_decimal_validation_are_batch_independent(batch_rows):
    first = SPOT.replace("1735689600000000", "1735689600000001")
    second = SPOT.replace("7,93576", "8,93576")
    with pytest.raises(ArchiveError, match="event-time regression"):
        run(first + second, batch_rows=batch_rows)
    with pytest.raises(ArchiveError, match="scale"):
        run(SPOT + second.replace("0.00136000", "0.001360001"), batch_rows=batch_rows)


@pytest.mark.parametrize("terminated", [True, False])
def test_physical_line_limit_at_byte_batch_boundary(terminated):
    second = SPOT.replace("7,93576", "8,93576")
    body = SPOT + (second if terminated else second.rstrip("\n"))
    meta, rows = run(body, max_batch_bytes=len(SPOT), max_row_bytes=len(SPOT))
    assert [row["id"] for row in rows] == [7, 8]
    assert meta["decoded_bytes"] == len(body)
    with pytest.raises(ArchiveError, match="row byte"):
        run(body, max_batch_bytes=len(SPOT), max_row_bytes=len(SPOT) - 1)
