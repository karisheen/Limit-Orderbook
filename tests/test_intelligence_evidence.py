"""Authored packet edge cases; no provider data, network or automatic rights."""

from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace
import time

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from src.market_intelligence import evidence
from src.market_intelligence.catalog import Catalog
from src.market_intelligence.policy import (
    PermissionDenied,
    PermissionExpired,
    ResourceLimit,
)


def record(kind, payload, *, valid=10, known=20, key="row-a"):
    return {
        "kind": kind,
        "valid_ns": valid,
        "known_ns": known,
        "key": key,
        "payload": payload,
    }


def roster(*, actor="protocol-a", valid=10, known=20, key="member-a"):
    return record(
        "roster",
        {"member_id": actor, "dexes": [""], "public": True},
        valid=valid,
        known=known,
        key=key,
    )


def membership(*, known=20, key="membership-a", state="active"):
    return record(
        "membership",
        {
            "member_id": "protocol-a",
            "effective_from_ns": 10,
            "effective_to_ns": None,
            "known_ns": known,
            "revision": "revision-" + str(known),
            "state": state,
            "reason": "authored protocol membership",
        },
        known=known,
        key=key,
    )


def sensor(*, identity=1, known=2_000_000):
    return record(
        "print",
        {
            "venue": "binance",
            "leg": "spot",
            "representation": "trades",
            "clock": "authored-receipt-clock",
            "received_ns": known,
            "evidence": "arrival_only",
            "message": {
                "e": "trade",
                "s": "BTCUSDT",
                "t": identity,
                "T": 1,
                "p": "100.0100",
                "q": "0.00000001",
                "m": False,
            },
        },
        valid=1_000_000,
        known=known,
        key="print-" + str(identity),
    )


def encode(
    rows,
    *,
    packet_id="packet-a",
    expires=None,
    source="controlled",
    reference="authored-controlled-fixture",
):
    return evidence.encode_packet(
        packet_id,
        rows,
        source=source,
        evidence_class="controlled" if source == "controlled" else "market",
        rights_reference=reference,
        expires_ns=expires or time.time_ns() + 10**12,
    )


@pytest.fixture
def catalog(tmp_path):
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    result = Catalog(root)
    result.initialize()
    return result


def publish_buffer(catalog, tmp_path, buffer, meta, *, context=None, extra=None):
    staged = tmp_path / "authored.parquet"
    staged.write_bytes(buffer)
    with catalog.writer("authored-test") as writer:
        facts = dict(extra or {})
        facts["evidence:" + meta["packet_id"]] = writer.put(staged, meta)
        return writer.publish(
            facts,
            context
            if context is not None
            else {"test_only": True, "evidence_class": "controlled"},
        )


def read(
    catalog,
    bundle,
    *,
    kinds=("roster",),
    known=None,
    valid=100,
    start=50,
    check=lambda: None,
):
    request = SimpleNamespace(
        known_ns=known or time.time_ns(), valid_ns=valid, start_ns=start
    )
    with catalog.pin(bundle.id, verify_all=False) as pinned:
        return list(evidence.read_records(catalog, pinned, request, check, kinds=kinds))


def private_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    path.chmod(0o600)
    return path


def install_grant(
    catalog,
    tmp_path,
    monkeypatch,
    *,
    source="binance_sensor",
    reference="review-a",
    protocol_roster=None,
):
    # Simulated capacity, not a production bypass: all production admission calls
    # still use the actual policy formula with this isolated filesystem fixture.
    monkeypatch.setattr(
        "src.market_intelligence.policy.shutil.disk_usage",
        lambda _: SimpleNamespace(total=10**12, free=9 * 10**11),
    )
    dossier = tmp_path / "rights.txt"
    dossier.write_bytes(b"Authored test rights decision; not provider authorization.")
    dossier.chmod(0o600)
    expires = time.time_ns() + 10**13
    scope = {
        "id": "grant-a",
        "source": source,
        "evidence_class": "market",
        "rights_reference": reference,
        "population": "hlp-parent" if source == "hyperliquid_hlp" else "BTCUSDT",
        "kinds": sorted(evidence.SOURCES[source]),
        "start_ns": 0,
        "end_ns": evidence.MAX_NS,
        "expires_ns": expires,
        "review_expires_ns": expires,
        "destination_root": str(catalog.root),
        "purpose": "private_local_research",
        "exposure": "private-aggregate-only",
        "status": "approved",
        "dossier": str(dossier),
        "dossier_sha256": hashlib.sha256(dossier.read_bytes()).hexdigest(),
        "max_rows": 100,
        "max_bytes": 1024 * 1024,
        "coverage_procedures": [],
    }
    if protocol_roster is not None:
        scope.update(
            purpose="private_public_protocol_cohort",
            population="public-protocol-cohort",
            protocol_roster=protocol_roster,
        )
    config = private_json(tmp_path / "authority.json", scope)
    evidence.authorize(catalog, config)
    return expires


