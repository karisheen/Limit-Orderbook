"""Authored packets exercise actual catalog/Parquet/adapters, not market evidence."""

from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
import json
import time

import pytest

from src.market_intelligence.catalog import Catalog
from src.market_intelligence.evidence import EvidenceError, encode_packet
from src.market_intelligence.observation_view import position_lanes
from src.market_intelligence.policy import PermissionDenied
from src.market_intelligence.position_view import (
    MAX_AGE_NS,
    _releasable_thresholds,
    project_positions,
)
from src.market_intelligence.view_model import ViewLimit, ViewRequest, lane, row
from src.market_intelligence.zones import PriceTimeGrid, ReportedPosition

T = 1_735_689_600_000_000_000
SECOND = 1_000_000_000
V = T + 60 * SECOND


class Check:
    def __call__(self):
        return None

    def remaining(self):
        return 10.0

    def cancelled(self):
        return False


def record(kind, key, payload, *, valid=T, known=None):
    return {
        "kind": kind,
        "key": key,
        "valid_ns": valid,
        "known_ns": time.time_ns() if known is None else known,
        "payload": payload,
    }


def accounts(*, at=V - SECOND):
    result = []
    for token, size, threshold in (
        ("protocol-a", "2", None),
        ("protocol-b", "-1", "110"),
    ):
        result.extend(
            [
                record(
                    "roster",
                    f"roster:{token}",
                    {"member_id": token, "dexes": [""], "public": True},
                ),
                record(
                    "membership",
                    f"membership:{token}",
                    {
                        "member_id": token,
                        "effective_from_ns": T,
                        "effective_to_ns": None,
                        "known_ns": T,
                        "revision": "v1",
                        "state": "active",
                        "reason": "controlled protocol",
                    },
                ),
                record(
                    "account",
                    f"account:{token}",
                    {
                        "member_id": token,
                        "dex": "",
                        "source_ns": at,
                        "sent_ns": at,
                        "received_ns": at,
                        "receipt_seq": 1,
                        "status": "ok",
                        "positions": [
                            {
                                "coin": "BTC",
                                "contract_id": "btc-perp",
                                "signed_size": size,
                                "base_unit": "BTC",
                                "liquidation_px": threshold,
                                "margin_mode": "isolated",
                            }
                        ],
                        "source": "controlled",
                        "payload_sha256": ("a" if token == "protocol-a" else "b") * 64,
                        "mode": "standard",
                        "revision_of": None,
                    },
                    valid=at,
                ),
            ]
        )
    result.append(
        record(
            "mark",
            "mark:btc",
            {
                "dex": "",
                "coin": "BTC",
                "contract_id": "btc-perp",
                "base_unit": "BTC",
                "quote_unit": "USDT",
                "price": "100",
                "source_ns": at,
                "received_ns": at,
                "source": "controlled",
                "version": "v1",
                "clock_domain": "venue",
            },
            valid=at,
        )
    )
    return result


def scenario(
    name="a", *, cutoff=V, collateral="10", mark="100", margin_mode="isolated"
):
    return record(
        "scenario",
        f"scenario:{name}:{cutoff}",
        {
            "scenario_id": name,
            "population": "controlled-linear",
            "instrument": {
                "venue": "binance",
                "symbol": "BTCUSDT",
                "base": "BTC",
                "quote": "USDT",
            },
            "input_vintage": "authored-v1",
            "cutoff_ns": cutoff,
            "known_ns": cutoff,
            "oi_base": "1",
            "lots": [
                {
                    "lot_id": f"private-lot-{side}",
                    "side": side,
                    "created_ns": T,
                    "size_base": "1",
                    "entry": "100",
                    "collateral_quote": collateral,
                    "closing_reserve_rate": "0",
                    "margin_mode": margin_mode,
                }
                for side in ("long", "short")
            ],
            "assumptions": ["Authored isolated collateral alternative"],
            "mark": None
            if mark is None
            else {
                "price": mark,
                "event_ns": cutoff,
                "known_ns": cutoff,
                "source": "controlled",
            },
            "schedule": {
                "version": "linear-v1",
                "known_ns": T,
                "valid_from_ns": T,
                "valid_until_ns": None,
                "tiers": [
                    {"lower": "0", "upper": None, "rate": "0.005", "deduction": "0"}
                ],
                "provenance": "authored-formula-case",
            },
            "grid": {
                "price_origin": "0",
                "price_width": "5",
                "price_count": 40,
                "time_origin_ns": T,
                "time_step_ns": SECOND,
            },
        },
        valid=cutoff,
    )


