"""Controlled HTTP and authored ZIPs only; no test contacts a provider."""

import asyncio
from contextlib import closing
from dataclasses import asdict, replace
from datetime import date
import hashlib
import io
import json
import sqlite3
import subprocess
import sys
from types import SimpleNamespace
import zipfile

import httpx
import pytest

from src.market_intelligence import acquisition as acq
from src.market_intelligence import policy
from src.market_intelligence.archive import ArchiveError, ArchiveSpec


NOW = 1_738_454_400_000_000_000  # 2025-02-02 UTC
SPEC = ArchiveSpec("spot", "aggTrades", "2025-01-01")
ROW = "7,93576.00000000,0.00136000,42,42,1735689600000000,False,True\n"
PARTITION = 1 << 20


def archive(body=ROW, spec=SPEC):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as container:
        container.writestr(spec.basename[:-4] + ".csv", body)
    raw = buffer.getvalue()
    sidecar = (
        hashlib.sha256(raw).hexdigest().encode()
        + b"  "
        + spec.basename.encode()
        + b"\n"
    )
    return raw, sidecar


@pytest.fixture
def environment(monkeypatch):
    clock = {"now": NOW}
    monkeypatch.setattr(acq.time, "time_ns", lambda: clock["now"])
    monkeypatch.setattr(
        policy.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(total=1 << 40, used=0, free=1 << 40),
    )
    return clock


def grant(root, **changes):
    value = policy.Grant(
        id="controlled-acquisition",
        source=policy.BINANCE_ARCHIVE,
        operations=frozenset({"archive", "checksum"}),
        population="BTCUSDT",
        start_date=date(2025, 1, 1),
        end_date=date(2025, 2, 1),
        destination_root=root,
        expires_at_ns=NOW + 3600 * 10**9,
        max_requests=20,
        max_bytes=20 * PARTITION,
        max_request_bytes=PARTITION,
        max_seconds=120,
        max_partition_bytes=PARTITION,
        max_staging_bytes=3 * PARTITION,
        rights_reference="authored engineering fixture only",
        status="granted",
        archive_legs=frozenset({"spot", "um"}),
        archive_products=frozenset({"aggTrades", "trades", "1m"}),
    )
    return replace(value, **changes)


class Body(httpx.AsyncByteStream):
    def __init__(self, data):
        self.data = data

    async def __aiter__(self):
        midpoint = len(self.data) // 2
        yield self.data[:midpoint]
        yield self.data[midpoint:]