def store(catalog, rows, *, expires, packet="packet-a", source="binance_sensor"):
    with catalog.writer("import-evidence") as writer:
        fact = evidence.store_packet(
            writer,
            packet,
            rows,
            source=source,
            evidence_class="market",
            rights_reference="review-a",
            expires_ns=expires,
        )
        current = writer.current
        return writer.publish(
            {**current.facts, "evidence:" + packet: fact}, current.context
        )


def test_typed_exact_parquet_roundtrip_and_private_source_only_metadata(
    catalog, tmp_path
):
    buffer, meta = encode([sensor()])
    physical = pq.ParquetFile(pa.BufferReader(buffer))
    assert physical.schema_arrow == evidence.ENVELOPE
    assert meta["source"] == "controlled"
    assert meta["start_ns"] == 1_000_000 and meta["end_ns"] == 1_000_001
    bundle = publish_buffer(catalog, tmp_path, buffer, meta)
    rows = read(catalog, bundle, kinds=("print",), valid=3_000_000)
    assert rows[0]["payload"]["message"]["p"] == "100.0100"
    assert rows[0]["payload"]["message"]["q"] == "0.00000001"
    assert rows[0]["source"] == "controlled"
    assert rows[0]["fact_sha256"] == bundle.facts["evidence:packet-a"].sha256
    assert "rights_reference" not in rows[0]


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r.update(kind="native_transaction"),
        lambda r: r.update(known_ns=True),
        lambda r: r.update(valid_ns=21),
        lambda r: r.update(extra="not an envelope field"),
        lambda r: r["payload"].update(wallet="0x" + "a" * 40),
        lambda r: r["payload"].update(member_id="0x" + "a" * 40),
        lambda r: r["payload"].update(public=False),
        lambda r: r["payload"].update(dexes=[0.1]),
    ],
)
def test_unknown_schema_clock_wallet_and_float_rejected(change):
    row = roster()
    change(row)
    with pytest.raises((ValueError, PermissionError)):
        encode([row])


@pytest.mark.parametrize("number", [float("nan"), float("inf"), 1.25])
def test_nested_native_floats_are_never_exact(number):
    row = sensor()
    row["payload"]["message"]["p"] = number
    with pytest.raises(evidence.EvidenceError):
        encode([row])


def test_duplicate_conflict_alias_and_monotonic_revision_fences():
    first = membership()
    for second in (deepcopy(first), membership(known=19), membership(key="alias")):
        with pytest.raises(evidence.EvidenceError):
            encode([first, second])
    alias = roster(actor="protocol-b")
    with pytest.raises(evidence.EvidenceError, match="aliases"):
        encode([roster(), alias])
    buffer, meta = encode([first, membership(known=21, state="tombstone")])
    assert meta["rows"] == 2
    assert pq.read_table(pa.BufferReader(buffer))["known_ns"].to_pylist() == [20, 21]


def test_source_receipt_cannot_be_rewritten_at_later_knowledge():
    first = sensor()
    second = deepcopy(first)
    second["known_ns"] += 1
    second["payload"]["message"]["q"] = "500"
    with pytest.raises(evidence.EvidenceError, match="receipt"):
        encode([first, second])


def test_state_prefix_and_both_cutoffs_are_preserved(catalog, tmp_path):
    current = membership()
    future = membership(known=40, state="tombstone")
    future_valid = roster(actor="protocol-b", valid=31, known=40, key="member-b")
    buffer, meta = encode([roster(), current, future, future_valid])
    bundle = publish_buffer(catalog, tmp_path, buffer, meta)
    rows = read(
        catalog, bundle, kinds=("roster", "membership"), known=30, valid=30, start=25
    )
    assert [(r["kind"], r["known_ns"]) for r in rows] == [
        ("roster", 20),
        ("membership", 20),
    ]
    corrected = read(
        catalog, bundle, kinds=("membership",), known=40, valid=30, start=25
    )
    assert corrected[-1]["payload"]["state"] == "tombstone"