def forced(venue="binance", sequence=1):
    ms = (T + SECOND) // 1_000_000
    if venue == "binance":
        message = {
            "e": "forceOrder",
            "E": ms,
            "o": {
                "s": "BTCUSDT",
                "S": "SELL",
                "q": "10",
                "l": "1.25",
                "z": "3.75",
                "p": "100",
                "ap": "99.5",
                "T": ms,
                "X": "PARTIALLY_FILLED",
                "o": "LIMIT",
                "f": "IOC",
            },
        }
    else:
        item = {"T": ms, "s": "BTCUSDT", "S": "Buy", "v": "2", "p": "101"}
        message = {
            "topic": "allLiquidation.BTCUSDT",
            "ts": ms,
            "data": [item, dict(item)],
        }
    p = {
        "venue": venue,
        "symbol": "BTCUSDT",
        "base": "BTC",
        "quote": "USDT",
        "delivery": {
            "session": "private-session",
            "sequence": sequence,
            "received_ns": T + 2 * SECOND,
            "known_ns": T + 2 * SECOND,
            "schema_version": "v1",
            "provenance": "private-delivery-reference",
        },
        "message": message,
    }
    if venue == "binance":
        p["selector"] = {
            "documented": "largest",
            "document_version": "2026-04-14",
            "effective": "unknown",
            "effective_evidence": None,
        }
    return record("forced", f"forced:{venue}:{sequence}", p, valid=T + SECOND)


def publish(tmp_path, records):
    root = tmp_path / "catalog"
    root.mkdir(mode=0o700)
    catalog = Catalog(root)
    catalog.initialize()
    buffer, metadata = encode_packet(
        "projection-case",
        records,
        source="controlled",
        evidence_class="controlled",
        rights_reference="authored-controlled-fixture",
        expires_ns=2**63 - 1,
    )
    staged = tmp_path / "packet.parquet"
    staged.write_bytes(buffer.to_pybytes())
    with catalog.writer("controlled-test-publication") as writer:
        fact = writer.put(staged, metadata)
        bundle = writer.publish(
            {"evidence:projection-case": fact},
            {
                "test_only": True,
                "evidence_class": "controlled",
                "default_start_ns": T,
                "default_valid_ns": V,
            },
        )
    return catalog, bundle


def query(
    catalog, bundle, *, valid=V, start=T, resolution="minute", limit=240, offset=0
):
    request = ViewRequest(
        time.time_ns(), valid, start, "observed", resolution, offset, limit
    )
    with catalog.pin(bundle.id, known_ns=request.known_ns, verify_all=False) as pinned:
        lanes = position_lanes(catalog, pinned, request, Check())
    return {item["id"]: item for item in lanes}


def cells(lane):
    return [
        dict(zip(lane["columns"], item["values"], strict=True)) for item in lane["rows"]
    ]


def test_packet_cohort_null_threshold_and_exact_quote_bounds(tmp_path):
    catalog, bundle = publish(tmp_path, accounts())
    lanes = query(catalog, bundle)
    inventory = cells(lanes["cohort"])[0]
    assert (
        inventory["Quote"],
        inventory["Long"],
        inventory["Short"],
        inventory["Gross"],
        inventory["Net"],
    ) == ("USDT", "200", "100", "300", "100")
    assert Fraction(inventory["Bias"]) == Fraction(1, 3)
    assert Fraction(inventory["HHI"]) == Fraction(5, 9)
    reported = cells(lanes["thresholds"])
    assert any(
        r["State"] == "null_threshold" and r["Side"] == "long" and r["Base size"] == "2"
        for r in reported
    )
    assert any(
        r["Price low"] == "110" and r["Price high"] == "115" and r["Base size"] == "1"
        for r in reported
    )
    assert "USDT/BTC" in json.dumps(reported)
    assert "protocol-a" not in json.dumps(lanes)
    assert all(
        item["reason"]
        for lane in lanes.values()
        for item in lane["rows"]
        if None in item["values"]
    )


