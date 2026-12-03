"""Controlled authored archives: no downloaded market bytes or live access."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import time
import subprocess
import sys
import zipfile
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import pytest
import pyarrow as pa
import pyarrow.parquet as pq

from src.market_intelligence.reconcile import InvalidStructure, reconcile_day
from tools import pr8_reconcile_day as operator
from tools.pr8_reconcile_day import reconcile_mirror

DAY = "2025-01-01"
START_MS = 1735689600000


def _csv_time(leg: str, milliseconds: int) -> int:
    return milliseconds * (1000 if leg == "spot" else 1)


def _mirror(
    root: Path,
    *,
    spot_raw_minutes=(0, 1, 1),
    overlap=False,
    unassigned=False,
    repeated=False,
    changed_price=False,
) -> None:
    for leg in ("spot", "um"):
        maker = "False" if leg == "spot" else "True"
        best = ",True" if leg == "spot" else ""
        folder = root / leg
        folder.mkdir(parents=True)
        agg_timestamp = _csv_time(leg, START_MS + 60010)
        agg = [
            f"10,10.00000000,3.00000000,100,{102 if unassigned and leg == 'spot' else 105},{agg_timestamp},{maker}{best}"
        ]
        if overlap and leg == "spot":
            agg.append(
                f"11,10.00000000,1.00000000,102,110,{agg_timestamp},{maker}{best}"
            )
        raw = []
        for offset, minute in enumerate(
            spot_raw_minutes if leg == "spot" else (0, 1, 1)
        ):
            timestamp = _csv_time(leg, START_MS + minute * 60000 + 1000 + offset)
            price = (
                "11.00000000"
                if changed_price and leg == "spot" and offset == 1
                else "10.00000000"
            )
            raw.append(
                f"{100 + offset},{price},1.00000000,{price},{timestamp},{maker}{best}"
            )
        if unassigned and leg == "spot":
            timestamp = _csv_time(leg, START_MS + 62000)
            raw.append(
                f"103,10.00000000,1.00000000,10.00000000,{timestamp},{maker}{best}"
            )
        if repeated and leg == "spot":
            timestamp = _csv_time(leg, START_MS + 62000)
            raw.append(
                f"102,10.00000000,1.00000000,10.00000000,{timestamp},{maker}{best}"
            )
        bars = []
        for minute in range(1440):
            opening = _csv_time(leg, START_MS + minute * 60000)
            closing = opening + (60000000 if leg == "spot" else 60000) - 1
            volume = (
                "1.00000000"
                if minute == 0
                else "2.00000000"
                if minute == 1
                else "0.00000000"
            )
            buy = volume if leg == "spot" else "0.00000000"
            bars.append(f"{opening},10,10,10,10,{volume},{closing},0,0,{buy},0,0")
        for product, lines in (("aggTrades", agg), ("trades", raw), ("1m", bars)):
            basename = f"BTCUSDT-{product}-{DAY}.zip"
            path = folder / basename
            with zipfile.ZipFile(
                path, "w", compression=zipfile.ZIP_DEFLATED
            ) as archive:
                archive.writestr(basename[:-4] + ".csv", "\n".join(lines) + "\n")
            path.with_name(basename + ".CHECKSUM").write_bytes(
                f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {basename}\n".encode(
                    "ascii"
                )
            )


def test_actual_members_not_interval_width_and_cross_minute(tmp_path: Path) -> None:
    _mirror(tmp_path)
    result = reconcile_mirror(tmp_path, DAY)
    assert result["status"] == "completed"
    assert result["expected_bins"] == 1440
    assert set(result["input_metadata"]) == {
        f"{leg}/{product}"
        for leg in ("spot", "um")
        for product in ("aggTrades", "trades", "1m")
    }
    for leg in ("spot", "um"):
        report = result["legs"][leg]
        assert report["economic_coverage"] == "qualified"
        assert report["raw_rows"] == 3
        assert (
            report["groups_count_different_from_id_span"] == 1
        )  # [100,105] has only 3 real IDs
        assert report["groups_crossing_raw_minutes"] == 1
        assert report["members_moved_by_aggregate_clock"] == 1
        assert Decimal(report["moved_base"]) == 1
        assert report["raw_native_time_vs_bars"]["different_economic_bins"] == 0
        assert (
            report["assigned_on_aggregate_time_vs_aggregates"][
                "different_economic_bins"
            ]
            == 0
        )
        assert report["aggregate_vs_bars"]["different_economic_bins"] == 1
        assert report["unassigned_raw_rows"] == 0
    # Raw ID 100 and aggregate ID 10 occur independently on both legs.
    assert result["paired"]["opposite_signed_increment_bins"] == 1
    assert result["paired"]["comparable_nonzero_volume_bins"] == 1
    assert not list(tmp_path.glob("**/*.parquet"))


def test_equal_daily_economics_does_not_bless_different_minute_distribution(
    tmp_path: Path,
) -> None:
    _mirror(tmp_path, spot_raw_minutes=(0, 0, 1))
    result = reconcile_mirror(tmp_path, DAY)
    spot = result["legs"]["spot"]
    assert (
        spot["raw_native_time_vs_bars"]["left_total_base"]
        == spot["raw_native_time_vs_bars"]["right_total_base"]
    )
    assert spot["raw_native_time_vs_bars"]["different_economic_bins"] == 2
    assert spot["groups_economic_mismatch"] == 0
    assert spot["economic_coverage"] == "mismatch"
    assert result["paired"]["status"] == "withheld_economic_coverage"


def test_same_quantity_wrong_member_price_is_not_economic_coverage(
    tmp_path: Path,
) -> None:
    _mirror(tmp_path, changed_price=True)
    result = reconcile_mirror(tmp_path, DAY)
    spot = result["legs"]["spot"]
    assert spot["groups_economic_mismatch"] == 1
    assert spot["price_or_side_mismatched_raw_rows"] == 1
    assert spot["raw_native_time_vs_bars"]["different_economic_bins"] == 0
    assert spot["economic_coverage"] == "mismatch"
    assert result["paired"]["status"] == "withheld_economic_coverage"


def test_unassigned_member_does_not_disappear_into_group_economics(
    tmp_path: Path,
) -> None:
    _mirror(tmp_path, unassigned=True)
    result = reconcile_mirror(tmp_path, DAY)
    assert result["legs"]["spot"]["groups_economic_mismatch"] == 0
    assert result["legs"]["spot"]["unassigned_raw_rows"] == 1
    assert result["legs"]["spot"]["economic_coverage"] == "mismatch"
    assert result["paired"]["status"] == "withheld_economic_coverage"


def test_repeated_member_id_is_rejected_by_canonical_conversion(tmp_path: Path) -> None:
    _mirror(tmp_path, repeated=True)
    with pytest.raises(ValueError, match="duplicate"):
        reconcile_mirror(tmp_path, DAY)


def test_overlapping_constituent_ranges_rejected_before_any_claim(
    tmp_path: Path,
) -> None:
    _mirror(tmp_path, overlap=True)
    with pytest.raises(InvalidStructure, match="overlapping aggregate ranges"):
        reconcile_mirror(tmp_path, DAY)


def test_named_sidecar_rejects_structural_substitution(tmp_path: Path) -> None:
    _mirror(tmp_path)
    sidecar = tmp_path / "spot" / f"BTCUSDT-trades-{DAY}.zip.CHECKSUM"
    sidecar.write_text(
        sidecar.read_text().replace("BTCUSDT-trades", "BTCUSDT-aggTrades")
    )
    with pytest.raises(InvalidStructure, match="exact ZIP"):
        reconcile_mirror(tmp_path, DAY)


class _Response:
    def __init__(self, payload: bytes, *, status=200, length=None, headers=None):
        self.status = status
        self.payload = BytesIO(payload)
        self.headers = {
            "Content-Length": str(len(payload) if length is None else length)
        }
        self.headers.update(headers or {})

    def getheader(self, name):
        return self.headers.get(name)

    def read(self, size):
        return self.payload.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.payload.close()


def _transport(monkeypatch, response_for):
    calls = []

    class Connection:
        sock = None

        def __init__(self, host, *, timeout, context):
            assert host == "data.binance.vision"
            assert 0 < timeout <= 600
            self.route = None

        def request(self, method, route, *, headers):
            assert method == "GET"
            assert "Cookie" not in headers
            assert "Authorization" not in headers
            assert "Proxy-Authorization" not in headers
            assert headers["Accept-Encoding"] == "identity"
            self.route = route
            calls.append(route)

        def getresponse(self):
            return response_for(self.route)

        def close(self):
            pass

    monkeypatch.setattr(operator.http.client, "HTTPSConnection", Connection)
    return calls


def test_approved_ram_receipt_uses_real_codec_and_fixed_twelve_gets(
    tmp_path, monkeypatch
):
    _mirror(tmp_path)
    sources = {
        operator._route(spec) + suffix: (
            tmp_path / spec.leg / (spec.basename + suffix)
        ).read_bytes()
        for spec in operator._approved_specs()
        for suffix in ("", ".CHECKSUM")
    }
    calls = _transport(monkeypatch, lambda route: _Response(sources[route]))
    monkeypatch.setenv("HTTPS_PROXY", "http://invalid-proxy.example:9")
    monkeypatch.setenv("NETRC", "/must-not-be-read")
    receipt = operator._ram_day(operator._get)
    assert receipt["status"] == "completed"
    assert calls == list(sources)
    assert receipt["requests"] == 12
    assert receipt["network_bytes"] == sum(map(len, sources.values()))
    for item in receipt["objects"]:
        validation = item["validation"]
        assert validation["full_readback"] is True
        assert validation["crc_verified"] is True
        assert validation["proof_sha256"] == validation["readback_sha256"]
        route = operator._route(operator.ArchiveSpec(item["leg"], item["product"], DAY))
        assert validation["source_sha256"] == hashlib.sha256(sources[route]).hexdigest()
    assert receipt["um_discriminator"]["economic_coverage"] == "qualified"
    assert receipt["um_discriminator"]["count_differs_from_id_span"] == 1
    text = json.dumps(receipt)
    assert "source_values" not in text
    assert "aggregate_id_span" not in text
    assert "raw_id_span" not in text
    assert str(tmp_path) not in text
    assert not list(tmp_path.glob("**/*.parquet"))


@pytest.mark.parametrize("status", [301, 302, 403, 429, 500])
def test_approved_http_denial_is_redacted_and_never_retried(monkeypatch, status):
    calls = _transport(
        monkeypatch,
        lambda route: _Response(
            b"private body should not escape",
            status=status,
            headers={"Location": "https://other.example/private"},
        ),
    )
    with pytest.raises(operator.ApprovedRunError) as caught:
        operator._ram_day(operator._get)
    receipt = caught.value.receipt
    assert receipt["requests"] == 1
    assert receipt["network_bytes"] == 0
    assert receipt["objects"][0]["objects"][0]["http_status"] == status
    assert "private body" not in json.dumps(receipt)
    assert "other.example" not in json.dumps(receipt)
    assert len(calls) == 1


@pytest.mark.parametrize("kind", ["zip", "sidecar", "total", "truncated", "encoding"])
def test_approved_transport_caps_and_truncation_fail_closed(monkeypatch, kind):
    def response(route):
        if kind == "sidecar" and route.endswith(".CHECKSUM"):
            return _Response(b"", length=4097)
        if kind == "zip":
            return _Response(b"", length=operator.APPROVED_ZIP_BYTES + 1)
        if kind == "total":
            return _Response(b"abc")
        if kind == "truncated":
            return _Response(b"a", length=2)
        if kind == "encoding":
            return _Response(b"a", headers={"Content-Encoding": "gzip"})
        return _Response(b"a")

    calls = _transport(monkeypatch, response)
    if kind == "total":
        monkeypatch.setattr(operator, "APPROVED_TOTAL_BYTES", 4)
    with pytest.raises(operator.ApprovedRunError) as caught:
        operator._ram_day(operator._get)
    receipt = caught.value.receipt
    assert receipt["status"] == "failed"
    assert receipt["error_type"] == "InvalidStructure"
    assert len(calls) == (2 if kind in ("sidecar", "total") else 1)
    assert receipt["network_bytes"] == (
        3 if kind == "total" else 1 if kind in ("sidecar", "truncated") else 0
    )


def test_approved_deadline_is_one_absolute_timer_even_during_blocked_connect(
    monkeypatch,
):
    timers = []
    handlers = {}
    monkeypatch.setattr(operator.signal, "getitimer", lambda timer: (0.0, 0.0))
    monkeypatch.setattr(operator.signal, "getsignal", lambda sig: signal.SIG_DFL)
    monkeypatch.setattr(
        operator.signal, "signal", lambda sig, handler: handlers.update({sig: handler})
    )
    monkeypatch.setattr(
        operator.signal, "setitimer", lambda timer, seconds: timers.append(seconds)
    )
    calls = _transport(
        monkeypatch, lambda route: handlers[signal.SIGALRM](signal.SIGALRM, None)
    )
    with pytest.raises(operator.ApprovedRunError) as caught:
        operator._ram_day(operator._get)
    assert caught.value.receipt["error_type"] == "TimeoutError"
    assert timers == [600, 0]
    assert len(calls) == 1


def test_approved_checksum_failure_never_produces_qualification(tmp_path, monkeypatch):
    _mirror(tmp_path)

    def response(route):
        spec = next(
            spec
            for spec in operator._approved_specs()
            if route in (operator._route(spec), operator._route(spec) + ".CHECKSUM")
        )
        payload = (
            tmp_path
            / spec.leg
            / (spec.basename + (".CHECKSUM" if route.endswith(".CHECKSUM") else ""))
        ).read_bytes()
        if route == operator._route(operator._approved_specs()[0]):
            payload = payload[:-1] + bytes([payload[-1] ^ 1])
        return _Response(payload)

    _transport(monkeypatch, response)
    with pytest.raises(operator.ApprovedRunError) as caught:
        operator._ram_day(operator._get)
    assert caught.value.receipt["error_type"] == "ArchiveError"
    assert "legs" not in caught.value.receipt
    assert "um_discriminator" not in caught.value.receipt


def test_offline_cli_never_implicitly_fetches(monkeypatch):
    calls = _transport(monkeypatch, lambda route: pytest.fail("unexpected network"))
    for args in (
        [],
        ["--day", DAY],
        ["--approved-ram-day"],
        ["--grant-file", "/unissued/grant.json"],
        ["--approved-ram-day", "--day", DAY],
    ):
        with pytest.raises(SystemExit):
            operator.main(args)
    assert calls == []


def test_network_deadline_cannot_be_extended_by_new_object(monkeypatch):
    _transport(monkeypatch, lambda route: pytest.fail("expired request sent"))
    with pytest.raises(TimeoutError):
        operator._get(
            operator._route(operator._approved_specs()[0]),
            4096,
            time.monotonic() - 1,
            {"requests": 0, "network_bytes": 0},
            {"received_bytes": 0},
        )


def test_merge_crosses_batch_boundary_without_losing_members():
    start = START_MS * 1_000_000
    count = 8193
    parquet = {}
    for leg in ("spot", "um"):
        rows = {
            "trades": [
                {
                    "event_ns": start,
                    "id": i,
                    "price": Decimal("10.00000000"),
                    "quantity": Decimal("1.00000000"),
                    "buyer_maker": False,
                }
                for i in range(count)
            ],
            "aggTrades": [
                {
                    "event_ns": start + 60_000_000_000,
                    "id": 0,
                    "price": Decimal("10.00000000"),
                    "quantity": Decimal(f"{count}.00000000"),
                    "buyer_maker": False,
                    "first_id": 0,
                    "last_id": count - 1,
                },
                {
                    "event_ns": start + 60_000_000_000,
                    "id": 1,
                    "price": Decimal("10.00000000"),
                    "quantity": Decimal("1.00000000"),
                    "buyer_maker": False,
                    "first_id": count,
                    "last_id": count,
                },
            ],
            "1m": [
                {
                    "event_ns": start + minute * 60_000_000_000,
                    "volume": Decimal(f"{count if minute == 0 else 0}.00000000"),
                    "buy_volume": Decimal(f"{count if minute == 0 else 0}.00000000"),
                }
                for minute in range(1440)
            ],
        }
        for product, values in rows.items():
            output = BytesIO()
            pq.write_table(pa.Table.from_pylist(values), output, row_group_size=4096)
            output.seek(0)
            parquet[leg, product] = output
    result = reconcile_day(DAY, parquet)
    for report in result["legs"].values():
        assert report["raw_rows"] == count
        assert report["members_moved_by_aggregate_clock"] == count
        assert report["groups_missing_raw"] == 1
        assert report["groups_economic_mismatch"] == 1
        assert report["unassigned_raw_rows"] == 0
        assert report["raw_native_time_vs_bars"]["different_economic_bins"] == 0
        assert report["economic_coverage"] == "mismatch"


def test_ram_canonical_limit_stops_write_before_allocation():
    with operator._ParquetBuffer(4) as output:
        output.write(b"abc")
        with pytest.raises(InvalidStructure, match="Parquet memory budget"):
            output.write(b"de")
        assert output.getvalue() == b"abc"


@pytest.mark.parametrize(
    "headers",
    [
        {"Content-Length": None},
        {"Transfer-Encoding": "chunked"},
    ],
)
def test_unbounded_http_framing_is_not_downloaded(monkeypatch, headers):
    calls = _transport(monkeypatch, lambda route: _Response(b"secret", headers=headers))
    with pytest.raises(operator.ApprovedRunError) as caught:
        operator._ram_day(operator._get)
    assert caught.value.receipt["network_bytes"] == 0
    assert len(calls) == 1


def test_arbitrary_route_is_rejected_before_connection(monkeypatch):
    calls = _transport(monkeypatch, lambda route: pytest.fail("outside grant"))
    with pytest.raises(InvalidStructure, match="outside fixed"):
        operator._get(
            "/data/spot/daily/trades/OTHER/OTHER-trades-2025-01-01.zip",
            4096,
            time.monotonic() + 60,
            {"requests": 0, "network_bytes": 0},
            {"received_bytes": 0},
        )
    assert calls == []


def _controlled_grant(tmp_path, **overrides):
    directory = tmp_path.resolve() / "authority"
    directory.mkdir(mode=0o700, exist_ok=True)
    now = time.time_ns()
    grant = {
        "schema": operator.GRANT_SCHEMA,
        "id": "controlled-test",
        "purpose": operator.GRANT_PURPOSE,
        "host": operator.APPROVED_HOST,
        "symbol": "BTCUSDT",
        "start_date": DAY,
        "end_date": "2025-01-02",
        "intent_directory": str(directory),
        "routes": sorted(
            operator._route(spec) + suffix
            for spec in operator._approved_specs()
            for suffix in ("", ".CHECKSUM")
        ),
        "issued_at_ns": now - 1_000_000_000,
        "expires_at_ns": now + 60_000_000_000,
        "max_requests": 12,
        "max_bytes": 64 * 1024 * 1024,
        "max_seconds": 600,
    }
    grant.update(overrides)
    path = directory / "grant.json"
    path.write_text(json.dumps(grant), encoding="utf-8")
    path.chmod(0o600)
    return path


def test_fixed_day_flag_and_grant_are_both_required_before_network(
    tmp_path, monkeypatch
):
    calls = _transport(monkeypatch, lambda route: pytest.fail("unauthorized network"))
    path = _controlled_grant(tmp_path)
    for arguments in ({}, {"approved": True}, {"grant_file": path}):
        with pytest.raises(InvalidStructure, match="both required"):
            operator.approved_ram_day(**arguments)
    assert calls == []
    assert not list(path.parent.glob("*.intent.json"))


def test_failed_attempt_is_durably_consumed_including_new_process(
    tmp_path, monkeypatch
):
    path = _controlled_grant(tmp_path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    calls = _transport(monkeypatch, lambda route: _Response(b"denied", status=403))
    with pytest.raises(operator.ApprovedRunError) as caught:
        operator.approved_ram_day(grant_file=path, approved=True)
    assert caught.value.receipt["authorization"]["grant_sha256"] == digest
    intent = path.parent / "ram-day-controlled-test.intent.json"
    record = json.loads(intent.read_text())
    assert record["grant_id"] == "controlled-test"
    assert record["grant_sha256"] == digest
    assert record["purpose"] == operator.GRANT_PURPOSE
    assert intent.stat().st_mode & 0o777 == 0o600
    assert not any(
        key in record for key in ("objects", "rows", "events", "source_values")
    )
    with pytest.raises(InvalidStructure, match="already attempted"):
        operator.approved_ram_day(grant_file=path, approved=True)
    # A fresh interpreter has no in-process guard to remember the first attempt.
    script = """