@pytest.fixture
def source(monkeypatch):
    state = {"pair": archive(), "calls": [], "statuses": {}, "encoding": "identity"}
    original = httpx.AsyncClient

    def respond(request):
        state["calls"].append(request)
        assert request.method == "GET"
        assert request.url.host == "data.binance.vision"
        assert not any(
            name in request.headers
            for name in ("authorization", "proxy-authorization", "cookie")
        )
        checksum = request.url.path.endswith(".CHECKSUM")
        return httpx.Response(
            state["statuses"].get(checksum, 200),
            headers={"content-encoding": state["encoding"]},
            stream=Body(state["pair"][1 if checksum else 0]),
        )

    def client(**kwargs):
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False
        return original(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    return state


def acquire(root, authority=None, **kwargs):
    return asyncio.run(acq.acquire(root, (SPEC,), authority or grant(root), **kwargs))


def counters(root):
    with closing(sqlite3.connect(root / acq._LEDGER)) as db:
        return db.execute("SELECT requests,bytes FROM grants").fetchone()


def write_grant(path, authority):
    values = asdict(authority)
    for key in ("start_date", "end_date", "destination_root"):
        values[key] = str(values[key])
    for key in ("operations", "archive_legs", "archive_products"):
        values[key] = sorted(values[key])
    path.write_text(json.dumps(values))


def mounted(root, pair):
    root.mkdir(exist_ok=True)
    raw, sidecar = root / SPEC.basename, root / (SPEC.basename + ".CHECKSUM")
    raw.write_bytes(pair[0])
    sidecar.write_bytes(pair[1])
    return {acq._key(SPEC): (raw, sidecar)}


def test_offline_plan_and_cli_never_initialize_or_contact(
    tmp_path, environment, source, capsys
):
    root = tmp_path / "absent"
    acq.main(
        [
            "--mirror",
            str(root),
            "--start",
            "2025-01-01",
            "--end",
            "2025-01-02",
            "--leg",
            "spot",
            "--product",
            "aggTrades",
        ]
    )
    result = json.loads(capsys.readouterr().out)
    assert result[0]["action"] == "discover_checksum"
    assert result[0]["completed_utc"] and not result[0]["network"]
    assert not root.exists() and source["calls"] == []


def test_restart_rechecks_sidecar_without_redownloading_zip(
    tmp_path, environment, source
):
    assert acquire(tmp_path)[0]["status"] == "published"
    original = acq.resolve_input(tmp_path, SPEC)
    assert original[0].read_bytes() == source["pair"][0]
    assert acquire(tmp_path)[0]["status"] == "unchanged"
    assert acq.resolve_input(tmp_path, SPEC) == original
    assert [r.url.path.endswith(".CHECKSUM") for r in source["calls"]] == [
        True,
        False,
        True,
    ]
    assert counters(tmp_path) == (3, PARTITION + 8192)


def test_revision_retains_previous_pair_and_validated_output(
    tmp_path, environment, source
):
    acquire(tmp_path)
    old = acq.resolve_input(tmp_path, SPEC)
    old_bytes = old[0].read_bytes()
    source["pair"] = archive(ROW.replace("93576.00000000", "93577.00000000"))
    assert acquire(tmp_path)[0]["status"] == "published"
    new = acq.resolve_input(tmp_path, SPEC)
    assert new[0] != old[0]
    assert old[0].read_bytes() == old_bytes
    assert new[0].read_bytes() == source["pair"][0]
    metadata = json.loads((new[0].parent / "metadata.json").read_bytes())
    assert metadata["full_readback"] and metadata["crc_verified"]
    assert metadata["source_sha256"] == hashlib.sha256(source["pair"][0]).hexdigest()
    assert (new[0].parent / "validated.parquet").is_file()


@pytest.mark.parametrize("failure", ["digest", "schema", "name"])
def test_rejected_revision_never_replaces_known_good(
    tmp_path, environment, source, failure
):
    acquire(tmp_path)
    old = acq.resolve_input(tmp_path, SPEC)
    pair = archive(ROW.replace("93576.00000000", "93577.00000000"))
    if failure == "digest":
        pair = (b"bad archive bytes", pair[1])
    elif failure == "schema":
        pair = archive("wrong,schema\n")
    else:
        pair = (pair[0], pair[1].replace(SPEC.basename.encode(), b"another.zip"))
    source["pair"] = pair
    with pytest.raises((ValueError, ArchiveError)):
        acquire(tmp_path)
    assert acq.resolve_input(tmp_path, SPEC) == old
    assert old[0].is_file()


@pytest.mark.parametrize("checksum", [True, False])
def test_missing_pair_is_gap_not_zero_or_replacement(
    tmp_path, environment, source, checksum
):
    acquire(tmp_path)
    old = acq.resolve_input(tmp_path, SPEC)
    source["pair"] = archive(ROW.replace("93576.00000000", "93577.00000000"))
    source["statuses"][checksum] = 404
    assert acquire(tmp_path)[0]["status"] == "gap"
    assert acq.resolve_input(tmp_path, SPEC) == old


@pytest.mark.parametrize("status", [403, 451, 429, 301, 500])
def test_source_stop_has_no_retry_or_redirect(tmp_path, environment, source, status):
    source["statuses"][True] = status
    with pytest.raises(policy.PermissionDenied, match=f"HTTP {status}"):
        acquire(tmp_path)
    assert len(source["calls"]) == 1
    assert acq.resolve_input(tmp_path, SPEC) is None
    assert counters(tmp_path) == (1, 4096)


@pytest.mark.parametrize("limit", ["requests", "bytes"])
def test_restart_does_not_refund_successful_short_requests(
    tmp_path, environment, source, limit
):
    authority = grant(
        tmp_path,
        **(
            {"max_requests": 2}
            if limit == "requests"
            else {"max_bytes": PARTITION + 4096}
        ),
    )
    acquire(tmp_path, authority)
    with pytest.raises(policy.ResourceLimit, match="persistent"):
        acquire(tmp_path, authority)
    assert len(source["calls"]) == 2
    assert counters(tmp_path) == (2, PARTITION + 4096)


def test_grant_identity_cannot_reset_counters(tmp_path, environment, source):
    acquire(tmp_path)
    with pytest.raises(policy.PermissionDenied, match="identity changed"):
        acquire(tmp_path, grant(tmp_path, max_requests=100))
    assert len(source["calls"]) == 2


def test_persistent_deadline_applies_after_restart(tmp_path, environment, source):
    acquire(tmp_path)
    environment["now"] += 121 * 10**9
    with pytest.raises(policy.ResourceLimit, match="persistent acquisition deadline"):
        acquire(tmp_path)
    assert len(source["calls"]) == 2


def test_mounted_inventory_never_falls_back_to_network(tmp_path, environment, source):
    inputs = mounted(tmp_path / "provider", archive())
    assert acquire(tmp_path, inventory=inputs)[0]["status"] == "published"
    assert acquire(tmp_path, inventory=inputs)[0]["status"] == "unchanged"
    assert acquire(tmp_path, inventory={})[0]["status"] == "gap"
    inputs[acq._key(SPEC)][1].unlink()
    with pytest.raises(FileNotFoundError):
        acquire(tmp_path, inventory=inputs)
    assert source["calls"] == []


def test_selected_tampering_is_not_treated_as_missing(tmp_path, environment, source):
    acquire(tmp_path)
    selected = acq.resolve_input(tmp_path, SPEC)
    selected[0].write_bytes(b"tampered")
    with pytest.raises(ValueError, match="archive integrity"):
        acquire(tmp_path)
    assert len(source["calls"]) == 2


def test_incomplete_calendar_and_annual_grants_fail_before_io(
    tmp_path, environment, source
):
    with pytest.raises(policy.PermissionDenied, match="annual/broad"):
        acquire(tmp_path, grant(tmp_path, end_date=date(2026, 1, 1)))
    current = ArchiveSpec("spot", "aggTrades", "2025-02-02")
    authority = grant(tmp_path, start_date=date(2025, 2, 1), end_date=date(2025, 3, 1))
    with pytest.raises(policy.PermissionDenied, match="incomplete UTC"):
        asyncio.run(acq.acquire(tmp_path, (current,), authority))
    assert source["calls"] == [] and not (tmp_path / acq._LEDGER).exists()


def test_monthly_selection_has_exact_whole_month_bounds():
    selected = acq.selections(
        date(2025, 1, 1),
        date(2025, 2, 1),
        legs=["um"],
        products=["trades"],
        cadence="monthly",
    )
    assert selected == (ArchiveSpec("um", "trades", "2025-01"),)
    with pytest.raises(ValueError):
        acq.selections(
            date(2025, 1, 2),
            date(2025, 2, 1),
            legs=["um"],
            products=["trades"],
            cadence="monthly",
        )


@pytest.mark.parametrize(
    "phase", ["download", "before_rename", "after_rename", "after_select"]
)
def test_process_crash_preserves_atomic_pair_and_nonrefundable_budget(
    tmp_path,
    environment,
    source,
    phase,
):
    acquire(tmp_path)
    old = acq.resolve_input(tmp_path, SPEC)
    old_bytes = old[0].read_bytes()
    inputs = mounted(
        tmp_path / "provider", archive(ROW.replace("93576.00000000", "93577.00000000"))
    )
    grant_file = tmp_path / "grant.json"
    write_grant(grant_file, grant(tmp_path))
    script = r"""
import asyncio, os, sys
from pathlib import Path
from types import SimpleNamespace
from src.market_intelligence import acquisition as a, policy
from src.market_intelligence.archive import ArchiveSpec
root, phase = Path(sys.argv[1]), sys.argv[2]
a.time.time_ns = lambda: 1738454400000000000
policy.shutil.disk_usage = lambda _: SimpleNamespace(total=1<<40, used=0, free=1<<40)
async def no_network(self):
    raise AssertionError("network forbidden in crash subprocess")
    yield b""
policy.Permit.aiter_bytes = no_network
spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
if phase == "download":
    original = policy.Permit.consume
    def consume(self, size):
        original(self, size)
        if self.destination.name.endswith(".zip"):
            os._exit(71)
    policy.Permit.consume = consume
elif phase == "after_select":
    original = a.sqlite3.connect
    class CrashConnection(a.sqlite3.Connection):
        selected = False
        def execute(self, sql, *args):
            result = super().execute(sql, *args)
            if sql.startswith("INSERT OR REPLACE INTO selected"):
                self.selected = True
            return result
        def __exit__(self, *args):
            result = super().__exit__(*args)
            if self.selected:
                os._exit(71)
            return result
    a.sqlite3.connect = lambda *args, **kwargs: original(*args, factory=CrashConnection, **kwargs)
else:
    original = a.os.rename
    def rename(source, destination):
        if phase == "before_rename":
            os._exit(71)
        original(source, destination)
        os._exit(71)
    a.os.rename = rename
inputs = {a._key(spec): (root / "provider" / spec.basename,
                         root / "provider" / (spec.basename + ".CHECKSUM"))}
asyncio.run(a.acquire(root, (spec,), a.load_grant(root / "grant.json"), inventory=inputs))
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path), phase],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 71, result.stderr
    if phase == "after_select":
        assert (
            acq.resolve_input(tmp_path, SPEC)[0].read_bytes()
            == inputs[acq._key(SPEC)][0].read_bytes()
        )
    else:
        assert acq.resolve_input(tmp_path, SPEC) == old
    assert old[0].read_bytes() == old_bytes
    assert counters(tmp_path) == (4, 2 * (PARTITION + 4096))
    expected = "unchanged" if phase == "after_select" else "published"
    assert acquire(tmp_path, inventory=inputs)[0]["status"] == expected
    assert (
        acq.resolve_input(tmp_path, SPEC)[0].read_bytes()
        == inputs[acq._key(SPEC)][0].read_bytes()
    )
    assert old[0].read_bytes() == old_bytes
    with closing(sqlite3.connect(tmp_path / acq._LEDGER)) as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM attempts WHERE status='interrupted'"
            ).fetchone()[0]
            == 1
        )


def test_clock_rollback_cannot_renew_restart_deadline(tmp_path, environment, source):
    acquire(tmp_path)
    environment["now"] -= 10**9
    with pytest.raises(policy.ResourceLimit, match="clock regressed"):
        acquire(tmp_path)
    assert len(source["calls"]) == 2


def test_oversized_body_is_rejected_before_publication(tmp_path, environment, source):
    authority = grant(tmp_path, max_request_bytes=128)
    with pytest.raises(policy.ResourceLimit, match="byte cap"):
        acquire(tmp_path, authority)
    assert acq.resolve_input(tmp_path, SPEC) is None
    assert counters(tmp_path) == (2, 256)


def test_invalid_inventory_does_not_allow_urls_or_duplicate_names(tmp_path):
    path = tmp_path / "inventory.json"
    row = {
        "leg": "spot",
        "product": "aggTrades",
        "period": "2025-01-01",
        "archive": "https://data.binance.vision/" + SPEC.basename,
        "checksum": "/mounted/" + SPEC.basename + ".CHECKSUM",
    }
    path.write_text(json.dumps([row]))
    with pytest.raises(ValueError, match="absolute local"):
        acq.load_inventory(path)
    row["archive"] = "/mounted/" + SPEC.basename
    path.write_text(json.dumps([row, row]))
    with pytest.raises(ValueError, match="duplicate"):
        acq.load_inventory(path)


@pytest.mark.parametrize("mode", ["http", "mounted"])
def test_tiny_disk_output_cap_retains_known_good(tmp_path, environment, source, mode):
    acquire(tmp_path)
    old = acq.resolve_input(tmp_path, SPEC)
    source["pair"] = archive(ROW.replace("93576.00000000", "93577.00000000"))
    inputs = (
        mounted(tmp_path / "provider", source["pair"]) if mode == "mounted" else None
    )
    authority = grant(
        tmp_path,
        id="controlled-small-output",
        max_partition_bytes=512,
        max_request_bytes=512,
    )
    with pytest.raises(policy.ResourceLimit):
        acquire(tmp_path, authority, inventory=inputs)
    assert acq.resolve_input(tmp_path, SPEC) == old
    assert not list(tmp_path.glob(".staging-*"))
    assert len(source["calls"]) == (2 if mode == "mounted" else 4)
    with closing(sqlite3.connect(tmp_path / acq._LEDGER)) as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM attempts WHERE status='failed'"
            ).fetchone()[0]
            == 1
        )


@pytest.mark.parametrize("failure", ["revocation", "disk"])
def test_conversion_rechecks_revocation_and_real_reserve(
    tmp_path,
    environment,
    source,
    monkeypatch,
    failure,
):
    acquire(tmp_path)
    old = acq.resolve_input(tmp_path, SPEC)
    source["pair"] = archive(ROW.replace("93576.00000000", "93577.00000000"))
    authority = grant(tmp_path)
    grant_file = tmp_path / "grant.json"
    write_grant(grant_file, authority)
    original = acq._Run.conversion_check
    calls = 0

    def check(run):
        nonlocal calls
        calls += 1
        if calls == 2:
            if failure == "revocation":
                write_grant(grant_file, replace(authority, status="denied"))
            else:
                monkeypatch.setattr(
                    policy.shutil,
                    "disk_usage",
                    lambda path: SimpleNamespace(total=1 << 40, used=1 << 40, free=0),
                )
        original(run)

    monkeypatch.setattr(acq._Run, "conversion_check", check)
    error = policy.PermissionDenied if failure == "revocation" else policy.ResourceLimit
    with pytest.raises(error):
        acquire(tmp_path, authority, grant_file=grant_file)
    assert calls == 2
    assert acq.resolve_input(tmp_path, SPEC) == old
    assert not list(tmp_path.glob(".staging-*"))


def test_verified_normalized_generation_is_reusable_and_private(
    tmp_path, environment, source
):
    before = tmp_path / "before"
    before.write_bytes(b"ordinary caller-owned file")
    acquire(tmp_path)
    parquet, metadata = acq.resolve_validated(tmp_path, SPEC)
    assert (
        hashlib.sha256(parquet.read_bytes()).hexdigest() == metadata["parquet_sha256"]
    )
    assert metadata["full_readback"]
    assert parquet.stat().st_mode & 0o077 == 0
    after = tmp_path / "after"
    after.write_bytes(b"ordinary caller-owned file")
    assert after.stat().st_mode == before.stat().st_mode
    parquet.write_bytes(b"corrupt normalized output")
    with pytest.raises(ValueError, match="Parquet integrity"):
        acq.resolve_validated(tmp_path, SPEC)


def test_shared_writable_grant_file_is_rejected(tmp_path, environment):
    path = tmp_path / "grant.json"
    write_grant(path, grant(tmp_path))
    path.chmod(0o666)
    with pytest.raises(policy.PermissionDenied, match="owner controlled"):
        acq.load_grant(path)


def test_recovery_skips_active_child_and_foreign_data(tmp_path, environment):
    import fcntl

    attempt = "a" * 32
    stage = tmp_path / (".staging-" + attempt)
    stage.mkdir()
    (stage / SPEC.basename).write_bytes(b"authored partial")
    lease = stage / "validated.parquet.lease"
    foreign = tmp_path / ".staging-not-an-acquisition-attempt"
    foreign.mkdir()
    (foreign / "keep").write_bytes(b"user-owned")
    with acq._writer(tmp_path) as db, db:
        db.execute(
            "INSERT INTO attempts VALUES (?,?,?,'running','')",
            (attempt, acq._key(SPEC), NOW),
        )
    with lease.open("w+b") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert acq.recover_staging(tmp_path)[0]["status"] == "active_conversion"
        assert stage.exists()
    assert acq.recover_staging(tmp_path)[0]["status"] == "recovered"
    assert not stage.exists()
    assert (foreign / "keep").read_bytes() == b"user-owned"


def test_retention_tracks_all_revisions_and_withdrawal_without_deletion(
    tmp_path, environment, source
):
    authority = grant(tmp_path)
    grant_file = tmp_path / "grant.json"
    write_grant(grant_file, authority)
    acquire(tmp_path, authority, grant_file=grant_file)
    old = acq.resolve_input(tmp_path, SPEC)
    source["pair"] = archive(ROW.replace("93576.00000000", "93577.00000000"))
    acquire(tmp_path, authority, grant_file=grant_file)
    report = acq.retention_report(tmp_path)
    assert sum(row["selected"] for row in report) == 1
    assert all(row["present"] and row["retained_bytes"] > 0 for row in report)
    assert len(report) == 2
    write_grant(grant_file, replace(authority, status="denied"))
    assert {row["rights"] for row in acq.retention_report(tmp_path)} == {
        "changed_or_withdrawn_rights_review"
    }
    assert acq.recover_staging(tmp_path) == []
    assert old[0].exists()
    assert acq.resolve_input(tmp_path, SPEC)[0].exists()


@pytest.mark.parametrize("renewal_seconds", [1800, 7200])
@pytest.mark.parametrize("phase", ["before_rename", "after_rename"])
def test_crashed_install_uses_actual_installing_rights(
    tmp_path, environment, renewal_seconds, phase
):
    inputs = mounted(tmp_path / "provider", archive())
    original = grant(tmp_path)
    original_file = tmp_path / "original-grant.json"
    write_grant(original_file, original)
    script = r"""
import asyncio, os, sys
from pathlib import Path
from types import SimpleNamespace
from src.market_intelligence import acquisition as a, policy
from src.market_intelligence.archive import ArchiveSpec
root, phase = Path(sys.argv[1]), sys.argv[2]
a.time.time_ns = lambda: 1738454400000000000
policy.shutil.disk_usage = lambda _: SimpleNamespace(total=1<<40, used=0, free=1<<40)
spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
original = a.os.rename
def rename(source, destination):
    if phase == "after_rename":
        original(source, destination)
    os._exit(71)
a.os.rename = rename
inputs = {a._key(spec): (root / "provider" / spec.basename,
                         root / "provider" / (spec.basename + ".CHECKSUM"))}
grant_file = root / "original-grant.json"
asyncio.run(a.acquire(root, (spec,), a.load_grant(grant_file),
                     inventory=inputs, grant_file=grant_file))
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path), phase],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 71, result.stderr
    assert acq.inspect_selection(tmp_path, SPEC) is None
    with closing(sqlite3.connect(tmp_path / acq._LEDGER)) as db:
        assert db.execute("SELECT COUNT(*) FROM generations").fetchone()[0] == 0
        first_intent = db.execute("SELECT * FROM generation_intents").fetchone()
        assert first_intent[4] == original.id
    crash_report = acq.retention_report(tmp_path)
    if phase == "before_rename":
        assert crash_report == []
    else:
        assert len(crash_report) == 1
        assert crash_report[0]["grant_id"] == original.id
        assert crash_report[0]["present"] and not crash_report[0]["selected"]
    renewed = grant(
        tmp_path,
        id="renewed-installing-rights",
        expires_at_ns=NOW + renewal_seconds * 10**9,
        rights_reference="renewed controlled installing decision",
    )
    renewed_file = tmp_path / "renewed-grant.json"
    write_grant(renewed_file, renewed)
    assert (
        acquire(tmp_path, renewed, inventory=inputs, grant_file=renewed_file)[0][
            "status"
        ]
        == "published"
    )
    selected = acq.inspect_selection(tmp_path, SPEC)
    _, metadata = acq.resolve_validated(tmp_path, SPEC, selection=selected)
    installing = renewed if phase == "before_rename" else original
    installing_file = renewed_file if phase == "before_rename" else original_file
    assert metadata["grant_id"] == installing.id
    assert metadata["rights_reference"] == installing.rights_reference
    retained = sum(p.stat().st_size for p in selected.archive.parent.iterdir())
    with closing(sqlite3.connect(tmp_path / acq._LEDGER)) as db:
        assert db.execute(
            "SELECT retained_bytes,grant_id,expires_ns,grant_file,grant_sha FROM generations"
        ).fetchone() == (
            retained,
            installing.id,
            installing.expires_at_ns,
            str(installing_file),
            hashlib.sha256(installing_file.read_bytes()).hexdigest(),
        )
        assert (
            db.execute(
                "SELECT * FROM generation_intents WHERE attempt=?", (first_intent[0],)
            ).fetchone()
            == first_intent
        )
        assert db.execute(
            "SELECT status FROM attempts WHERE id=?", (first_intent[0],)
        ).fetchone() == ("interrupted",)
    report = acq.retention_report(tmp_path)
    assert report[0]["grant_id"] == installing.id
    assert report[0]["expires_ns"] == installing.expires_at_ns
    assert report[0]["retained_bytes"] == retained
    assert report[0]["selected"] and report[0]["present"]
    environment["now"] = installing.expires_at_ns
    assert acq.retention_report(tmp_path)[0]["rights"] == "expired_rights_review"