def test_native_multisource_roles_repeat_multiplicity_and_redaction(tmp_path):
    catalog, bundle = publish(tmp_path, [forced(), forced(sequence=2), forced("bybit")])
    output = query(catalog, bundle)["forced"]
    rows = cells(output)
    assert any(r["Role"] == "accumulated" and r["Value"] == "15/4" for r in rows)
    assert any(
        r["Role"] == "reported_accumulated" and r["Value"] == "2985/8" for r in rows
    )
    assert any(
        r["Role"] == "bankruptcy"
        and r["Side semantics"] == "position"
        and r["Side"] == "long"
        for r in rows
    )
    assert any(
        r["Kind"] == "report-count histogram"
        and r["Role"] == "order"
        and r["Value"] == "2"
        for r in rows
    )
    assert any("suspected transport repeat" in r["Uncertainty"] for r in rows)
    encoded = json.dumps(output)
    assert (
        "private-session" not in encoded and "private-delivery-reference" not in encoded
    )
    assert all(
        0 <= tile[k] <= 1000
        for tile in output["tiles"]
        for k in ("x", "y", "magnitude")
    )
    assert all(
        tile["value"]
        in next(r["values"] for r in output["rows"] if r["key"] == tile["key"])
        for tile in output["tiles"]
    )


def test_failed_attempt_and_expired_membership_never_resurrect(tmp_path):
    records = accounts(at=V - 3 * SECOND)
    failure = deepcopy(
        next(
            r
            for r in records
            if r["kind"] == "account" and r["payload"]["member_id"] == "protocol-b"
        )
    )
    failure["key"] = "account:failed"
    failure["valid_ns"] = V - SECOND
    failure["payload"].update(
        source_ns=None,
        sent_ns=V - SECOND,
        received_ns=V - SECOND,
        receipt_seq=2,
        status="failed",
        positions=[],
        payload_sha256="c" * 64,
    )
    records.append(failure)
    records.append(
        record(
            "membership",
            "membership:expired",
            {
                "member_id": "protocol-a",
                "effective_from_ns": T + SECOND,
                "effective_to_ns": V,
                "known_ns": T + SECOND,
                "revision": "v2",
                "state": "active",
                "reason": "bounded authorization",
            },
            valid=T + SECOND,
        )
    )
    catalog, bundle = publish(tmp_path, records)
    lanes = query(catalog, bundle)
    assert lanes["cohort"]["status"] == "unavailable"
    assert not lanes["thresholds"]["tiles"]
    assert "failed" in json.dumps(lanes["cohort"])
    assert '"exited": 1' in cells(lanes["cohort"])[0]["Coverage and attrition"]


def test_freshness_inclusive_boundary_then_stale(tmp_path):
    catalog, bundle = publish(tmp_path, accounts(at=V - MAX_AGE_NS))
    assert query(catalog, bundle)["cohort"]["status"] == "ready"
    later = query(catalog, bundle, valid=V + 1)
    assert later["cohort"]["status"] == "unavailable"
    assert not later["thresholds"]["tiles"]


def test_scenarios_time_alternatives_and_unsupported_partitions(tmp_path):
    records = [
        scenario("a", cutoff=V - SECOND),
        scenario("b", cutoff=V - SECOND, collateral="20"),
        scenario("a"),
        scenario("b", collateral="20"),
        scenario("cross", margin_mode="cross"),
        scenario("no-root", collateral="200"),
        scenario("missing-mark", mark=None),
    ]
    catalog, bundle = publish(tmp_path, records)
    output = query(catalog, bundle)["zones"]
    rows = cells(output)
    assert len({tile["x"] for tile in output["tiles"]}) == 2
    assert any(":a:" in tile["series"] for tile in output["tiles"])
    assert any(":b:" in tile["series"] for tile in output["tiles"])
    assert any(
        r["State"] == "unsupported_margin" and r["Base size"] == "1" for r in rows
    )
    assert any(
        r["State"] == "no_positive_root"
        and r["Side"] == "long"
        and r["Base size"] == "1"
        for r in rows
    )
    assert any(r["State"] == "missing_mark" and r["Base size"] == "1" for r in rows)
    assert any(r["Series"] == "Alternative range (not additive)" for r in rows)
    assert "private-lot" not in json.dumps(output)
    assert any(r["Price low"] == "90" and r["Price high"] == "95" for r in rows)