def test_account_late_correction_survives_valid_filter_for_domain_predecessor_check(
    catalog, tmp_path
):
    def account(sent, received, sequence, digest, revision):
        return record(
            "account",
            {
                "member_id": "protocol-a",
                "dex": "",
                "source_ns": 8,
                "sent_ns": sent,
                "received_ns": received,
                "receipt_seq": sequence,
                "status": "ok",
                "positions": [],
                "source": "controlled",
                "payload_sha256": digest,
                "mode": "standard",
                "revision_of": revision,
            },
            valid=sent,
            known=received,
            key="account-" + str(sequence),
        )

    first = account(9, 10, 1, "a" * 64, None)
    correction = account(30, 31, 2, "b" * 64, "a" * 64)
    buffer, meta = encode([first, correction])
    bundle = publish_buffer(catalog, tmp_path, buffer, meta)
    rows = read(catalog, bundle, kinds=("account",), known=31, valid=20)
    assert [r["payload"]["receipt_seq"] for r in rows] == [1, 2]


def test_codec_bounds_rows_depth_and_payload(catalog, tmp_path, monkeypatch):
    monkeypatch.setattr(evidence, "MAX_ROWS", 1)
    with pytest.raises(ResourceLimit):
        encode([roster(), roster(actor="protocol-b", key="member-b")])
    monkeypatch.setattr(evidence, "MAX_ROWS", 10_000)
    row = sensor()
    row["payload"]["message"]["padding"] = "x" * 8193
    with pytest.raises(ResourceLimit):
        encode([row])
    buffer, meta = encode([roster()])
    bundle = publish_buffer(catalog, tmp_path, buffer, meta)
    monkeypatch.setattr(evidence, "MAX_COMPRESSED_BYTES", 1)
    with pytest.raises(ResourceLimit):
        read(catalog, bundle)


def test_untrusted_parquet_suffix_fails_before_first_record(catalog, tmp_path):
    buffer, meta = encode([roster(), roster(actor="protocol-b", key="member-b")])
    rows = pq.read_table(pa.BufferReader(buffer)).to_pylist()
    payload = json.loads(rows[1]["payload"])
    payload["public"] = False
    rows[1]["payload"] = json.dumps(payload)
    sink = pa.BufferOutputStream()
    pq.write_table(pa.Table.from_pylist(rows, schema=evidence.ENVELOPE), sink)
    corrupt = sink.getvalue()
    meta["parquet_sha256"] = hashlib.sha256(corrupt).hexdigest()
    bundle = publish_buffer(catalog, tmp_path, corrupt, meta)
    request = SimpleNamespace(known_ns=time.time_ns(), valid_ns=100, start_ns=0)
    with catalog.pin(bundle.id, verify_all=False) as pinned:
        stream = evidence.read_records(
            catalog, pinned, request, lambda: None, kinds=("roster",)
        )
        with pytest.raises(PermissionDenied):
            next(stream)


def test_controlled_evidence_cannot_enter_production_import(catalog):
    with catalog.writer("controlled-evidence") as writer:
        with pytest.raises(PermissionDenied, match="external importer"):
            evidence.store_packet(
                writer,
                "packet-a",
                [roster()],
                source="controlled",
                evidence_class="controlled",
                rights_reference="authored-controlled-fixture",
                expires_ns=time.time_ns() + 10**9,
            )


def test_self_attested_packet_and_context_are_not_authority(catalog):
    with catalog.writer("untrusted") as writer:
        writer.publish(
            {}, {"evidence_rights": {"status": "approved", "source": "binance_sensor"}}
        )
    with pytest.raises(PermissionDenied):
        store(catalog, [sensor()], expires=time.time_ns() + 10**9)


def test_source_grant_import_and_monotonic_append(catalog, tmp_path, monkeypatch):
    expires = install_grant(catalog, tmp_path, monkeypatch) - 1
    first = sensor()
    one = store(catalog, [first], expires=expires)
    two = store(catalog, [first, sensor(identity=2, known=3_000_000)], expires=expires)
    assert one.id != two.id
    assert len(read(catalog, two, kinds=("print",), valid=4_000_000)) == 2
    with pytest.raises(evidence.EvidenceError, match="prefix"):
        store(catalog, [sensor(identity=3)], expires=expires)
    with pytest.raises(evidence.EvidenceError):
        store(catalog, [first, sensor(identity=2, known=2_000_000)], expires=expires)
    with pytest.raises(evidence.EvidenceError):
        store(catalog, [first], expires=expires, packet="alias-packet")


