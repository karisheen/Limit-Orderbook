"""Controlled local ZIPs only; no source acquisition or market-evidence claim."""

import asyncio
import hashlib
import importlib
import io
import json
import time
import zipfile
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src.market_intelligence.archive import ArchiveError, ArchiveSpec, convert
from src.market_intelligence.backfill import (
    backfill,
    calendar_window,
    coverage,
    load_grant,
    plan,
    plan_inventory,
)
from src.market_intelligence.catalog import Cancelled, Catalog, IntegrityError
from src.market_intelligence.policy import (
    Grant,
    PermissionDenied,
    PermissionExpired,
    ResourceLimit,
    UnknownPermission,
)

maintenance = importlib.import_module("src.market_intelligence.backfill")
DAY = 86_400_000_000_000
START = date(2025, 1, 1)


@pytest.fixture(autouse=True)
def calendar_clock(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 2, tzinfo=timezone.utc)

    monkeypatch.setattr(maintenance, "datetime", Clock)


def write_archive(mirror, period, rows, *, leg="spot", product="aggTrades"):
    spec = ArchiveSpec(leg, product, period)
    lines = []
    for day, identity, quantity in rows:
        native = ((day - date(1970, 1, 1)).days * DAY) // (
            1000 if spec.source_time_unit == "us" else 1_000_000
        )
        if product == "aggTrades":
            line = f"{identity},10,{quantity},{identity + 100},{identity + 100},{native},false"
        else:
            line = f"{identity},10,{quantity},{10 * int(quantity)},{native},false"
        lines.append(line + (",true" if leg == "spot" else "") + "\n")
    source = io.BytesIO()
    with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(spec.basename[:-4] + ".csv", "".join(lines))
    path = mirror / leg / product / spec.basename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(source.getvalue())
    sidecar = path.with_name(path.name + ".CHECKSUM")
    sidecar.write_text(
        hashlib.sha256(source.getvalue()).hexdigest() + "  " + spec.basename + "\n"
    )
    path.chmod(0o600)
    sidecar.chmod(0o600)
    return path, sidecar


def daily(mirror, day, identity, *, quantity="1", leg="spot", product="aggTrades"):
    return write_archive(
        mirror, day.isoformat(), [(day, identity, quantity)], leg=leg, product=product
    )


@pytest.fixture
def local(tmp_path, monkeypatch):
    catalog = Catalog(tmp_path / "catalog")
    catalog.initialize()
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    grant = Grant(
        id="controlled-test-local-rights",
        source="binance_archive",
        operations=frozenset({"archive", "checksum"}),
        population="BTCUSDT",
        start_date=date(2024, 1, 1),
        end_date=date(2027, 1, 1),
        destination_root=catalog.root,
        expires_at_ns=time.time_ns() + DAY,
        max_requests=10000,
        max_bytes=1024**3,
        max_request_bytes=64 * 1024**2,
        max_seconds=300,
        max_partition_bytes=64 * 1024**2,
        max_staging_bytes=256 * 1024**2,
        rights_reference="authored test fixture only",
        status="granted",
        archive_legs=frozenset({"spot", "um"}),
        archive_products=frozenset({"aggTrades", "trades", "1m"}),
    )
    # The production reserve has no bypass. Only this isolated authored fixture
    # replaces the filesystem admission dependency; parent owns execution.
    monkeypatch.setattr(maintenance, "admit_space", lambda *args: None)

    # Exercise the real codec in-process for tiny deterministic fixtures. The
    # shared acquisition tests own subprocess OS-limit/cancellation semantics.
    def local_convert(spec, source, checksum, destination, admission):
        admission.check()
        meta = convert(spec, source, checksum, destination)
        destination.chmod(0o600)
        return meta

    monkeypatch.setattr(maintenance, "_convert", local_convert)
    return catalog, mirror, grant


def run(local, *, start=START, end=START + timedelta(days=1), **kwargs):
    catalog, mirror, grant = local
    return backfill(
        catalog, mirror, start=start, end=end, grant=grant, legs=("spot",), **kwargs
    )