def test_pagination_reports_omissions_and_never_orphans_tiles(tmp_path):
    catalog, bundle = publish(tmp_path, [scenario(), scenario("b", collateral="20")])
    first = query(catalog, bundle, limit=1)["zones"]
    second = query(catalog, bundle, limit=1, offset=1)["zones"]
    assert first["total"] == second["total"]
    assert first["omitted"] == first["total"] - 1
    assert first["rows"][0]["key"] != second["rows"][0]["key"]
    for page in (first, second):
        assert all(t["key"] == page["rows"][0]["key"] for t in page["tiles"])


def test_later_receipt_restatement_does_not_rewrite_as_known_threshold(tmp_path):
    records = accounts(at=V - 3 * SECOND)
    revised = deepcopy(
        next(
            r
            for r in records
            if r["kind"] == "account" and r["payload"]["member_id"] == "protocol-b"
        )
    )
    revised["key"] = "account:revision"
    revised["valid_ns"] = V + SECOND
    revised["payload"].update(
        sent_ns=V + SECOND,
        received_ns=V + SECOND,
        receipt_seq=2,
        payload_sha256="d" * 64,
        revision_of="b" * 64,
    )
    revised["payload"]["positions"][0]["signed_size"] = "-4"
    revised["payload"]["positions"][0]["liquidation_px"] = "150"
    records.append(revised)
    enriched = [
        {
            **r,
            "known_ns": V + SECOND if r is revised else V,
            "source": "controlled",
            "evidence_class": "controlled",
        }
        for r in records
    ]
    request = ViewRequest(V + 2 * SECOND, V, T, "observed", "minute", limit=240)
    inventory, thresholds = project_positions(enriched, request, Check())
    assert cells(inventory)[0]["Short"] == "400"
    assert any(r["Price low"] == "110" for r in cells(thresholds))
    assert not any(r["Price low"] == "150" for r in cells(thresholds))
    earlier, _ = project_positions(enriched, replace(request, known_ns=V), Check())
    assert cells(earlier)[0]["Short"] == "100"
    catalog, bundle = publish(tmp_path, records)
    public = query(catalog, bundle)
    assert cells(public["cohort"])[0]["Short"] == "400"
    assert any(r["Price low"] == "110" for r in cells(public["thresholds"]))
    assert not any(r["Price low"] == "150" for r in cells(public["thresholds"]))


def test_personal_roster_cannot_enter_public_projection():
    values = accounts()
    values[0]["payload"]["public"] = False
    with pytest.raises(PermissionDenied):
        encode_packet(
            "personal-denied",
            values,
            source="controlled",
            evidence_class="controlled",
            rights_reference="authored-controlled-fixture",
            expires_ns=2**63 - 1,
        )


def test_missing_marks_never_become_zero_valued_inventory(tmp_path):
    catalog, bundle = publish(tmp_path, [r for r in accounts() if r["kind"] != "mark"])
    output = query(catalog, bundle)
    assert output["cohort"]["status"] == "unavailable"
    assert cells(output["cohort"])[0]["Gross"] is None
    assert "mark_or_units" in cells(output["cohort"])[0]["Coverage and attrition"]
    assert not output["thresholds"]["tiles"]


def test_expired_forced_packet_preserves_authorized_cohort(tmp_path):
    catalog, first = publish(tmp_path, accounts())
    old = forced()
    old["known_ns"] = time.time_ns() - 2 * SECOND
    buffer, metadata = encode_packet(
        "expired-forced",
        [old],
        source="controlled",
        evidence_class="controlled",
        rights_reference="authored-controlled-fixture",
        expires_ns=old["known_ns"] + SECOND,
    )
    staged = tmp_path / "expired.parquet"
    staged.write_bytes(buffer.to_pybytes())
    with catalog.writer("controlled-expiry-test") as writer:
        fact = writer.put(staged, metadata)
        bundle = writer.publish(
            {**first.facts, "evidence:expired-forced": fact}, first.context
        )
    output = query(catalog, bundle)
    assert output["cohort"]["status"] == "ready"
    assert cells(output["cohort"])[0]["Gross"] == "300"
    assert output["forced"]["status"] == "unavailable"
    assert "expired" in output["forced"]["note"].lower()
    assert not output["forced"]["rows"]