def test_expiry_is_actual_read_time_not_request_time_and_cannot_revive(
    catalog, tmp_path, monkeypatch
):
    install_grant(catalog, tmp_path, monkeypatch)
    expires = time.time_ns() + 10**9
    bundle = store(catalog, [sensor()], expires=expires)
    monkeypatch.setattr(evidence.time, "time_ns", lambda: expires)
    with pytest.raises(PermissionExpired):
        read(catalog, bundle, kinds=("print",), known=bundle.known_ns, valid=3_000_000)
    with pytest.raises((PermissionDenied, PermissionExpired)):
        store(catalog, [sensor()], expires=expires + 1)


def test_expiry_crossing_during_yield_is_rechecked(catalog, tmp_path, monkeypatch):
    now = time.time_ns()
    buffer, meta = encode(
        [roster(), roster(actor="protocol-b", key="member-b")], expires=now + 10**9
    )
    bundle = publish_buffer(catalog, tmp_path, buffer, meta)
    request = SimpleNamespace(known_ns=time.time_ns(), valid_ns=100, start_ns=0)
    with catalog.pin(bundle.id, verify_all=False) as pinned:
        stream = evidence.read_records(
            catalog, pinned, request, lambda: None, kinds=("roster",)
        )
        assert next(stream)["key"] == "member-a"
        monkeypatch.setattr(evidence.time, "time_ns", lambda: meta["expires_ns"])
        with pytest.raises(PermissionExpired):
            next(stream)


def test_real_import_denied_by_actual_reserve_formula(catalog, tmp_path, monkeypatch):
    expires = install_grant(catalog, tmp_path, monkeypatch) - 1
    monkeypatch.setattr(
        "src.market_intelligence.policy.shutil.disk_usage",
        lambda _: SimpleNamespace(total=5 << 30, free=1 << 29),
    )
    with pytest.raises(ResourceLimit):
        store(catalog, [sensor()], expires=expires)
    with catalog.pin(verify_all=False) as bundle:
        assert "evidence:packet-a" not in bundle.facts


def test_wrong_source_coverage_claim_and_unreviewed_wallet_are_denied(
    catalog, tmp_path, monkeypatch
):
    expires = install_grant(catalog, tmp_path, monkeypatch) - 1
    with pytest.raises(PermissionDenied):
        store(catalog, [sensor()], expires=expires, source="bybit_sensor")
    coverage = record(
        "flow_coverage",
        {
            "venue": "binance",
            "leg": "spot",
            "start_ns": 1,
            "end_ns": 2,
            "status": "full",
            "procedure": "pasted-self-certification",
            "clock": "sensor",
            "basis": "event",
        },
        valid=1,
        known=3,
    )
    with pytest.raises(PermissionDenied):
        store(catalog, [coverage], expires=expires)


def test_missing_native_protocol_response_cannot_claim_normalized_state():
    row = record(
        "account",
        {
            "member_id": "hlp-parent",
            "dex": "",
            "source_ns": 1,
            "sent_ns": 10,
            "received_ns": 20,
            "receipt_seq": 1,
            "status": "ok",
            "positions": [],
            "source": "hyperliquid_hlp",
            "payload_sha256": "a" * 64,
            "mode": "standard",
            "revision_of": None,
        },
    )
    with pytest.raises(evidence.EvidenceError, match="native response"):
        encode([row], source="hyperliquid_hlp", reference="review-a")


def test_archive_only_catalog_does_not_require_private_evidence_root(catalog, tmp_path):
    staged = tmp_path / "archive-fixture"
    staged.write_bytes(b"authored archive marker")
    with catalog.writer("archive-only") as writer:
        fact = writer.put(
            staged, {"schema": "unrelated-archive", "source": "binance-vision"}
        )
        bundle = writer.publish({"archive:one": fact}, {})
    catalog.root.chmod(0o755)
    assert read(catalog, bundle) == []