import sys
from unittest.mock import patch
from tools import pr8_reconcile_day as operator
with patch.object(operator.http.client, "HTTPSConnection", side_effect=AssertionError("network")) as connection:
    assert operator.main(["--approved-ram-day", "--grant-file", sys.argv[1]]) == 2
    connection.assert_not_called()
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(path)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["error_type"] == "InvalidStructure"
    assert len(calls) == 1


def test_successful_independent_grant_keeps_full_ram_codec_and_cannot_repeat(
    tmp_path, monkeypatch
):
    mirror = tmp_path / "mirror"
    _mirror(mirror)
    path = _controlled_grant(tmp_path)
    sources = {
        operator._route(spec) + suffix: (
            mirror / spec.leg / (spec.basename + suffix)
        ).read_bytes()
        for spec in operator._approved_specs()
        for suffix in ("", ".CHECKSUM")
    }
    calls = _transport(monkeypatch, lambda route: _Response(sources[route]))
    receipt = operator.approved_ram_day(grant_file=path, approved=True)
    assert receipt["status"] == "completed"
    assert receipt["requests"] == 12
    assert receipt["um_discriminator"]["economic_coverage"] == "qualified"
    with pytest.raises(InvalidStructure, match="already attempted"):
        operator.approved_ram_day(grant_file=path, approved=True)
    assert calls == list(sources)
    assert not list(tmp_path.glob("**/*.parquet"))