def test_zero_reported_threshold_remains_a_distinct_reservoir(tmp_path):
    records = accounts()
    next(r for r in records if r["kind"] == "account")["payload"]["positions"][0][
        "liquidation_px"
    ] = "0"
    catalog, bundle = publish(tmp_path, records)
    reported = cells(query(catalog, bundle)["thresholds"])
    assert any(
        r["State"] == "zero_threshold" and r["Base size"] == "2" for r in reported
    )
    assert not any(r["Price low"] == "0" for r in reported)


def test_forced_event_window_is_exactly_half_open(tmp_path):
    catalog, bundle = publish(tmp_path, [forced()])
    assert not query(catalog, bundle, valid=T + SECOND)["forced"]["rows"]
    admitted = query(catalog, bundle, valid=T + SECOND + 1)["forced"]
    assert admitted["rows"]
    assert all(
        item["status"] == "partial"
        for item in admitted["rows"]
        if "histogram" in item["key"]
    )


def test_forced_year_histogram_uses_calendar_leap_boundary(tmp_path):
    start = T - 366 * 86_400 * SECOND
    item = forced()
    item["valid_ns"] = start + SECOND
    item["payload"]["message"]["E"] = (start + SECOND) // 1_000_000
    item["payload"]["message"]["o"]["T"] = (start + SECOND) // 1_000_000
    catalog, bundle = publish(tmp_path, [item])
    output = query(catalog, bundle, start=start, valid=T, resolution="year")["forced"]
    histogram = [r for r in cells(output) if r["Kind"] == "report-count histogram"]
    assert histogram
    assert all(
        r["Time start ns"] == str(start) and r["Time end ns"] == str(T)
        for r in histogram
    )
    assert all(r["Time start UTC"].startswith("2024-01-01T00:00:00") for r in histogram)


def test_scoped_native_fill_attribution_and_identity_redaction(tmp_path):
    timestamp = (T + SECOND) // 1_000_000
    native = {
        "coin": "BTC",
        "time": timestamp,
        "tid": 987654321,
        "oid": 123456789,
        "side": "A",
        "sz": "2",
        "startPosition": "3",
        "px": "100",
        "liquidation": {
            "method": "market",
            "liquidatedUser": "protocol-a",
            "markPx": "101",
        },
    }
    ambiguous = deepcopy(native)
    ambiguous.update(tid=987654322, oid=123456788)
    ambiguous["liquidation"]["liquidatedUser"] = "protocol-b"
    payload = {
        "venue": "hyperliquid",
        "symbol": "BTC",
        "base": "BTC",
        "quote": "USDC",
        "delivery": {
            "session": "private-session",
            "sequence": 1,
            "received_ns": T + 2 * SECOND,
            "known_ns": T + 2 * SECOND,
            "schema_version": "v1",
            "provenance": "authored-native-fill",
        },
        "message": [
            ["protocol-a", native],
            ["protocol-a", deepcopy(native)],
            ["protocol-a", ambiguous],
        ],
        "scope": {
            "label": "controlled-protocol",
            "accounts": ["protocol-a"],
            "start_ns": T,
            "end_ns": V,
            "max_records": 3,
            "aggregate_by_time": False,
        },
    }
    catalog, bundle = publish(
        tmp_path, [record("forced", "forced:hl", payload, valid=T + SECOND)]
    )
    output = query(catalog, bundle)["forced"]
    values = [r for r in cells(output) if r["Kind"] == "quantity"]
    assert [(r["Side"], r["Value"]) for r in values] == [
        ("long", "2"),
        ("unknown", "2"),
    ]
    public = json.dumps(output)
    assert "protocol-a" not in public and "protocol-b" not in public
    assert "987654321" not in public and "123456789" not in public
    assert "liquidated_owner_not_established" in public