def test_unrelated_expired_packet_does_not_hide_selected_lane(
    catalog, tmp_path, monkeypatch
):
    now = time.time_ns()
    print_buffer, print_meta = encode(
        [sensor()], packet_id="prints", expires=now + 10**9
    )
    first = publish_buffer(catalog, tmp_path, print_buffer, print_meta)
    roster_buffer, roster_meta = encode(
        [roster()], packet_id="members", expires=now + 10**12
    )
    bundle = publish_buffer(
        catalog, tmp_path, roster_buffer, roster_meta, extra=first.facts
    )
    monkeypatch.setattr(evidence.time, "time_ns", lambda: now + 2 * 10**9)
    assert len(read(catalog, bundle, kinds=("roster",))) == 1
    with pytest.raises(PermissionExpired):
        read(catalog, bundle, kinds=("print",), valid=3_000_000)


def test_controlled_without_test_boundary_and_mixed_catalog_are_denied(
    catalog, tmp_path
):
    buffer, meta = encode([roster()])
    bundle = publish_buffer(
        catalog, tmp_path, buffer, meta, context={"evidence_class": "controlled"}
    )
    with pytest.raises(PermissionDenied):
        read(catalog, bundle)
    staged = tmp_path / "market-marker"
    staged.write_bytes(b"authored not-market marker")
    with catalog.writer("mixed-test") as writer:
        fact = writer.put(staged, {"evidence_class": "market"})
        mixed = writer.publish(
            {**bundle.facts, "archive:one": fact},
            {"test_only": True, "evidence_class": "controlled"},
        )
    with pytest.raises(PermissionDenied):
        read(catalog, mixed)


def test_operator_config_is_separate_private_dossier_backed_and_immutable(
    catalog, tmp_path, monkeypatch
):
    install_grant(catalog, tmp_path, monkeypatch)
    with pytest.raises(PermissionDenied, match="immutable"):
        evidence.authorize(catalog, tmp_path / "authority.json")
    config = json.loads((tmp_path / "authority.json").read_text())
    config["id"] = "grant-b"
    config["dossier_sha256"] = "0" * 64
    private_json(tmp_path / "bad.json", config)
    with pytest.raises(PermissionDenied, match="dossier"):
        evidence.authorize(catalog, tmp_path / "bad.json")
    (tmp_path / "authority.json").chmod(0o644)
    with pytest.raises(PermissionDenied, match="private"):
        evidence.authorize(catalog, tmp_path / "authority.json")


def test_cancelled_reader_never_yields_a_partial_packet(catalog, tmp_path):
    buffer, meta = encode([roster()])
    bundle = publish_buffer(catalog, tmp_path, buffer, meta)

    def cancelled():
        raise TimeoutError("authored deadline")

    with pytest.raises(TimeoutError):
        read(catalog, bundle, check=cancelled)


@pytest.mark.parametrize(
    ("extra", "reason"),
    [
        ({"source": "controlled", "rights": "self-approved"}, "EvidenceError"),
        ({}, "PermissionDenied"),
    ],
)
def test_cli_rejects_packet_side_rights_and_never_echoes_private_paths(
    catalog, tmp_path, capsys, extra, reason
):
    path = private_json(
        tmp_path / "untrusted-wallet-secret.json",
        {
            "packet_id": "bad",
            "records": [],
            "expires_ns": time.time_ns(),
            **extra,
        },
    )
    assert (
        evidence.main(
            [
                "import",
                "--root",
                str(catalog.root),
                "--packet",
                str(path),
                "--grant",
                "missing",
            ]
        )
        == 2
    )
    output = capsys.readouterr().out
    assert "untrusted-wallet-secret" not in output and str(catalog.root) not in output
    assert json.loads(output)["status"] == "unavailable"
    assert json.loads(output)["reason"] == reason