@pytest.mark.parametrize(
    "override",
    [
        {"expires_at_ns": 1},
        {"issued_at_ns": 9223372036854775807},
        {"max_requests": 13},
        {"max_requests": 11},
        {"max_bytes": 64 * 1024 * 1024 + 1},
        {"max_seconds": 601},
        {"max_seconds": True},
        {"max_bytes": 0},
        {"purpose": "annual acquisition"},
        {"host": "other.example"},
        {"start_date": "2024-12-31"},
        {"end_date": "2025-01-03"},
        {"symbol": "ETHUSDT"},
        {"routes": []},
        {"id": "../escape"},
        {"extra": "rights"},
    ],
)
def test_invalid_grant_refuses_before_network_or_intent(
    tmp_path, monkeypatch, override
):
    path = _controlled_grant(tmp_path, **override)
    calls = _transport(
        monkeypatch, lambda route: pytest.fail("invalid grant sent request")
    )
    with pytest.raises(InvalidStructure):
        operator.approved_ram_day(grant_file=path, approved=True)
    assert calls == []
    assert not list(path.parent.glob("*.intent.json"))


@pytest.mark.parametrize("change", ["remove", "replace", "rewrite", "expire"])
def test_grant_withdrawal_during_read_stops_without_another_request(
    tmp_path, monkeypatch, change
):
    path = _controlled_grant(tmp_path)
    raw = path.read_bytes()
    original_time = time.time_ns()

    class WithdrawResponse(_Response):
        def read(self, size):
            if change == "remove":
                path.unlink()
            elif change == "replace":
                replacement = path.with_name("replacement.json")
                replacement.write_bytes(
                    raw
                )  # Identical bytes do not preserve authority.
                replacement.chmod(0o600)
                replacement.replace(path)
            elif change == "rewrite":
                path.write_bytes(raw.replace(b"controlled-test", b"controlled-edit"))
            else:
                monkeypatch.setattr(
                    operator.time, "time_ns", lambda: original_time + 120_000_000_000
                )
            return super().read(size)

    calls = _transport(monkeypatch, lambda route: WithdrawResponse(b"a"))
    with pytest.raises(operator.ApprovedRunError):
        operator.approved_ram_day(grant_file=path, approved=True)
    assert len(calls) == 1
    assert (path.parent / "ram-day-controlled-test.intent.json").is_file()