def native_vault_records():
    """Real native account schema; aliases and observations are wholly authored."""
    aliases = {
        "protocol-a": ("vault-alpha", "dex-one", "e" * 64),
        "protocol-b": ("vault-beta", "dex-two", "f" * 64),
    }
    records = accounts()
    mark = records.pop()
    for item in records:
        p = item["payload"]
        old_alias = p["member_id"]
        alias, dex, scope_hash = aliases[old_alias]
        p["member_id"] = alias
        item["key"] = item["key"].replace(old_alias, alias)
        if item["kind"] == "roster":
            p["dexes"] = [dex]
        elif item["kind"] == "account":
            p["dex"] = dex
            position = p["positions"][0]
            position["coin"] = f"{dex}:BTC"
            position["contract_id"] = f"{dex}-btc-perp"
            native = {
                "assetPositions": [
                    {
                        "position": {
                            "coin": position["coin"],
                            "szi": position["signed_size"],
                            "liquidationPx": position["liquidation_px"],
                            "leverage": {"type": "isolated"},
                        }
                    }
                ],
                "time": p["source_ns"] // 1_000_000,
                "marginSummary": {},
                "crossMarginSummary": {},
                "crossMaintenanceMarginUsed": "0",
                "withdrawable": "0",
            }
            body = json.dumps(native, indent=2) + "\n"
            p["native_body_utf8"] = body
            p["payload_sha256"] = sha256(body.encode("utf-8")).hexdigest()
            p["request_scope_sha256"] = scope_hash
            p["universe"] = {position["coin"]: [position["contract_id"], "BTC"]}
    for _, dex, _ in aliases.values():
        value = deepcopy(mark)
        value["key"] = f"mark:{dex}"
        value["payload"].update(
            dex=dex, coin=f"{dex}:BTC", contract_id=f"{dex}-btc-perp"
        )
        records.append(value)
    return records


def test_two_native_schema_vault_aliases_are_aggregated_not_disclosed(tmp_path):
    catalog, bundle = publish(tmp_path, native_vault_records())
    output = query(catalog, bundle)
    inventory = cells(output["cohort"])[0]
    assert (
        inventory["Long"],
        inventory["Short"],
        inventory["Gross"],
        inventory["Net"],
    ) == ("200", "100", "300", "100")
    assert "eligible_accounts=2" in inventory["Coverage and attrition"]
    assert Fraction(inventory["HHI"]) == Fraction(5, 9)
    public = json.dumps(output)
    assert "vault-alpha" not in public and "vault-beta" not in public
    assert "request_scope_sha256" not in public and "native_body_utf8" not in public
    assert all("controlled" in item["source"] for item in output["cohort"]["rows"])


def test_native_body_hash_is_exact_not_reserialized():
    records = native_vault_records()
    account = next(r for r in records if r["kind"] == "account")
    account["payload"]["native_body_utf8"] += "\n"
    with pytest.raises(EvidenceError):
        encode_packet(
            "raw-byte-mismatch",
            records,
            source="controlled",
            evidence_class="controlled",
            rights_reference="authored-controlled-fixture",
            expires_ns=2**63 - 1,
        )


def test_native_alias_late_admission_and_expiry_stay_distinct(tmp_path):
    records = native_vault_records()
    beta = next(
        r
        for r in records
        if r["kind"] == "membership" and r["payload"]["member_id"] == "vault-beta"
    )
    beta["payload"]["known_ns"] = V + SECOND
    records.append(
        record(
            "membership",
            "membership:alpha-expired",
            {
                "member_id": "vault-alpha",
                "effective_from_ns": T + SECOND,
                "effective_to_ns": V,
                "known_ns": T + SECOND,
                "revision": "v2",
                "state": "active",
                "reason": "authored scope expiry",
            },
            valid=T + SECOND,
        )
    )
    catalog, bundle = publish(tmp_path, records)
    output = query(catalog, bundle)
    inventory = cells(output["cohort"])[0]
    assert (inventory["Gross"], inventory["Net"]) == ("100", "-100")
    assert '"exited": 1' in inventory["Coverage and attrition"]
    assert not output["thresholds"]["tiles"]


@pytest.mark.parametrize("count,dexes", [(25, [""]), (3, ["one", "two", "three"])])
def test_published_roster_caps_apply_without_fixture_identity_rules(count, dexes):
    records = [
        record(
            "roster",
            f"roster:{index}",
            {
                "member_id": f"authored-vault-{index}",
                "dexes": [dexes[index % len(dexes)]],
                "public": True,
            },
        )
        for index in range(count)
    ]
    records = [
        {**r, "source": "controlled", "evidence_class": "controlled"} for r in records
    ]
    with pytest.raises(ValueError, match="roster exceeds"):
        project_positions(
            records, ViewRequest(time.time_ns(), V, T, "observed", "minute"), Check()
        )