def test_combined_increment_relist_gap_append_unchanged_and_old_pin(local):
    catalog, mirror, _ = local
    unrelated = catalog.root / "other.bin"
    unrelated.write_bytes(b"unrelated source evidence")
    with catalog.writer("other-workstream") as writer:
        other = writer.put(unrelated, {"evidence_class": "controlled"})
        writer.publish({"evidence:other": other}, {"other_lane": {"retained": True}})
    daily(mirror, START, 1)
    daily(mirror, START + timedelta(days=2), 3)
    end = START + timedelta(days=4)
    initial = run(local, end=end)
    first = initial.context["archive"]["coverage"]["spot:aggTrades"]
    assert not first["calendar_complete"]
    assert {interval["status"] for interval in first["intervals"]} >= {
        "missing",
        "seam_gap",
    }
    with catalog.pin(initial.id) as old:
        daily(mirror, START + timedelta(days=1), 2)
        daily(mirror, START + timedelta(days=3), 4)
        repaired = run(local, end=end)
        assert repaired.id != initial.id
        assert repaired.facts["evidence:other"] == other
        assert repaired.context["other_lane"] == {"retained": True}
        report = repaired.context["archive"]["coverage"]["spot:aggTrades"]
        assert report["covered_days"] == report["expected_days"] == 4
        assert report["calendar_complete"] and not report["annual_complete"]
        assert old.id == initial.id
        assert "archive:spot:aggTrades:2025-01-02" not in old.facts
        assert catalog.path(old.facts["archive:spot:aggTrades:2025-01-01"]).is_file()
        assert run(local, end=end).id == repaired.id
    assert catalog.attempts()[-1]["status"] == "no-op"
    assert coverage(catalog, known_ns=initial.known_ns)["bundle"] == initial.id
    assert coverage(catalog)["archive"]["end_ns"] == (end - date(1970, 1, 1)).days * DAY
    rolled = catalog.rollback(initial.id, reason="controlled rollback edge")
    assert rolled.id != initial.id and rolled.known_ns > repaired.known_ns
    assert rolled.facts == initial.facts


def test_cancel_restart_reuses_immutable_object_checkpoint(local, monkeypatch):
    catalog, mirror, _ = local
    prior = run(local)
    daily(mirror, START, 1)
    daily(mirror, START + timedelta(days=1), 2)
    root = catalog.root / "archive-checkpoints"
    cancelled = False
    sync = maintenance._sync

    def cancel_after_durable_checkpoint(path):
        nonlocal cancelled
        sync(path)
        if path == root:
            cancelled = True

    monkeypatch.setattr(maintenance, "_sync", cancel_after_durable_checkpoint)
    with pytest.raises(Cancelled):
        run(local, end=START + timedelta(days=2), cancel=lambda: cancelled)
    assert coverage(catalog)["bundle"] == prior.id
    assert len(catalog.history()) == 1
    assert catalog.attempts()[-1]["status"] == "cancelled"
    completed = tuple(root.glob("*/fact.parquet"))
    assert len(completed) == 1
    before = completed[0].read_bytes()
    actual = maintenance._convert
    converted = []

    def recording(spec, *args, **kwargs):
        converted.append(spec.period)
        return actual(spec, *args, **kwargs)

    monkeypatch.setattr(maintenance, "_convert", recording)
    resumed = run(local, end=START + timedelta(days=2))
    assert converted == ["2025-01-02"]
    assert completed[0].read_bytes() == before
    assert resumed.context["archive"]["coverage"]["spot:aggTrades"]["calendar_complete"]
    assert run(local, end=START + timedelta(days=2)).id == resumed.id
    assert converted == ["2025-01-02"]
    assert len(catalog.history()) == 2


def test_failed_conversion_checkpoint_restart_and_atomic_snapshot(local, monkeypatch):
    catalog, mirror, _ = local
    daily(mirror, START, 1)
    bad, sidecar = daily(mirror, START + timedelta(days=1), 2, quantity="0")
    with pytest.raises(ArchiveError):
        run(local, end=START + timedelta(days=2))
    assert catalog.history() == []
    assert catalog.attempts()[-1]["status"] == "failed"
    assert (
        len(tuple((catalog.root / "archive-checkpoints").glob("*/fact.parquet"))) == 1
    )
    actual = maintenance._convert
    converted = []

    def recording(spec, *args, **kwargs):
        converted.append(spec.period)
        return actual(spec, *args, **kwargs)

    monkeypatch.setattr(maintenance, "_convert", recording)
    bad.unlink()
    sidecar.unlink()
    daily(mirror, START + timedelta(days=1), 2)
    run(local, end=START + timedelta(days=2))
    assert converted == ["2025-01-02"]


def test_actual_checksum_revision_altered_source_and_old_pin(local, monkeypatch):
    catalog, mirror, _ = local
    path, sidecar = daily(mirror, START, 1)
    original = run(local)
    actual = maintenance._convert
    converted = []

    def recording(spec, *args, **kwargs):
        converted.append(spec.period)
        return actual(spec, *args, **kwargs)

    monkeypatch.setattr(maintenance, "_convert", recording)
    assert run(local).id == original.id
    assert converted == []
    original_zip = path.read_bytes()
    path.write_bytes(original_zip + b"changed after checkpoint")
    with pytest.raises(ArchiveError, match="SHA256"):
        run(local)
    assert coverage(catalog)["bundle"] == original.id
    path.write_bytes(original_zip)
    checksum = sidecar.read_text()
    sidecar.write_text(checksum[:64].upper() + checksum[64:])
    checksum_revision = run(local)
    key = "archive:spot:aggTrades:2025-01-01"
    assert checksum_revision.id != original.id
    assert (
        checksum_revision.facts[key].meta["checksum_sha256"]
        != original.facts[key].meta["checksum_sha256"]
    )
    with catalog.pin(original.id) as old:
        daily(mirror, START, 1, quantity="2")
        correction = run(local)
        assert (
            correction.facts[key].meta["source_sha256"]
            != old.facts[key].meta["source_sha256"]
        )
        assert (
            correction.facts[key].meta["supersedes_source_sha256"]
            == old.facts[key].meta["source_sha256"]
        )
        assert catalog.path(old.facts[key]).is_file()
        assert run(local).id == correction.id