def test_authored_native_validation_preserves_zero_and_rejects_tampering():
    native = {
        "time": 1,
        "marginSummary": {},
        "crossMarginSummary": {},
        "crossMaintenanceMarginUsed": "0",
        "withdrawable": "0",
        "assetPositions": [
            {
                "position": {
                    "coin": "BTC",
                    "szi": "2",
                    "liquidationPx": "0",
                    "leverage": {"type": "cross"},
                }
            }
        ],
    }
    native_body = json.dumps(native, indent=2) + "\n"
    native_hash = hashlib.sha256(native_body.encode()).hexdigest()
    account = record(
        "account",
        {
            "member_id": "vault-alpha",
            "dex": "",
            "source_ns": 1_000_000,
            "sent_ns": 1_000_001,
            "received_ns": 1_000_002,
            "receipt_seq": 1,
            "status": "ok",
            "positions": [
                {
                    "coin": "BTC",
                    "contract_id": "btc-perp-v1",
                    "signed_size": "2",
                    "base_unit": "BTC",
                    "liquidation_px": "0",
                    "margin_mode": "cross",
                }
            ],
            "source": "controlled",
            "payload_sha256": native_hash,
            "mode": "standard",
            "revision_of": None,
            "native_body_utf8": native_body,
            "request_scope_sha256": "a" * 64,
            "universe": {"BTC": ["btc-perp-v1", "BTC"]},
        },
        valid=1_000_001,
        known=1_000_002,
    )
    buffer, _ = encode([account])
    stored = json.loads(pq.read_table(pa.BufferReader(buffer))["payload"][0].as_py())
    assert stored["positions"][0]["liquidation_px"] == "0"
    account["payload"]["positions"][0]["signed_size"] = "3"
    with pytest.raises(evidence.EvidenceError, match="native source"):
        encode([account])


def test_missing_scenario_mark_is_explicit_not_fabricated(catalog, tmp_path):
    scenario = record(
        "scenario",
        {
            "scenario_id": "empty-inventory",
            "population": "authored-population",
            "instrument": {
                "venue": "binance",
                "symbol": "BTCUSDT",
                "base": "BTC",
                "quote": "USDT",
            },
            "input_vintage": "authored-v1",
            "cutoff_ns": 10,
            "known_ns": 20,
            "oi_base": "0",
            "lots": [],
            "assumptions": ["Explicitly assumed empty inventory"],
            "mark": None,
            "schedule": {
                "version": "authored-v1",
                "known_ns": 10,
                "valid_from_ns": 0,
                "valid_until_ns": None,
                "tiers": [
                    {"lower": "0", "upper": None, "rate": "0.005", "deduction": "0"}
                ],
                "provenance": "authored-schedule",
            },
            "grid": {
                "price_origin": "0",
                "price_width": "1",
                "price_count": 10,
                "time_origin_ns": 0,
                "time_step_ns": 10,
            },
        },
    )
    buffer, meta = encode([scenario])
    bundle = publish_buffer(catalog, tmp_path, buffer, meta)
    rows = read(catalog, bundle, kinds=("scenario",))
    assert rows[0]["payload"]["mark"] is None


def test_roster_cardinality_is_bounded_across_rows():
    rows = [
        roster(actor="protocol-" + chr(97 + i), key="member-" + str(i))
        for i in range(25)
    ]
    with pytest.raises(ResourceLimit, match="population"):
        encode(rows)