@pytest.mark.parametrize("change", ["remove", "replace", "expire"])
def test_withdrawal_after_intent_refuses_before_connection(
    tmp_path, monkeypatch, change
):
    path = _controlled_grant(tmp_path)
    original = operator._ram_day
    calls = _transport(
        monkeypatch, lambda route: pytest.fail("withdrawn grant sent request")
    )

    def withdrawn(fetch, authority):
        if change == "remove":
            path.unlink()
        elif change == "replace":
            replacement = path.with_name("replacement.json")
            replacement.write_bytes(path.read_bytes())
            replacement.chmod(0o600)
            replacement.replace(path)
        else:
            monkeypatch.setattr(
                operator.time, "time_ns", lambda: authority.grant["expires_at_ns"]
            )
        return original(fetch, authority)

    monkeypatch.setattr(operator, "_ram_day", withdrawn)
    with pytest.raises(operator.ApprovedRunError):
        operator.approved_ram_day(grant_file=path, approved=True)
    assert calls == []
    assert (path.parent / "ram-day-controlled-test.intent.json").is_file()


@pytest.mark.parametrize(
    "unsafe",
    [
        "grant_symlink",
        "ancestor_symlink",
        "public_file",
        "public_directory",
        "hardlink",
        "oversized",
        "duplicate_field",
        "prior_intent",
        "intent_symlink",
    ],
)
def test_unsafe_or_consumed_authority_has_no_network_effect(
    tmp_path, monkeypatch, unsafe
):
    path = _controlled_grant(tmp_path)
    intent = path.parent / "ram-day-controlled-test.intent.json"
    if unsafe == "grant_symlink":
        original = path.with_name("original.json")
        path.rename(original)
        path.symlink_to(original)
    elif unsafe == "ancestor_symlink":
        link = tmp_path.resolve() / "linked"
        link.symlink_to(path.parent, target_is_directory=True)
        path = link / path.name
    elif unsafe == "public_file":
        path.chmod(0o644)
    elif unsafe == "public_directory":
        path.parent.chmod(0o755)
    elif unsafe == "hardlink":
        os.link(path, path.with_name("copy.json"))
    elif unsafe == "oversized":
        path.write_bytes(b" " * (operator.MAX_GRANT_BYTES + 1))
    elif unsafe == "duplicate_field":
        path.write_text(
            path.read_text().replace(
                '"id": "controlled-test"', '"id": "old", "id": "controlled-test"'
            )
        )
    elif unsafe == "prior_intent":
        intent.touch(
            mode=0o600
        )  # A crash before writing the receipt still consumes it.
    else:
        intent.symlink_to(tmp_path / "must-not-be-created")
    calls = _transport(
        monkeypatch, lambda route: pytest.fail("unsafe authority sent request")
    )
    with pytest.raises((InvalidStructure, OSError)):
        operator.approved_ram_day(grant_file=path, approved=True)
    assert calls == []
    assert not (tmp_path / "must-not-be-created").exists()