def test_source_threshold_privacy_covers_bins_complements_and_exact_dominance():
    grid = PriceTimeGrid("0", "5", 40, V, SECOND)
    positions = [
        ReportedPosition(
            f"authored-vault-{index}", "long", V, V, "1", "110", "isolated"
        )
        for index in range(10)
    ]
    assert _releasable_thresholds(positions, grid)
    assert not _releasable_thresholds(positions[:-1], grid)
    # Ten total contributors do not authorize a singleton bin or null complement.
    assert not _releasable_thresholds(
        [replace(positions[0], liquidation_price=Fraction(120)), *positions[1:]], grid
    )
    assert not _releasable_thresholds(
        [replace(positions[0], liquidation_price=None), *positions[1:]], grid
    )
    exact_limit = [replace(positions[0], size=Fraction(9, 4)), *positions[1:]]
    assert _releasable_thresholds(exact_limit, grid)
    assert not _releasable_thresholds(
        [replace(positions[0], size=Fraction("2.2500001")), *positions[1:]], grid
    )


def test_histogram_declared_widths_gaps_and_alternative_mass(tmp_path):
    five = scenario("five", cutoff=T)
    five["payload"]["grid"]["time_step_ns"] = 300 * SECOND
    minute = scenario("minute", cutoff=T, collateral="20")
    minute["payload"]["grid"].update(time_step_ns=60 * SECOND, price_width="10")
    later = scenario("five", cutoff=T + 420 * SECOND)
    later["payload"]["grid"]["time_step_ns"] = 60 * SECOND
    catalog, bundle = publish(tmp_path, [five, minute, later])
    output = query(catalog, bundle, valid=T + 600 * SECOND)["zones"]
    exact = {r["key"]: r for r in cells_with_keys(output)}
    assert len(output["tiles"]) == 6
    for tile in output["tiles"]:
        value = exact[tile["key"]]
        assert value["Price unit"] == "USDT/BTC"
        assert tile["value"] == value["Base size"] == "1"
        assert tile["x0"] <= tile["x"] <= tile["x1"]
        assert tile["y0"] <= tile["y"] <= tile["y1"]
        if ":minute:" in tile["series"]:
            assert (tile["x0"], tile["x1"]) == (0, 100)
            assert tile["y1"] - tile["y0"] == 250
            assert Fraction(value["Price high"]) - Fraction(value["Price low"]) == 10
        elif value["Time start ns"] == str(T):
            assert (tile["x0"], tile["x1"]) == (0, 500)
            assert tile["y1"] - tile["y0"] == 125
            assert (
                int(value["Time end ns"]) - int(value["Time start ns"]) == 300 * SECOND
            )
        else:
            assert (tile["x0"], tile["x1"]) == (700, 800)
    # Every side/alternative/time has its own single mass; no summary is plotted.
    assert len({t["key"] for t in output["tiles"]}) == 6
    assert not any(t["x0"] < 700 and t["x1"] > 500 for t in output["tiles"])
    # Paging cannot renormalize either dimension or magnitude.
    for offset, item in enumerate(output["rows"][:6]):
        page = query(catalog, bundle, valid=T + 600 * SECOND, limit=1, offset=offset)[
            "zones"
        ]
        assert page["tiles"] == [t for t in output["tiles"] if t["key"] == item["key"]]


def cells_with_keys(output):
    return [
        {
            "key": item["key"],
            **dict(zip(output["columns"], item["values"], strict=True)),
        }
        for item in output["rows"]
    ]