def test_monthly_equivalence_and_rolling_intersecting_month_expiry(local):
    catalog, mirror, _ = local
    rows = [(START + timedelta(days=i), i + 1, "1") for i in range(31)]
    for day, identity, quantity in rows:
        daily(mirror, day, identity, quantity=quantity)
    end = date(2025, 2, 1)
    daily_bundle = run(local, end=end)
    write_archive(mirror, "2025-01", rows)
    monthly_bundle = run(local, end=end)
    month_key = "archive:spot:aggTrades:2025-01"
    assert set(monthly_bundle.facts) == {month_key, "rollup:spot:aggTrades:2025-01"}
    assert (
        monthly_bundle.context["archive"]["coverage"]["spot:aggTrades"]["covered_days"]
        == 31
    )
    with catalog.pin(monthly_bundle.id) as old:
        daily(mirror, end, 32)
        rolled = run(
            local, start=START + timedelta(days=1), end=end + timedelta(days=1)
        )
        assert rolled.facts[month_key].sha256 == old.facts[month_key].sha256
        assert (
            rolled.facts[month_key].meta["selection_start_ns"]
            == (START - date(1970, 1, 1)).days * DAY + DAY
        )
        assert (
            old.facts[month_key].meta["selection_start_ns"] + DAY
            == rolled.facts[month_key].meta["selection_start_ns"]
        )
        assert (
            rolled.context["archive"]["coverage"]["spot:aggTrades"]["expected_days"]
            == 31
        )
        assert (
            rolled.context["archive"]["coverage"]["spot:aggTrades"]["covered_days"]
            == 31
        )
    with catalog.pin(daily_bundle.id) as prior:
        assert len([key for key in prior.facts if key.startswith("archive:")]) == 31


def test_monthly_rejects_overlapping_incomplete_daily_alternative(local):
    catalog, mirror, _ = local
    daily(mirror, START, 1)
    original = run(local)
    # Daily day 1 omits ID 2. Monthly has both: equal first row/valid checksum is
    # not equivalence and must not silently erase this partial alternative.
    write_archive(mirror, "2025-01", [(START, 1, "1"), (START, 2, "1")])
    with pytest.raises(IntegrityError, match="economic or ID conflict"):
        run(local, end=date(2025, 2, 1))
    assert coverage(catalog)["bundle"] == original.id
    # Even if no previous daily was published, a mounted overlapping alternative
    # remains proof input, not a file discarded merely because monthly exists.
    other = Catalog(catalog.root.parent / "second")
    other.initialize()
    grant = replace(local[2], destination_root=other.root)
    with pytest.raises(IntegrityError, match="economic or ID conflict"):
        backfill(
            other,
            mirror,
            start=START,
            end=date(2025, 2, 1),
            grant=grant,
            legs=("spot",),
        )
    assert other.history() == []


def test_monthly_changed_economics_cannot_replace_prior_dailies(local):
    catalog, mirror, _ = local
    path, sidecar = daily(mirror, START, 1)
    original = run(local)
    path.unlink()
    sidecar.unlink()
    write_archive(mirror, "2025-01", [(START, 1, "2")])
    with pytest.raises(IntegrityError, match="economic or ID conflict"):
        run(local, end=date(2025, 2, 1))
    assert coverage(catalog)["bundle"] == original.id


def test_adjacent_day_month_seams_conflict_gap_and_um_sparse_domain(local):
    catalog, mirror, grant = local
    previous = date(2024, 12, 31)
    daily(mirror, previous, 1)
    write_archive(mirror, "2025-01", [(START, 1, "1")])
    with pytest.raises(IntegrityError, match="seam ID overlap"):
        run(local, start=previous, end=START + timedelta(days=1))
    write_archive(mirror, "2025-01", [(START, 3, "1")])
    gapped = run(local, start=previous, end=START + timedelta(days=1))
    report = gapped.context["archive"]["coverage"]["spot:aggTrades"]
    assert report["seams"][0]["status"] == "gap"
    assert not report["calendar_complete"]
    daily(mirror, START, 10, leg="um", product="trades")
    daily(mirror, START + timedelta(days=1), 20, leg="um", product="trades")
    raw = backfill(
        catalog,
        mirror,
        start=START,
        end=START + timedelta(days=2),
        grant=grant,
        legs=("um",),
        products=("trades",),
    )
    assert (
        raw.context["archive"]["coverage"]["um:trades"]["seams"][0]["status"]
        == "sparse_id_domain"
    )
    assert "archive:spot:aggTrades:2025-01" in raw.facts