def reviewed_protocols(tmp_path):
    descriptors = []
    for actor, dex in (("vault-alpha", ""), ("vault-beta", "builder")):
        role = {
            "member_id": actor,
            "dexes": [dex],
            "role": "public_protocol_vault",
            "request_scope_sha256": hashlib.sha256(
                (actor + ":" + dex).encode()
            ).hexdigest(),
            "mode": "standard",
            "universe": {"BTC": ["btc-perp-v1", "BTC", "USDC"]},
            "instrument_version": "reviewed-v1",
        }
        path = private_json(tmp_path / (actor + ".json"), role)
        descriptors.append(
            {
                **role,
                "role_evidence": str(path),
                "role_evidence_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
    return descriptors


def native_account(descriptor):
    body = (
        json.dumps(
            {
                "time": 1,
                "marginSummary": {},
                "crossMarginSummary": {},
                "crossMaintenanceMarginUsed": "0",
                "withdrawable": "0",
                "assetPositions": [
                    {
                        "position": {
                            "coin": "BTC",
                            "szi": "2",
                            "liquidationPx": "50",
                            "leverage": {"type": "cross"},
                        }
                    }
                ],
            },
            indent=2,
        )
        + "\n"
    )
    return record(
        "account",
        {
            "member_id": descriptor["member_id"],
            "dex": descriptor["dexes"][0],
            "source_ns": 1_000_000,
            "sent_ns": 1_000_001,
            "received_ns": 1_000_002,
            "receipt_seq": 1,
            "status": "ok",
            "positions": [
                {
                    "coin": "BTC",
                    "contract_id": "btc-perp-v1",
                    "signed_size": "2",
                    "base_unit": "BTC",
                    "liquidation_px": "50",
                    "margin_mode": "cross",
                }
            ],
            "source": "hyperliquid_hlp",
            "payload_sha256": hashlib.sha256(body.encode()).hexdigest(),
            "mode": "standard",
            "revision_of": None,
            "native_body_utf8": body,
            "request_scope_sha256": descriptor["request_scope_sha256"],
            "universe": {"BTC": ["btc-perp-v1", "BTC"]},
        },
        valid=1_000_001,
        known=1_000_002,
        key=descriptor["member_id"] + "-receipt",
    )


def test_two_independently_reviewed_aliases_and_dexes_import_exact_native_bytes(
    catalog, tmp_path, monkeypatch
):
    descriptors = reviewed_protocols(tmp_path)
    expires = (
        install_grant(
            catalog,
            tmp_path,
            monkeypatch,
            source="hyperliquid_hlp",
            protocol_roster=descriptors,
        )
        - 1
    )
    rows = [native_account(item) for item in descriptors]
    bundle = store(catalog, rows, expires=expires, source="hyperliquid_hlp")
    actual = read(catalog, bundle, kinds=("account",), valid=2_000_000)
    assert {(r["payload"]["member_id"], r["payload"]["dex"]) for r in actual} == {
        ("vault-alpha", ""),
        ("vault-beta", "builder"),
    }
    for original, stored in zip(rows, actual, strict=True):
        assert (
            stored["payload"]["payload_sha256"]
            == hashlib.sha256(
                original["payload"]["native_body_utf8"].encode()
            ).hexdigest()
        )
    wrong = deepcopy(rows[0])
    wrong["payload"]["payload_sha256"] = hashlib.sha256(
        json.dumps(
            json.loads(wrong["payload"]["native_body_utf8"]),
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    with pytest.raises(evidence.EvidenceError, match="byte hash"):
        store(
            catalog,
            [wrong],
            expires=expires,
            source="hyperliquid_hlp",
            packet="wrong-canonical-hash",
        )


@pytest.mark.parametrize("actor", ["vault-gamma", "personal-wallet", "0x" + "a" * 40])
def test_packet_public_true_never_approves_third_personal_or_address(
    catalog, tmp_path, monkeypatch, actor
):
    descriptors = reviewed_protocols(tmp_path)
    expires = (
        install_grant(
            catalog,
            tmp_path,
            monkeypatch,
            source="hyperliquid_hlp",
            protocol_roster=descriptors,
        )
        - 1
    )
    with pytest.raises((PermissionDenied, evidence.EvidenceError)):
        store(catalog, [roster(actor=actor)], expires=expires, source="hyperliquid_hlp")


def test_read_rechecks_independent_alias_scope_even_for_manually_staged_packet(
    catalog, tmp_path, monkeypatch
):
    descriptors = reviewed_protocols(tmp_path)
    expires = (
        install_grant(
            catalog,
            tmp_path,
            monkeypatch,
            source="hyperliquid_hlp",
            protocol_roster=descriptors,
        )
        - 1
    )
    buffer, meta = encode(
        [roster(actor="unapproved-vault")],
        source="hyperliquid_hlp",
        reference="review-a",
        expires=expires,
    )
    with catalog.pin(verify_all=False) as authority:
        rights = authority.facts["evidence-rights:grant-a"]
        meta.update(rights_key="evidence-rights:grant-a", rights_sha256=rights.sha256)
        prior = dict(authority.facts)
    bundle = publish_buffer(catalog, tmp_path, buffer, meta, context={}, extra=prior)
    with pytest.raises(PermissionDenied, match="alias"):
        read(catalog, bundle)


@pytest.mark.parametrize("role", ["personal_account", "unknown", "unclear"])
def test_non_protocol_role_is_denied_even_with_matching_dossier(
    catalog, tmp_path, monkeypatch, role
):
    descriptors = reviewed_protocols(tmp_path)
    descriptors[0]["role"] = role
    document = {
        k: v
        for k, v in descriptors[0].items()
        if k not in ("role_evidence", "role_evidence_sha256")
    }
    path = private_json(tmp_path / "vault-alpha.json", document)
    descriptors[0]["role_evidence_sha256"] = hashlib.sha256(
        path.read_bytes()
    ).hexdigest()
    with pytest.raises(PermissionDenied, match="role"):
        install_grant(
            catalog,
            tmp_path,
            monkeypatch,
            source="hyperliquid_hlp",
            protocol_roster=descriptors,
        )


def test_reviewed_modes_and_native_quote_units_cannot_be_invented_by_packet(
    catalog, tmp_path, monkeypatch
):
    descriptors = reviewed_protocols(tmp_path)
    expires = (
        install_grant(
            catalog,
            tmp_path,
            monkeypatch,
            source="hyperliquid_hlp",
            protocol_roster=descriptors,
        )
        - 1
    )
    account = native_account(descriptors[0])
    account["payload"]["mode"] = "portfolio"
    with pytest.raises(PermissionDenied, match="mode"):
        store(catalog, [account], expires=expires, source="hyperliquid_hlp")
    account = native_account(descriptors[0])
    account["payload"]["universe"]["BTC"][1] = "ETH"
    with pytest.raises(PermissionDenied, match="units"):
        store(catalog, [account], expires=expires, source="hyperliquid_hlp")
    mark = record(
        "mark",
        {
            "dex": "",
            "coin": "BTC",
            "contract_id": "btc-perp-v1",
            "base_unit": "BTC",
            "quote_unit": "USDT",
            "price": "100",
            "source_ns": 10,
            "received_ns": 20,
            "source": "hyperliquid_hlp",
            "version": "reviewed-v1",
            "clock_domain": "venue",
        },
    )
    with pytest.raises(PermissionDenied, match="units/version"):
        store(catalog, [mark], expires=expires, source="hyperliquid_hlp")


def test_role_dossier_fields_must_match_reviewed_configuration(
    catalog, tmp_path, monkeypatch
):
    descriptors = reviewed_protocols(tmp_path)
    descriptors[0]["universe"]["BTC"][2] = "USDT"
    with pytest.raises(PermissionDenied, match="dossier"):
        install_grant(
            catalog,
            tmp_path,
            monkeypatch,
            source="hyperliquid_hlp",
            protocol_roster=descriptors,
        )


def test_protocol_alias_and_total_dex_bounds_are_independently_enforced(
    catalog, tmp_path, monkeypatch
):
    descriptors = reviewed_protocols(tmp_path)
    descriptors[1]["request_scope_sha256"] = descriptors[0]["request_scope_sha256"]
    document = {
        k: v
        for k, v in descriptors[1].items()
        if k not in ("role_evidence", "role_evidence_sha256")
    }
    path = private_json(tmp_path / "vault-beta.json", document)
    descriptors[1]["role_evidence_sha256"] = hashlib.sha256(
        path.read_bytes()
    ).hexdigest()
    with pytest.raises(PermissionDenied, match="duplicate"):
        install_grant(
            catalog,
            tmp_path,
            monkeypatch,
            source="hyperliquid_hlp",
            protocol_roster=descriptors,
        )


def test_cohort_dex_limit_is_total_not_per_actor(catalog, tmp_path, monkeypatch):
    descriptors = reviewed_protocols(tmp_path)
    descriptors[0]["dexes"] = ["", "third-dex"]
    document = {
        k: v
        for k, v in descriptors[0].items()
        if k not in ("role_evidence", "role_evidence_sha256")
    }
    path = private_json(tmp_path / "vault-alpha.json", document)
    descriptors[0]["role_evidence_sha256"] = hashlib.sha256(
        path.read_bytes()
    ).hexdigest()
    with pytest.raises(PermissionDenied, match="total DEX"):
        install_grant(
            catalog,
            tmp_path,
            monkeypatch,
            source="hyperliquid_hlp",
            protocol_roster=descriptors,
        )


def test_real_packet_cannot_claim_future_availability(catalog, tmp_path, monkeypatch):
    expires = install_grant(catalog, tmp_path, monkeypatch) - 1
    future = sensor(known=time.time_ns() + 10**9)
    with pytest.raises(evidence.EvidenceError, match="future availability"):
        store(catalog, [future], expires=expires)


def test_reviewed_scope_does_not_authorize_normalized_state_that_differs_from_raw(
    catalog, tmp_path, monkeypatch
):
    descriptors = reviewed_protocols(tmp_path)
    expires = (
        install_grant(
            catalog,
            tmp_path,
            monkeypatch,
            source="hyperliquid_hlp",
            protocol_roster=descriptors,
        )
        - 1
    )
    row = native_account(descriptors[0])
    row["payload"]["positions"][0]["signed_size"] = "9999"
    with pytest.raises(evidence.EvidenceError, match="native source"):
        store(catalog, [row], expires=expires, source="hyperliquid_hlp")