def test_smaller_independent_byte_budget_is_enforced_without_retry(
    tmp_path, monkeypatch
):
    path = _controlled_grant(tmp_path, max_bytes=2)
    calls = _transport(monkeypatch, lambda route: _Response(b"abc"))
    with pytest.raises(operator.ApprovedRunError) as caught:
        operator.approved_ram_day(grant_file=path, approved=True)
    assert caught.value.receipt["network_bytes"] == 0
    assert caught.value.receipt["limits"]["network_bytes"] == 2
    with pytest.raises(InvalidStructure, match="already attempted"):
        operator.approved_ram_day(grant_file=path, approved=True)
    assert len(calls) == 1


def test_independent_time_budget_still_applies_during_conversion(tmp_path, monkeypatch):
    mirror = tmp_path / "mirror"
    _mirror(mirror)
    path = _controlled_grant(tmp_path, max_seconds=3)
    monkeypatch.setattr(operator.time, "monotonic", lambda: 100.0)
    sources = {
        operator._route(spec) + suffix: (
            mirror / spec.leg / (spec.basename + suffix)
        ).read_bytes()
        for spec in operator._approved_specs()
        for suffix in ("", ".CHECKSUM")
    }
    calls = _transport(monkeypatch, lambda route: _Response(sources[route]))
    timers = []
    handlers = {}
    monkeypatch.setattr(operator.signal, "getitimer", lambda timer: (0.0, 0.0))
    monkeypatch.setattr(operator.signal, "getsignal", lambda sig: signal.SIG_DFL)
    monkeypatch.setattr(
        operator.signal, "signal", lambda sig, handler: handlers.update({sig: handler})
    )
    monkeypatch.setattr(
        operator.signal, "setitimer", lambda timer, seconds: timers.append(seconds)
    )

    def expired_conversion(*args, **kwargs):
        handlers[signal.SIGALRM](signal.SIGALRM, None)

    monkeypatch.setattr(operator, "convert", expired_conversion)
    with pytest.raises(operator.ApprovedRunError) as caught:
        operator.approved_ram_day(grant_file=path, approved=True)
    assert caught.value.receipt["error_type"] == "TimeoutError"
    assert caught.value.receipt["limits"]["absolute_run_seconds"] == 3
    assert "legs" not in caught.value.receipt
    assert len(timers) == 2 and 0 < timers[0] <= 3 and timers[1] == 0
    assert len(calls) == 12
    with pytest.raises(InvalidStructure, match="already attempted"):
        operator.approved_ram_day(grant_file=path, approved=True)