def test_one_day_never_certifies_week_or_year_and_empty_month_days_are_gaps(local):
    _, mirror, _ = local
    write_archive(mirror, "2025-01", [(START, 1, "1")])
    bundle = run(local, end=date(2026, 1, 1))
    report = bundle.context["archive"]["coverage"]["spot:aggTrades"]
    assert report["expected_days"] == 365 and report["covered_days"] == 1
    assert not report["annual_complete"] and not report["calendar_complete"]
    assert not any(week["calendar_complete"] for week in report["weeks"])
    assert {interval["status"] for interval in report["intervals"]} == {
        "validated_rows",
        "empty_unverified",
        "missing",
    }
    assert all(
        interval["start_ns"] < interval["end_ns"] for interval in report["intervals"]
    )


def test_missing_rejected_and_expired_attempts_are_durable(local):
    catalog, mirror, grant = local
    missing = run(local)
    assert missing.context["archive"]["coverage"]["spot:aggTrades"]["covered_days"] == 0
    daily(mirror, START, 1)
    for replacement, error in (
        (None, UnknownPermission),
        (replace(grant, status="denied"), PermissionDenied),
        (replace(grant, archive_legs=frozenset({"um"})), PermissionDenied),
        (replace(grant, expires_at_ns=time.time_ns() - 1), PermissionExpired),
    ):
        with pytest.raises(error):
            backfill(
                catalog,
                mirror,
                start=START,
                end=START + timedelta(days=1),
                grant=replacement,
                legs=("spot",),
            )
    assert len(catalog.attempts()) == 5
    assert all(attempt["status"] == "failed" for attempt in catalog.attempts()[1:])
    assert coverage(catalog)["bundle"] == missing.id


def test_absolute_disk_reserve_before_staging_and_before_publication(
    local, monkeypatch
):
    from src.market_intelligence import policy

    catalog, mirror, _ = local
    prior = run(local)
    daily(mirror, START, 1)
    usage = SimpleNamespace(total=1024**3, used=1024**3, free=0)
    monkeypatch.setattr(policy.shutil, "disk_usage", lambda path: usage)
    monkeypatch.setattr(maintenance, "admit_space", policy.admit_space)
    with pytest.raises(ResourceLimit, match="disk reserve unmet"):
        run(local)
    assert not tuple((catalog.root / "archive-checkpoints").glob("*/fact.parquet"))
    assert coverage(catalog)["bundle"] == prior.id

    usage.free, usage.used = usage.total, 0
    compute_coverage = maintenance._coverage

    def exhaust_space_before_publication(*args, **kwargs):
        result = compute_coverage(*args, **kwargs)
        usage.free, usage.used = 0, usage.total
        return result

    with monkeypatch.context() as boundary:
        boundary.setattr(maintenance, "_coverage", exhaust_space_before_publication)
        with pytest.raises(ResourceLimit, match="disk reserve unmet"):
            run(local)
    assert coverage(catalog)["bundle"] == prior.id
    assert len(catalog.history()) == 1
    completed = {
        path: path.read_bytes()
        for path in (catalog.root / "archive-checkpoints").glob("*/fact.parquet")
    }
    assert len(completed) == 2

    def unexpected_conversion(*args, **kwargs):
        pytest.fail("durable archive and rollup checkpoints must be reused")

    monkeypatch.setattr(maintenance, "_convert", unexpected_conversion)
    monkeypatch.setattr(maintenance, "build_rollup", unexpected_conversion)
    usage.free, usage.used = usage.total, 0
    resumed = run(local)
    assert all(path.read_bytes() == content for path, content in completed.items())
    assert run(local).id == resumed.id
    assert len(catalog.history()) == 2


def test_expiry_rechecked_after_conversion_and_corrupt_checkpoint_denied(
    local, monkeypatch
):
    catalog, mirror, grant = local
    daily(mirror, START, 1)
    actual = maintenance._convert

    def expired(*args, **kwargs):
        meta = actual(*args, **kwargs)
        monkeypatch.setattr(maintenance.time, "time_ns", lambda: grant.expires_at_ns)
        return meta

    clock = time.time_ns
    monkeypatch.setattr(maintenance, "_convert", expired)
    with pytest.raises(PermissionExpired):
        run(local)
    assert catalog.history() == []
    monkeypatch.setattr(maintenance.time, "time_ns", clock)
    monkeypatch.setattr(maintenance, "_convert", actual)
    original = run(local)
    checkpoint = next(
        receipt.parent / "fact.parquet"
        for receipt in (catalog.root / "archive-checkpoints").glob("*/*.json")
        if json.loads(receipt.read_bytes())["descriptor"].get("key")
        == "archive:spot:aggTrades:2025-01-01"
    )
    checkpoint.write_bytes(b"corrupted checkpoint")
    with pytest.raises(IntegrityError, match="checkpoint Parquet"):
        run(local)
    assert coverage(catalog)["bundle"] == original.id


def grant_file(path, grant):
    values = asdict(grant)
    for name in ("start_date", "end_date"):
        values[name] = values[name].isoformat()
    values["destination_root"] = str(values["destination_root"])
    for name in ("operations", "archive_legs", "archive_products"):
        values[name] = sorted(values[name])
    path.write_text(json.dumps(values))
    path.chmod(0o600)
    return path