def test_histogram_clips_overlapping_intervals_without_rewriting_exact_rows(tmp_path):
    item = scenario(cutoff=T)
    item["payload"]["grid"]["time_step_ns"] = 300 * SECOND
    catalog, bundle = publish(tmp_path, [item, forced()])
    zones = query(catalog, bundle, start=T + 30 * SECOND, valid=T + 270 * SECOND)[
        "zones"
    ]
    assert len(zones["tiles"]) == 2
    assert all((t["x0"], t["x1"]) == (0, 1000) for t in zones["tiles"])
    assert all(
        r["Time start ns"] == str(T) and r["Time end ns"] == str(T + 300 * SECOND)
        for r in cells(zones)
        if r["Price low"] is not None
    )
    forced_output = query(catalog, bundle, start=T + SECOND, valid=T + 31 * SECOND)[
        "forced"
    ]
    assert forced_output["tiles"]
    assert all((t["x0"], t["x1"]) == (0, 1000) for t in forced_output["tiles"])
    assert all(
        r["Time start ns"] == str(T) and r["Time end ns"] == str(V)
        for r in cells(forced_output)
        if r["Kind"] == "report-count histogram"
    )


def test_reported_thresholds_are_snapshot_pulses_not_five_minute_density(tmp_path):
    catalog, bundle = publish(tmp_path, accounts())
    output = query(catalog, bundle)["thresholds"]
    assert output["tiles"]
    assert "snapshot" in output["note"].lower()
    assert all(t["x0"] == t["x"] == t["x1"] == 1000 for t in output["tiles"])
    assert all(
        int(r["Time end ns"]) - int(r["Time start ns"]) == 1
        for r in cells(output)
        if r["Price low"] is not None
    )


def histogram_test_lane(tiles, *, offset=0):
    return lane(
        "zones",
        "Authored histogram",
        status="hypothetical",
        source="Controlled",
        unit="BTC",
        formula="Authored",
        coverage="Controlled only",
        note="Not market evidence",
        columns=["Base size"],
        rows=[
            row(str(i), [str(i + 1)], status="hypothetical", source="Controlled")
            for i in range(2)
        ],
        tiles=tiles,
        offset=offset,
        limit=1,
    )


@pytest.mark.parametrize(
    "change",
    [
        {"x0": None},
        {"x0": True},
        {"x0": -1},
        {"x1": 1001},
        {"y0": 1.5},
        {"y1": "1000"},
        {"x0": 501},
        {"x1": 499},
        {"y0": 501},
        {"y1": 499},
        {"x0": 1000, "x1": 0},
        {"value": "unrelated"},
    ],
)
def test_histogram_invalid_off_page_bounds_and_values_are_rejected(change):
    tile = dict(
        key="1",
        series="authored",
        x=500,
        y=500,
        x0=0,
        x1=1000,
        y0=0,
        y1=1000,
        magnitude=1000,
        value="2",
        state="hypothetical",
    )
    with pytest.raises(ViewLimit):
        histogram_test_lane([dict(tile, **change)])


def test_histogram_requires_all_bounds_and_preserves_point_or_subpixel_cells():
    point = dict(
        key="0",
        series="authored",
        x=500,
        y=500,
        magnitude=1000,
        value="1",
        state="hypothetical",
    )
    for field in ("x0", "x1", "y0", "y1"):
        with pytest.raises(ViewLimit):
            histogram_test_lane([dict(point, **{field: 500})])
    assert histogram_test_lane([point])["tiles"] == [point]
    pulse = dict(point, x0=500, x1=500, y0=500, y1=500)
    assert histogram_test_lane([pulse])["tiles"] == [pulse]


def test_histogram_unlike_price_units_keep_independent_domains(tmp_path):
    usdt = scenario("usdt", cutoff=T)
    usdc = scenario("usdc", cutoff=T, collateral="100", mark="1000")
    usdc["payload"]["instrument"]["quote"] = "USDC"
    usdc["payload"]["grid"]["price_width"] = "50"
    for lot in usdc["payload"]["lots"]:
        lot["entry"] = "1000"
    catalog, bundle = publish(tmp_path, [usdt, usdc])
    output = query(catalog, bundle)["zones"]
    exact = {r["key"]: r for r in cells_with_keys(output)}
    domains = {}
    for tile in output["tiles"]:
        value = exact[tile["key"]]
        domains.setdefault(value["Price unit"], {})[value["Side"]] = (
            tile["y0"],
            tile["y1"],
            value["Price low"],
            value["Price high"],
        )
    assert domains == {
        "USDT/BTC": {"long": (0, 250, "90", "95"), "short": (750, 1000, "105", "110")},
        "USDC/BTC": {
            "long": (0, 250, "900", "950"),
            "short": (750, 1000, "1050", "1100"),
        },
    }