@pytest.mark.parametrize("phase", ["hash", "convert", "commit"])
def test_identical_grant_replacement_interrupts_selection(
    tmp_path, environment, source, monkeypatch, phase
):
    acquire(tmp_path)
    old = acq.resolve_input(tmp_path, SPEC)
    source["pair"] = archive(ROW.replace("93576.00000000", "93577.00000000"))
    authority = grant(tmp_path)
    grant_file = tmp_path / "grant.json"
    write_grant(grant_file, authority)
    grant_bytes = grant_file.read_bytes()
    replaced = False

    def replace_file():
        nonlocal replaced
        if not replaced:
            replacement = tmp_path / "replacement.json"
            replacement.write_bytes(grant_bytes)
            replacement.replace(grant_file)
            replaced = True

    if phase == "hash":
        original = acq._read_selected

        def read_selected(path, identity, *, check, consume, collect=False):
            calls = 0

            def check_replacement():
                nonlocal calls
                calls += 1
                if path.suffix == ".zip" and calls == 4:
                    replace_file()
                check()

            return original(
                path,
                identity,
                check=check_replacement,
                consume=consume,
                collect=collect,
            )

        monkeypatch.setattr(acq, "_read_selected", read_selected)
    elif phase == "convert":
        original = acq._Run.conversion_check
        calls = 0

        def conversion_check(run):
            nonlocal calls
            calls += 1
            if calls == 2:
                replace_file()
            original(run)

        monkeypatch.setattr(acq._Run, "conversion_check", conversion_check)
    else:
        original = acq.os.rename

        def rename(source, destination):
            original(source, destination)
            replace_file()

        monkeypatch.setattr(acq.os, "rename", rename)
    with pytest.raises(policy.PermissionDenied, match="grant file changed"):
        acquire(tmp_path, authority, grant_file=grant_file)
    assert replaced and grant_file.read_bytes() == grant_bytes
    monkeypatch.undo()
    assert acq.resolve_input(tmp_path, SPEC) == old