@pytest.mark.parametrize("mutation", ["grant", "intent", "directory"])
def test_withdrawal_during_conversion_never_qualifies_a_receipt(
    tmp_path, monkeypatch, mutation
):
    mirror = tmp_path / "mirror"
    _mirror(mirror)
    path = _controlled_grant(tmp_path)
    sources = {
        operator._route(spec) + suffix: (
            mirror / spec.leg / (spec.basename + suffix)
        ).read_bytes()
        for spec in operator._approved_specs()
        for suffix in ("", ".CHECKSUM")
    }
    calls = _transport(monkeypatch, lambda route: _Response(sources[route]))
    convert = operator.convert

    def withdraw(*args, **kwargs):
        result = convert(*args, **kwargs)
        if mutation == "grant":
            path.unlink()
        elif mutation == "intent":
            (path.parent / "ram-day-controlled-test.intent.json").unlink()
        else:
            path.parent.rename(path.parent.with_name("withdrawn"))
            path.parent.mkdir(mode=0o700)
        return result

    monkeypatch.setattr(operator, "convert", withdraw)
    with pytest.raises(operator.ApprovedRunError) as caught:
        operator.approved_ram_day(grant_file=path, approved=True)
    assert caught.value.receipt["status"] == "failed"
    assert "legs" not in caught.value.receipt
    assert len(calls) == 12
