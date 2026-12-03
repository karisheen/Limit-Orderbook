"""Authored public-protocol fixtures with mocked HTTP; no source contacts or real grants."""

import asyncio
from contextlib import closing
from dataclasses import asdict
from datetime import date, timedelta
import hashlib
import json
import sqlite3
import time
from types import SimpleNamespace

import httpx
import pytest

from src.market_intelligence import evidence, hlp_capture, policy
from src.market_intelligence.catalog import Catalog
from src.market_intelligence.cohort_source import decode_scoped_clearinghouse


NOW = 1_764_547_200_000_000_000  # Authored 2025-12-01 UTC clock.


def dump(path, value):
    path.write_text(json.dumps(value))
    path.chmod(0o600)


def descriptor(member="hlp-parent"):
    return {
        "member_id": member,
        "dexes": [""],
        "role": "public_protocol_parent",
        "role_evidence_sha256": "a" * 64,
        "request_scope_sha256": hashlib.sha256(
            hlp_capture._json(hlp_capture._STATE).encode()
        ).hexdigest(),
        "mode": "standard",
        "universe": {"BTC": ["btc-contract-v1", "BTC", "USDC"]},
        "instrument_version": "authored-units-v1",
    }


def account_raw(*, empty=False):
    return json.dumps(
        {
            "assetPositions": []
            if empty
            else [
                {
                    "type": "oneWay",
                    "position": {
                        "coin": "BTC",
                        "szi": "-0.125",
                        "liquidationPx": "150.5",
                        "leverage": {"type": "cross", "value": 10},
                    },
                }
            ],
            "time": NOW // 1_000_000,
            "marginSummary": {},
            "crossMarginSummary": {},
            "crossMaintenanceMarginUsed": "0",
            "withdrawable": "1.00",
        },
        indent=1,
    ).encode()