def test_private_operator_grant_file_is_not_requester_permission(local, tmp_path):
    _, _, grant = local
    path = grant_file(tmp_path / "private-grant.json", grant)
    assert load_grant(path) == grant
    path.chmod(0o644)
    with pytest.raises(PermissionDenied, match="private regular file"):
        load_grant(path)


@pytest.mark.parametrize("mixed", [False, True], ids=["annual", "monthly-daily"])
def test_authored_listing_calendar_never_certifies_source_bytes(mixed):
    # Independently authored calendar-only inputs; no files or observed inventory.
    start, end = (
        (date(2019, 7, 1), date(2020, 7, 1))
        if mixed
        else (date(2019, 1, 1), date(2020, 1, 1))
    )
    months = (
        [(2019, month) for month in range(7, 13)]
        + [(2020, month) for month in range(1, 7)]
        if mixed
        else [(2019, month) for month in range(1, 13)]
    )
    specs = [
        ArchiveSpec(leg, "aggTrades", f"{year}-{month:02d}")
        for leg in ("spot", "um")
        for year, month in months
        if not (mixed and leg == "um" and (year, month) == (2020, 2))
    ]
    fallback_days = (date(2020, 3, 1) - date(2020, 2, 1)).days
    if mixed:
        specs += [
            ArchiveSpec("um", "aggTrades", f"2020-02-{day:02d}")
            for day in range(1, fallback_days + 1)
        ]
    result = plan_inventory(specs, start=start, end=end)
    assert result["object_count"] == (12 + 11 + fallback_days if mixed else 2 * 12)
    assert result["missing_days"] == 0
    assert result["evidence"] == "listing_only"
    assert set(result["selected"]) == {
        f"archive:{spec.leg}:{spec.product}:{spec.period}" for spec in specs
    }
    assert sum(value["leg"] == "spot" for value in result["selected"].values()) == 12
    assert sum(value["leg"] == "um" for value in result["selected"].values()) == (
        11 + fallback_days if mixed else 12
    )
    # A listing supplies calendar bounds, never payload lengths or validation.
    assert all(
        set(value) == {"leg", "product", "period", "start_ns", "end_ns"}
        for value in result["selected"].values()
    )
    assert set(result["streams"]) == {"spot:aggTrades", "um:aggTrades"}
    for intervals in result["streams"].values():
        assert intervals[0]["start_ns"] == result["start_ns"]
        assert intervals[-1]["end_ns"] == result["end_ns"]
        assert all(
            interval["status"] == "listed_only"
            and interval["start_ns"] < interval["end_ns"]
            for interval in intervals
        )
        assert all(
            left["end_ns"] == right["start_ns"]
            for left, right in zip(intervals, intervals[1:])
        )
        covered_days = sum((i["end_ns"] - i["start_ns"]) // DAY for i in intervals)
        assert covered_days == (end - start).days


def test_windows_and_plan_remain_offline_half_open(local):
    catalog, mirror, _ = local
    assert calendar_window("fixed2025") == (START, date(2026, 1, 1))
    assert calendar_window("rolling", today=date(2024, 3, 1)) == (
        date(2023, 3, 2),
        date(2024, 3, 1),
    )
    daily(mirror, START, 1)
    daily(mirror, START + timedelta(days=1), 2)
    before = catalog.history(), catalog.attempts()
    result = plan(mirror, start=START, end=START + timedelta(days=1), legs=("spot",))
    assert set(result["selected"]) == {"archive:spot:aggTrades:2025-01-01"}
    assert (catalog.history(), catalog.attempts()) == before
    tomorrow = date(2026, 12, 3)
    with pytest.raises(ValueError, match="still-open"):
        run(local, start=tomorrow - timedelta(days=1), end=tomorrow)


def test_retained_missing_mirror_day_and_all_gap_advance_preserve_old_pin(local):
    catalog, mirror, _ = local
    path, sidecar = daily(mirror, START, 1)
    original = run(local)
    path.unlink()
    sidecar.unlink()
    advanced = run(local, end=START + timedelta(days=2))
    archive_key = "archive:spot:aggTrades:2025-01-01"
    rollup_key = "rollup:spot:aggTrades:2025-01-01"
    assert advanced.facts[archive_key].sha256 == original.facts[archive_key].sha256
    assert (
        advanced.facts[rollup_key].meta["parent_sha256"]
        == advanced.facts[archive_key].sha256
    )
    assert (
        advanced.context["archive"]["coverage"]["spot:aggTrades"]["covered_days"] == 1
    )
    missing = run(local, start=START + timedelta(days=2), end=START + timedelta(days=3))
    assert (
        missing.context["archive"]["start_ns"]
        == (START - date(1970, 1, 1)).days * DAY + 2 * DAY
    )
    assert not any(key.startswith(("archive:", "rollup:")) for key in missing.facts)
    report = missing.context["archive"]["coverage"]["spot:aggTrades"]
    assert report["covered_days"] == 0 and report["intervals"][0]["status"] == "missing"
    with catalog.pin(original.id) as prior:
        assert catalog.path(prior.facts[archive_key]).is_file()
        assert catalog.path(prior.facts[rollup_key]).is_file()


def test_reviewed_two_step_daily_correction_then_monthly_supersession(local):
    catalog, mirror, _ = local
    daily(mirror, START, 1)
    original = run(local)
    daily(mirror, START, 1, quantity="2")
    write_archive(mirror, "2025-01", [(START, 1, "2")])
    with pytest.raises(IntegrityError, match="economic or ID conflict"):
        run(local)
    assert coverage(catalog)["bundle"] == original.id
    corrected_daily = run(local, cadence="daily")
    assert "archive:spot:aggTrades:2025-01-01" in corrected_daily.facts
    monthly = run(local)
    assert set(monthly.facts) == {
        "archive:spot:aggTrades:2025-01",
        "rollup:spot:aggTrades:2025-01",
    }
    assert coverage(catalog, known_ns=original.known_ns)["bundle"] == original.id


def test_other_stream_window_is_not_clipped_and_full_week_is_exact(local):
    _, mirror, _ = local
    monday = date(2025, 1, 6)
    write_archive(
        mirror, "2025-01", [(monday + timedelta(days=i), i + 1, "1") for i in range(7)]
    )
    weekly = run(local, start=monday, end=monday + timedelta(days=7))
    report = weekly.context["archive"]["coverage"]["spot:aggTrades"]
    assert report["weeks"] == [
        {
            "start_ns": (monday - date(1970, 1, 1)).days * DAY,
            "end_ns": (monday - date(1970, 1, 1)).days * DAY + 7 * DAY,
            "covered_days": 7,
            "calendar_complete": True,
        }
    ]
    daily(mirror, START, 1, product="trades")
    other = run(local, products=("trades",))
    assert other.context["archive"]["coverage"]["spot:aggTrades"] == report
    assert (
        other.facts["archive:spot:aggTrades:2025-01"]
        == weekly.facts["archive:spot:aggTrades:2025-01"]
    )


def test_unsafe_existing_destination_is_rejected_without_chmod(local):
    catalog, mirror, _ = local
    daily(mirror, START, 1)
    catalog.root.chmod(0o777)
    with pytest.raises(PermissionDenied, match="operator-controlled"):
        run(local)
    assert catalog.root.stat().st_mode & 0o777 == 0o777
    assert catalog.history() == []


@pytest.fixture
def acquired(local, monkeypatch):
    from src.market_intelligence import acquisition, policy

    catalog, mirror, grant = local
    input_root = mirror.parent / "input"
    source, sidecar = daily(input_root, START, 1)
    authority = replace(
        grant,
        destination_root=mirror,
        start_date=START,
        end_date=START + timedelta(days=1),
    )
    monkeypatch.setattr(
        policy.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(total=1 << 40, used=0, free=1 << 40),
    )

    async def local_bounded(spec, archive, checksum, destination, *, check, **limits):
        check()
        meta = convert(
            spec,
            archive,
            checksum,
            destination,
            max_archive_bytes=limits["max_archive_bytes"],
            max_decoded_bytes=limits["max_decoded_bytes"],
        )
        destination.chmod(0o600)
        check()
        return meta

    monkeypatch.setattr(acquisition, "convert_bounded", local_bounded)
    spec = ArchiveSpec("spot", "aggTrades", START.isoformat())
    asyncio.run(
        acquisition.acquire(
            mirror,
            (spec,),
            authority,
            inventory={"spot/aggTrades/2025-01-01": (source, sidecar)},
        )
    )
    return spec, authority, input_root


def test_acquisition_parquet_reuse_and_companion_economics_are_atomic(
    local, monkeypatch, acquired
):
    from src.market_intelligence import acquisition
    from src.market_intelligence.rollups import scan_rollup

    catalog, mirror, grant = local
    spec, authority, input_root = acquired
    selected_path, selected_meta = acquisition.resolve_validated(mirror, spec)

    def forbidden(*args, **kwargs):
        raise AssertionError(
            "already-qualified acquisition bytes must not be normalized again"
        )

    monkeypatch.setattr(maintenance, "_convert", forbidden)
    original = run(local)
    archive_key, rollup_key = (
        "archive:spot:aggTrades:2025-01-01",
        "rollup:spot:aggTrades:2025-01-01",
    )
    assert original.facts[archive_key].sha256 == selected_meta["parquet_sha256"]
    assert selected_path.is_file()
    with catalog.pin(original.id) as pinned:
        rollup = pinned.facts[rollup_key]
        assert rollup.meta["parent_sha256"] == pinned.facts[archive_key].sha256
        assert rollup.meta["rights_expires_ns"] == grant.expires_at_ns
        rows = scan_rollup(
            catalog.path(rollup),
            start_ns=spec.start_ns,
            end_ns=spec.end_ns,
            check=lambda: None,
        )
        assert rows[0]["native_buy"] == 1 and rows[0]["quote_buy"] == 10
        assert rows[0]["full_market_coverage"] is False
    assert run(local).id == original.id
    source, sidecar = daily(input_root, START, 1, quantity="2")
    asyncio.run(
        acquisition.acquire(
            mirror,
            (spec,),
            authority,
            inventory={"spot/aggTrades/2025-01-01": (source, sidecar)},
        )
    )
    corrected = run(local)
    assert (
        corrected.facts[rollup_key].meta["parent_sha256"]
        == corrected.facts[archive_key].sha256
    )
    assert corrected.facts[rollup_key].sha256 != original.facts[rollup_key].sha256
    with catalog.pin(original.id) as prior:
        rows = scan_rollup(
            catalog.path(prior.facts[rollup_key]),
            start_ns=spec.start_ns,
            end_ns=spec.end_ns,
            check=lambda: None,
        )
        assert rows[0]["native_buy"] == 1


def test_grant_file_withdrawal_during_conversion_cannot_publish(local, monkeypatch):
    catalog, mirror, grant = local
    daily(mirror, START, 1)
    authority = grant_file(catalog.root.parent / "private-grant.json", grant)
    actual = maintenance._convert

    def withdrawn(*args, **kwargs):
        meta = actual(*args, **kwargs)
        authority.unlink()
        return meta

    monkeypatch.setattr(maintenance, "_convert", withdrawn)
    with pytest.raises(PermissionDenied, match="withdrawn"):
        backfill(
            catalog,
            mirror,
            start=START,
            end=START + timedelta(days=1),
            grant=authority,
            legs=("spot",),
        )
    assert catalog.history() == []
    assert catalog.attempts()[-1]["status"] == "failed"


def test_failed_rollup_keeps_prior_snapshot_and_parent_checkpoint(local, monkeypatch):
    catalog, mirror, _ = local
    daily(mirror, START, 1)
    prior = run(local)
    daily(mirror, START + timedelta(days=1), 2)
    build = maintenance.build_rollup

    def failed(*args, **kwargs):
        raise IntegrityError("controlled companion failure")

    monkeypatch.setattr(maintenance, "build_rollup", failed)
    with pytest.raises(IntegrityError, match="companion failure"):
        run(local, end=START + timedelta(days=2))
    assert coverage(catalog)["bundle"] == prior.id
    monkeypatch.setattr(maintenance, "build_rollup", build)
    resumed = run(local, end=START + timedelta(days=2))
    key = "archive:spot:aggTrades:2025-01-02"
    assert (
        resumed.facts["rollup:spot:aggTrades:2025-01-02"].meta["parent_sha256"]
        == resumed.facts[key].sha256
    )


@pytest.mark.parametrize("budget", ["bytes", "requests", "object", "partition"])
def test_acquired_budget_rejects_before_selected_body_resolution(
    local, acquired, monkeypatch, budget
):
    from src.market_intelligence import acquisition

    catalog, mirror, grant = local
    spec, _, _ = acquired
    selected = acquisition.inspect_selection(mirror, spec)
    caps = {
        "bytes": {"max_bytes": selected.archive_size + selected.sidecar_size - 1},
        "requests": {"max_requests": 1},
        "object": {"max_request_bytes": selected.archive_size - 1},
        "partition": {"max_partition_bytes": selected.parquet_size - 1},
    }

    def forbidden(*args, **kwargs):
        pytest.fail("a rejected inventory must not resolve or hash selected bodies")

    monkeypatch.setattr(acquisition, "resolve_input", forbidden)
    monkeypatch.setattr(acquisition, "resolve_validated", forbidden)
    monkeypatch.setattr(acquisition, "_hash", forbidden)
    monkeypatch.setattr(maintenance, "_hash", forbidden)
    with pytest.raises(ResourceLimit):
        run((catalog, mirror, replace(grant, **caps[budget])))
    assert catalog.history() == []
    assert catalog.attempts()[-1]["status"] == "failed"


def test_acquired_plan_is_listing_even_when_payload_and_sidecar_are_corrupt(
    local, acquired, monkeypatch
):
    from src.market_intelligence import acquisition

    catalog, mirror, _ = local
    spec, _, _ = acquired
    selected = acquisition.inspect_selection(mirror, spec)
    selected.archive.write_bytes(b"not a ZIP")
    selected.sidecar.write_bytes(b"not a checksum")

    def forbidden(*args, **kwargs):
        pytest.fail("a listing plan must not read or verify selected bodies")

    monkeypatch.setattr(acquisition, "resolve_input", forbidden)
    monkeypatch.setattr(acquisition, "resolve_validated", forbidden)
    monkeypatch.setattr(acquisition, "_hash", forbidden)
    monkeypatch.setattr(maintenance, "_blocks", forbidden)
    result = plan(mirror, start=START, end=START + timedelta(days=1), legs=("spot",))
    assert result["evidence"] == "listing_only"
    assert result["listed_input_bytes"] == len(b"not a ZIPnot a checksum")
    assert result["streams"]["spot:aggTrades"] == [
        {
            "start_ns": spec.start_ns,
            "end_ns": spec.end_ns,
            "key": "archive:spot:aggTrades:2025-01-01",
            "status": "listed_only",
        }
    ]
    assert catalog.history() == [] and catalog.attempts() == []


@pytest.mark.parametrize("selected", [False, True])
def test_replaced_inventory_input_is_rejected_before_any_source_read(
    local, acquired, monkeypatch, selected
):
    from src.market_intelligence import acquisition

    catalog, mirror, grant = local
    spec, _, _ = acquired
    if selected:
        path = acquisition.inspect_selection(mirror, spec).archive
    else:
        mirror = mirror.parent / "legacy"
        mirror.mkdir()
        path, _ = daily(mirror, START, 1)
    inventory = maintenance.list_local
    charged = []
    consume = maintenance._Admission.consume_source

    def replace_after_inventory(*args, **kwargs):
        objects = inventory(*args, **kwargs)
        replacement = path.with_suffix(".replacement")
        with replacement.open("wb") as stream:
            stream.truncate(grant.max_request_bytes + 1)
        replacement.replace(path)
        return objects

    def record(self, size):
        charged.append(size)
        consume(self, size)

    monkeypatch.setattr(maintenance, "list_local", replace_after_inventory)
    monkeypatch.setattr(maintenance._Admission, "consume_source", record)
    with pytest.raises((IntegrityError, ValueError)):
        run((catalog, mirror, grant))
    # A legacy checksum may precede the ZIP identity check; the replaced ZIP
    # itself must never consume a byte, much less the newly substituted size.
    assert sum(charged) <= 4096
    assert catalog.history() == []


def test_ambiguous_mirror_duplicates_reject_before_body_reads(local, monkeypatch):
    catalog, mirror, _ = local
    source, sidecar = daily(mirror, START, 1)
    duplicate = (
        mirror / "data" / "spot" / "daily" / "aggTrades" / "BTCUSDT" / source.name
    )
    duplicate.parent.mkdir(parents=True)
    duplicate.write_bytes(source.read_bytes())
    duplicate.with_name(duplicate.name + ".CHECKSUM").write_bytes(sidecar.read_bytes())

    def forbidden(*args, **kwargs):
        pytest.fail("ambiguous inventory must not read either pair")

    monkeypatch.setattr(maintenance, "_blocks", forbidden)
    with pytest.raises(IntegrityError, match="ambiguous mirror"):
        run(local)
    assert catalog.history() == []


def test_exact_source_budget_preserves_acquired_proof_and_noop(local, acquired):
    from src.market_intelligence import acquisition

    catalog, mirror, grant = local
    spec, _, _ = acquired
    selected = acquisition.inspect_selection(mirror, spec)
    grant = replace(grant, max_bytes=selected.archive_size + selected.sidecar_size)
    original = run((catalog, mirror, grant))
    assert run((catalog, mirror, grant)).id == original.id
    meta = original.facts["archive:spot:aggTrades:2025-01-01"].meta
    assert meta["source_sha256"] == selected.sha
    assert meta["checksum_sha256"] == selected.checksum_sha
    assert meta["crc_verified"] is True and meta["full_readback"] is True
    assert meta["zip_crc32"]


@pytest.mark.parametrize("part", ["archive", "checksum"])
def test_source_growth_never_reads_beyond_inventory_reservation(
    local, monkeypatch, part
):
    catalog, mirror, grant = local
    source, sidecar = daily(mirror, START, 1)
    size = source.stat().st_size + sidecar.stat().st_size
    target = source if part == "archive" else sidecar
    blocks = maintenance._blocks
    consumed = 0

    def growing(path, *args, **kwargs):
        nonlocal consumed
        for block in blocks(path, *args, **kwargs):
            consumed += len(block)
            yield block
            if path == target:
                with target.open("ab") as stream:
                    stream.write(b"x" * 8192)

    monkeypatch.setattr(maintenance, "_blocks", growing)
    with pytest.raises(IntegrityError, match="changed"):
        run((catalog, mirror, replace(grant, max_bytes=size)))
    assert consumed <= size
    assert catalog.history() == []


@pytest.mark.parametrize("part", ["parquet", "metadata"])
def test_changed_selected_proof_is_rejected_before_proof_body_read(
    local, acquired, monkeypatch, part
):
    from src.market_intelligence import acquisition

    catalog, mirror, grant = local
    spec, _, _ = acquired
    selected = acquisition.inspect_selection(mirror, spec)
    path = getattr(selected, part)
    inventory = maintenance.list_local
    read_selected = acquisition._read_selected
    proof_reads = []

    def record_proof_read(candidate, *args, **kwargs):
        if candidate == path:
            kwargs["consume"] = proof_reads.append
        return read_selected(candidate, *args, **kwargs)

    def replace_after_inventory(*args, **kwargs):
        objects = inventory(*args, **kwargs)
        replacement = path.with_suffix(".replacement")
        with replacement.open("wb") as stream:
            stream.truncate(grant.max_partition_bytes + 1)
        replacement.replace(path)
        return objects

    monkeypatch.setattr(maintenance, "list_local", replace_after_inventory)
    monkeypatch.setattr(acquisition, "_read_selected", record_proof_read)
    with pytest.raises(ValueError, match="changed"):
        run(local)
    assert catalog.history() == []
    assert proof_reads == []