def test_selection_inspection_defers_reads_until_budget_admission(
    tmp_path, environment, source, monkeypatch
):
    acquire(tmp_path)
    original_open = acq.os.open
    original_io_open = io.open

    def no_body(path, *args, **kwargs):
        if "/raw/" in str(path):
            raise AssertionError("payload opened before budget admission")
        return original_open(path, *args, **kwargs)

    def no_buffered_body(path, *args, **kwargs):
        if "/raw/" in str(path):
            raise AssertionError("payload opened before budget admission")
        return original_io_open(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(acq.os, "open", no_body)
        patch.setattr(io, "open", no_buffered_body)
        selected = acq.inspect_selection(tmp_path, SPEC)
        assert acq.plan(tmp_path, (SPEC,))[0]["selected"]
    charged = []
    assert (
        acq.resolve_input(tmp_path, SPEC, selection=selected, consume=charged.append)[0]
        == selected.archive
    )
    assert sum(charged) == selected.archive_size + selected.sidecar_size
    charged.clear()
    assert (
        acq.resolve_validated(
            tmp_path, SPEC, selection=selected, consume=charged.append
        )[0]
        == selected.parquet
    )
    assert sum(charged) == selected.parquet_size + selected.metadata_size


@pytest.mark.parametrize("member", ["archive", "sidecar", "parquet", "metadata"])
def test_inspected_selection_rejects_identical_file_replacement(
    tmp_path, environment, source, member
):
    acquire(tmp_path)
    selected = acq.inspect_selection(tmp_path, SPEC)
    path = getattr(selected, member)
    replacement = tmp_path / "replacement"
    replacement.write_bytes(path.read_bytes())
    replacement.replace(path)
    resolver = (
        acq.resolve_input if member in {"archive", "sidecar"} else acq.resolve_validated
    )
    charged = []
    with pytest.raises(policy.PermissionDenied, match="identity changed"):
        resolver(tmp_path, SPEC, selection=selected, consume=charged.append)