def context_raw():
    return json.dumps(
        [{"universe": [{"name": "BTC", "szDecimals": 5}]}, [{"markPx": "100.25"}]]
    ).encode()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    clock = {"now": NOW}

    def now():
        value = clock["now"]
        clock["now"] += 1000
        return value

    monkeypatch.setattr(time, "time_ns", now)
    monkeypatch.setattr(
        policy.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(total=1 << 40, used=0, free=1 << 40),
    )
    catalog = Catalog(tmp_path)
    catalog.initialize()
    role = descriptor()
    role_document = {k: v for k, v in role.items() if k != "role_evidence_sha256"}
    role_path = tmp_path / "role.json"
    dump(role_path, role_document)
    role["role_evidence_sha256"] = hashlib.sha256(role_path.read_bytes()).hexdigest()
    dossier = tmp_path / "dossier.txt"
    dossier.write_bytes(
        b"Authored fixture approval only, not an external or real collection grant."
    )
    dossier.chmod(0o600)
    rights = {
        "id": "authored-hlp-rights",
        "source": "hyperliquid_hlp",
        "evidence_class": "market",
        "rights_reference": "authored-hlp-rights",
        "population": "public-protocol-cohort",
        "kinds": ["roster", "membership", "account", "mark"],
        "start_ns": NOW - 86400 * 10**9,
        "end_ns": NOW + 86400 * 10**9,
        "expires_ns": NOW + 3600 * 10**9,
        "review_expires_ns": NOW + 3600 * 10**9,
        "destination_root": str(tmp_path),
        "purpose": "private_public_protocol_cohort",
        "exposure": "private-aggregate-only",
        "status": "approved",
        "dossier_sha256": hashlib.sha256(dossier.read_bytes()).hexdigest(),
        "dossier": str(dossier),
        "max_rows": 100,
        "max_bytes": 1 << 20,
        "coverage_procedures": [],
        "protocol_roster": [{**role, "role_evidence": str(role_path)}],
    }
    rights_file = tmp_path / "rights.json"
    dump(rights_file, rights)
    evidence.authorize(catalog, rights_file)
    day = date(1970, 1, 1) + timedelta(days=NOW // 86_400_000_000_000)
    grant = policy.Grant(
        id="authored-capture",
        source=policy.HYPERLIQUID_HLP,
        operations=frozenset({"hlp_state", "hlp_context"}),
        population=policy.HLP_POPULATION,
        start_date=day,
        end_date=day + timedelta(days=1),
        destination_root=tmp_path,
        expires_at_ns=NOW + 3600 * 10**9,
        max_requests=2,
        max_bytes=1 << 20,
        max_request_bytes=1 << 20,
        max_seconds=60,
        max_partition_bytes=1 << 20,
        max_staging_bytes=2 << 20,
        rights_reference="authored-hlp-rights",
        status="granted",
    )
    values = asdict(grant)
    for name in ("start_date", "end_date", "destination_root"):
        values[name] = str(values[name])
    for name in ("operations", "archive_legs", "archive_products"):
        values[name] = sorted(values[name])
    grant_file = tmp_path / "capture-grant.json"
    dump(grant_file, values)
    return catalog, grant_file, values, role, clock


class Body(httpx.AsyncByteStream):
    def __init__(self, body, hook):
        self.body, self.hook = body, hook

    async def __aiter__(self):
        split = len(self.body) // 2
        yield self.body[:split]
        if self.hook:
            self.hook()
        yield self.body[split:]


@pytest.fixture
def source(monkeypatch):
    state = {
        "account": account_raw(),
        "context": context_raw(),
        "calls": [],
        "status": {},
        "hook": None,
    }
    original = httpx.AsyncClient

    def respond(request):
        body = json.loads(request.content)
        state["calls"].append(body)
        assert request.url == "https://api.hyperliquid.xyz/info"
        assert request.method == "POST"
        assert not any(
            k in request.headers
            for k in ("authorization", "proxy-authorization", "cookie")
        )
        assert body in (hlp_capture._STATE, hlp_capture._CONTEXT)
        kind = "account" if body["type"] == "clearinghouseState" else "context"
        return httpx.Response(
            state["status"].get(kind, 200), stream=Body(state[kind], state["hook"])
        )

    def client(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return original(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    return state


def records(catalog):
    with catalog.pin(verify_all=False) as bundle:
        result = []
        for key, fact in bundle.facts.items():
            if key.startswith("evidence:"):
                import pyarrow.parquet as pq

                for row in pq.read_table(catalog.path(fact)).to_pylist():
                    row["payload"] = json.loads(row["payload"])
                    result.append(row)
        return result, bundle.context


def run(setup, **kwargs):
    catalog, grant_file, *_ = setup
    return asyncio.run(hlp_capture.capture(catalog, grant_file, **kwargs))


def test_default_plan_has_no_network_or_files(tmp_path, source, capsys):
    hlp_capture.main([])
    result = json.loads(capsys.readouterr().out)
    assert result["network"] is False and result["status"] == "plan"
    assert source["calls"] == [] and list(tmp_path.iterdir()) == []


def test_fixed_capture_preserves_exact_source_and_separate_receipt_clock(setup, source):
    catalog, *_ = setup
    assert run(setup)["status"] == "captured"
    rows, context = records(catalog)
    account = next(row["payload"] for row in rows if row["kind"] == "account")
    mark = next(row["payload"] for row in rows if row["kind"] == "mark")
    assert source["calls"] == [hlp_capture._STATE, hlp_capture._CONTEXT]
    assert account["payload_sha256"] == hashlib.sha256(source["account"]).hexdigest()
    assert account["native_body_utf8"].encode() == source["account"]
    assert account["positions"][0]["signed_size"] == "-0.125"
    assert mark["clock_domain"] == "local_receipt"
    assert mark["source_ns"] == mark["received_ns"]
    assert mark["received_ns"] > account["received_ns"]
    assert (
        context["hlp_capture"]["clock_relationship"] == "separate non-atomic requests"
    )
    assert (
        context["hlp_capture"]["receipts"][1]["sha256"]
        == hashlib.sha256(source["context"]).hexdigest()
    )


def test_successful_empty_parent_is_only_its_scope_not_closure(setup, source):
    source["account"] = account_raw(empty=True)
    assert run(setup)["status"] == "captured"
    rows, _ = records(setup[0])
    account = next(row["payload"] for row in rows if row["kind"] == "account")
    membership = next(row["payload"] for row in rows if row["kind"] == "membership")
    assert account["status"] == "ok" and account["positions"] == []
    assert membership["state"] == "active" and membership["effective_to_ns"] is None


@pytest.mark.parametrize("status", [403, 429, 451, 302, 500])
def test_bad_status_aborts_without_retry_and_publishes_scoped_gap(
    setup, source, status
):
    source["status"]["account"] = status
    assert run(setup)["status"] == "gap"
    rows, _ = records(setup[0])
    account = next(row["payload"] for row in rows if row["kind"] == "account")
    assert account["status"] == "failed" and account["positions"] == []
    assert not any(row["kind"] == "mark" for row in rows)
    assert len(source["calls"]) == 1


def test_context_failure_never_claims_atomic_account_mark_panel(setup, source):
    source["status"]["context"] = 429
    assert run(setup)["status"] == "gap"
    rows, _ = records(setup[0])
    assert (
        next(row["payload"] for row in rows if row["kind"] == "account")["status"]
        == "failed"
    )
    assert not any(row["kind"] == "mark" for row in rows)
    assert len(source["calls"]) == 2


@pytest.mark.parametrize("status", [200, 403])
def test_restart_cannot_refill_success_or_failed_invocation(setup, source, status):
    source["status"]["account"] = status
    run(setup)
    source["status"].clear()
    with pytest.raises(policy.PermissionDenied, match="already consumed"):
        run(setup)
    assert len(source["calls"]) == (2 if status == 200 else 1)
    with closing(sqlite3.connect(setup[0].root / hlp_capture._LEDGER)) as db:
        expected = (2, 65536 + 256 * 1024, 22) if status == 200 else (1, 65536, 2)
        assert (
            db.execute(
                "SELECT requests,reserved_bytes,weight FROM invocations"
            ).fetchone()
            == expected
        )


@pytest.mark.parametrize("change", ["source", "wallet", "missing", "expired"])
def test_no_grant_scope_expansion_or_contact(setup, source, change):
    _, path, grant, _, clock = setup
    if change == "source":
        grant["source"] = "arbitrary-provider"
    elif change == "wallet":
        grant["population"] = "0x" + "1" * 40
    elif change == "missing":
        path.unlink()
    else:
        grant["expires_at_ns"] = clock["now"] - 1
    if change != "missing":
        dump(path, grant)
    with pytest.raises((ValueError, FileNotFoundError)):
        run(setup)
    assert source["calls"] == []


@pytest.mark.parametrize("change", ["withdrawn", "expired"])
def test_mid_response_withdrawal_prevents_publication(setup, source, change):
    catalog, path, grant, _, clock = setup
    with catalog.pin(verify_all=False) as old:
        original = old.id

    def withdraw():
        if change == "withdrawn":
            grant["status"] = "denied"
            dump(path, grant)
        else:
            clock["now"] += 3601 * 10**9

    source["hook"] = withdraw
    with pytest.raises((policy.PermissionDenied, policy.PermissionExpired)):
        run(setup)
    with catalog.pin(verify_all=False) as latest:
        assert latest.id == original
    assert len(source["calls"]) == 1


def test_tighter_weight_budget_is_durable_and_becomes_gap(setup, source):
    assert run(setup, max_weight=2)["status"] == "gap"
    assert len(source["calls"]) == 1
    with pytest.raises(policy.PermissionDenied, match="already consumed"):
        run(setup)


def test_offline_multi_protocol_decoder_uses_only_approved_role_units_and_raw_bytes():
    role = descriptor("protocol-vault-a")
    role["role"] = "public_protocol_vault"
    raw = account_raw()
    args = dict(
        member_id=role["member_id"],
        dex="",
        approved_scope=role,
        universe={"BTC": ["btc-contract-v1", "BTC"]},
        sent_ns=NOW,
        received_ns=NOW + 1,
        receipt_seq=7,
        mode="standard",
    )
    observation = decode_scoped_clearinghouse(raw, **args)
    assert observation.member_id == "protocol-vault-a"
    assert observation.payload_sha256 == hashlib.sha256(raw).hexdigest()
    assert (
        observation.payload_sha256
        != hashlib.sha256(hlp_capture._json(json.loads(raw)).encode()).hexdigest()
    )
    assert observation.positions[0].base_unit == "BTC"
    with pytest.raises(PermissionError):
        decode_scoped_clearinghouse(raw, **(args | {"mode": "portfolio"}))
    with pytest.raises(PermissionError):
        decode_scoped_clearinghouse(
            raw, **(args | {"universe": {"BTC": ["btc-contract-v1", "USD"]}})
        )
    with pytest.raises(PermissionError):
        decode_scoped_clearinghouse(raw, **(args | {"member_id": "0x" + "1" * 40}))
    with pytest.raises(PermissionError):
        decode_scoped_clearinghouse(raw, **(args | {"dex": "unapproved"}))


def test_offline_decoder_rejects_duplicate_native_fields_and_unknown_mode():
    role = descriptor()
    args = dict(
        member_id="hlp-parent",
        dex="",
        approved_scope=role,
        universe={"BTC": ["btc-contract-v1", "BTC"]},
        sent_ns=NOW,
        received_ns=NOW + 1,
        receipt_seq=1,
        mode="standard",
    )
    assert (
        decode_scoped_clearinghouse(b'{"time":1,"time":2}', **args).status
        == "malformed"
    )
    role.pop("mode")
    with pytest.raises(PermissionError):
        decode_scoped_clearinghouse(account_raw(empty=True), **args)


def test_missing_independent_rights_cannot_contact_source(setup, source, tmp_path):
    root = tmp_path / "without-rights"
    root.mkdir(mode=0o700)
    catalog = Catalog(root)
    catalog.initialize()
    grant = dict(setup[2], destination_root=str(root))
    path = root / "grant.json"
    dump(path, grant)
    with pytest.raises(ValueError):
        asyncio.run(hlp_capture.capture(catalog, path))
    assert source["calls"] == []


def test_tighter_body_cap_stops_before_second_request(setup, source):
    _, path, grant, *_ = setup
    grant["max_request_bytes"] = 128
    dump(path, grant)
    assert run(setup)["status"] == "gap"
    assert len(source["calls"]) == 1
    rows, _ = records(setup[0])
    assert (
        next(row["payload"] for row in rows if row["kind"] == "account")["positions"]
        == []
    )
    with closing(sqlite3.connect(setup[0].root / hlp_capture._LEDGER)) as db:
        assert db.execute("SELECT reserved_bytes FROM invocations").fetchone()[0] == 128


def test_malformed_source_is_not_empty_or_retried(setup, source):
    source["account"] = b'{"time":1,"assetPositions":[]}'
    assert run(setup)["status"] == "gap"
    rows, _ = records(setup[0])
    assert (
        next(row["payload"] for row in rows if row["kind"] == "account")["status"]
        == "malformed"
    )
    assert len(source["calls"]) == 1
