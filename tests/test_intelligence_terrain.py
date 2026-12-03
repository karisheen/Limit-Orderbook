"""Controlled cohort/market cells share the exact inventory eligibility walk."""

from dataclasses import asdict, replace
from fractions import Fraction
from hashlib import sha256
import json

import pytest

from src.market_intelligence import cohort
from src.market_intelligence.position_view import project_positions
from src.market_intelligence.view_model import ViewRequest

T = 20_000_000_000
AT = T - 100


def inventory():
    members = tuple(
        cohort.ProtocolMember(name, dexes, True)
        for name, dexes in (
            ("controlled-mixed", ("", "other")),
            ("controlled-long-a", ("",)),
            ("controlled-long-b", ("",)),
            ("controlled-short", ("",)),
        )
    )
    memberships = tuple(
        cohort.Membership(m.member_id, 0, None, 0, "v1", "active", "authored")
        for m in members
    )
    observations = tuple(
        cohort.Observation(
            name,
            dex,
            AT,
            AT - 10,
            AT + 10,
            1,
            "ok",
            (cohort.Position(coin, contract, size, coin),),
            "controlled-state",
            "a" * 64,
        )
        for name, dex, coin, contract, size in (
            ("controlled-mixed", "", "BTC", "btc-1", "2"),
            ("controlled-mixed", "other", "ETH", "eth-1", "-3"),
            ("controlled-long-a", "", "BTC", "btc-1", "1"),
            ("controlled-long-b", "", "BTC", "btc-1", "2"),
            ("controlled-short", "", "BTC", "btc-1", "-1"),
        )
    )
    marks = (
        cohort.Mark(
            "",
            "BTC",
            "btc-1",
            "BTC",
            "USDC",
            "100",
            AT,
            AT + 5,
            "controlled-mark",
            "v1",
        ),
        cohort.Mark(
            "other",
            "ETH",
            "eth-1",
            "ETH",
            "USDT",
            "10",
            AT,
            AT + 5,
            "controlled-mark",
            "v1",
        ),
    )
    return members, memberships, observations, marks


def report(inputs=None, **kwargs):
    return cohort.panel(
        *(inventory() if inputs is None else inputs),
        **{
            "valid_ns": T,
            "known_ns": T,
            "max_age_ns": 60_000_000_000,
            "max_skew_ns": 5_000_000_000,
            "controlled_market_cells": True,
            **kwargs,
        },
    )


def records(inputs=None, *, source="controlled-fixture", evidence_class="controlled"):
    members, memberships, observations, marks = (
        inventory() if inputs is None else inputs
    )
    result = []
    for kind, values in (
        ("roster", members),
        ("membership", memberships),
        ("account", observations),
        ("mark", marks),
    ):
        for index, value in enumerate(values):
            payload = asdict(value)
            if kind == "account":
                payload["positions"] = [
                    {**position, "margin_mode": "isolated"}
                    for position in payload["positions"]
                ]
            result.append(
                {
                    "kind": kind,
                    "key": f"{kind}:{index}",
                    "valid_ns": 0 if kind in ("roster", "membership") else AT,
                    "known_ns": 0 if kind in ("roster", "membership") else AT + 10,
                    "payload": payload,
                    "source": source,
                    "evidence_class": evidence_class,
                }
            )
    return result


def project(values=None, **kwargs):
    request = ViewRequest(T, T, 0, "observed", "minute", limit=240)
    return project_positions(
        records() if values is None else values,
        replace(request, **kwargs),
        lambda: None,
    )[0]


def cells(lane):
    return [
        dict(zip(lane["columns"], row["values"], strict=True)) for row in lane["rows"]
    ]


def test_mixed_class_spans_all_contracts_and_quotes_without_revaluing():
    result = report()
    legacy = report(controlled_market_cells=False)
    assert result["quotes"] == legacy["quotes"]
    assert result["quotes"]["USDC"]["gross"] == "600"
    assert result["quotes"]["USDT"]["gross"] == "30"
    by_cell = {(r["cohort"], r["market"]): r for r in result["market_cells"]}
    assert set(by_cell) == {
        ("Mixed", "BTC"),
        ("Mixed", "ETH"),
        ("Long-only", "BTC"),
        ("Short-only", "BTC"),
    }
    assert by_cell["Mixed", "BTC"]["net"] == "200"
    assert by_cell["Mixed", "ETH"]["net"] == "-30"
    long = by_cell["Long-only", "BTC"]
    assert long["concentration_eligible"] == 2
    assert long["long"] == long["gross"] == "300"
    assert Fraction(long["bias"]) == 1
    assert Fraction(long["concentration_hhi"]) == Fraction(5, 9)
    assert Fraction(long["largest_share"]) == Fraction(2, 3)
    assert long["long_short_ratio"] is None
    assert long["ratio_null_reason"] == "zero_short"


@pytest.mark.parametrize(
    "defect",
    ["missing_mark", "failed", "absent", "future", "stale", "late_mark", "empty"],
)
def test_incomplete_members_never_supply_partial_market_inventory(defect):
    members, memberships, observations, marks = inventory()
    if defect == "missing_mark":
        marks = marks[:1]
    elif defect == "late_mark":
        marks = (marks[0], replace(marks[1], received_ns=T + 1))
    elif defect == "absent":
        observations = tuple(o for o in observations if o.dex != "other")
    elif defect == "empty":
        observations = tuple(
            replace(o, positions=()) if o.member_id == "controlled-mixed" else o
            for o in observations
        )
    else:
        replacement = {
            "failed": {"status": "failed", "source_ns": None},
            "future": {"source_ns": T + 1},
            "stale": {"source_ns": 0},
        }[defect]
        observations = tuple(
            replace(o, **replacement) if o.dex == "other" else o for o in observations
        )
    result = report(
        (members, memberships, observations, marks), max_age_ns=10_000_000_000
    )
    assert result["quotes"]["USDC"]["gross"] == "400"
    assert "USDT" not in result["quotes"]
    assert {r["cohort"] for r in result["market_cells"]} == {"Long-only", "Short-only"}
    assert result["confirmed_empty_cells"] == (2 if defect == "empty" else 0)
    assert result["eligible_accounts"] == (4 if defect == "empty" else 3)


def test_empty_and_failed_inventory_are_unavailable_not_zero():
    members, memberships, observations, marks = inventory()
    for status in ("ok", "failed"):
        inputs = (
            members,
            memberships,
            tuple(replace(o, positions=(), status=status) for o in observations),
            marks,
        )
        result = report(inputs)
        assert result["quotes"] == {}
        assert result["market_cells"] == []
        assert result["confirmed_empty_cells"] == (5 if status == "ok" else 0)
        lane = project(records(inputs))
        assert lane["status"] == "unavailable"
        assert cells(lane)[0]["Gross"] is None
        assert "empty is distinct from missing" in lane["rows"][0]["reason"]
        assert lane["rows"][0]["values"][:11] == [None] * 11
        assert lane["rows"][0]["values"][12:] == ["coverage"] + [None] * 5
        assert lane["rows"][0]["reason"] == (
            "Coverage summary; quote, inventory metrics and market dimensions are not applicable; "
            "No eligible marked nonzero inventory; confirmed empty is distinct from missing"
        )


def test_whole_panel_suppression_and_partition_suppression_never_leak_cells():
    members, memberships, observations, marks = inventory()
    result = report(
        (
            tuple(replace(m, public=False) for m in members),
            memberships,
            observations,
            marks,
        )
    )
    assert result["suppressed"] == "small_cell"
    assert result["quotes"] == {} and result["market_cells"] == []
    assert result["eligible_accounts"] is None
    assert all(m.member_id not in json.dumps(result) for m in members)

    members = tuple(
        cohort.ProtocolMember(f"authored-{i}", public=False) for i in range(10)
    )
    memberships = tuple(
        replace(inventory()[1][0], member_id=m.member_id) for m in members
    )
    observations = tuple(
        replace(
            inventory()[2][0],
            member_id=m.member_id,
            positions=(
                cohort.Position(
                    "BTC", "other-contract" if i == 0 else "btc-1", "1", "BTC"
                ),
            ),
        )
        for i, m in enumerate(members)
    )
    marks = (marks[0], replace(marks[0], contract_id="other-contract"))
    result = report((members, memberships, observations, marks))
    assert result["suppressed"] is None
    assert result["quotes"]["USDC"]["gross"] == "1000"
    assert result["market_cells"] == []
    assert "small or dominant partition" in result["market_breakdown_reason"]


def test_excessive_skew_withholds_new_cells_but_preserves_legacy_inventory():
    members, memberships, observations, marks = inventory()
    observations = tuple(
        replace(o, source_ns=T - 6_000_000_000) if o.dex == "other" else o
        for o in observations
    )
    marks = (marks[0], replace(marks[1], source_ns=T - 6_000_000_000))
    result = report((members, memberships, observations, marks))
    assert result["quotes"]["USDT"]["gross"] == "30"
    assert result["quotes"]["USDC"]["gross"] == "600"
    assert result["scope"] == "observed_subset"
    assert result["market_cells"] == []
    assert "skew exceeds" in result["market_breakdown_reason"]
    lane = project(records((members, memberships, observations, marks)))
    assert all(r["Row kind"] == "quote summary" for r in cells(lane))
    assert "skew exceeds" in cells(lane)[0]["Coverage and attrition"]


def test_valid_and_knowledge_cuts_share_the_legacy_selected_correction():
    members, memberships, observations, marks = inventory()
    original = observations[2]
    corrected = replace(
        original,
        sent_ns=T + 1,
        received_ns=T + 2,
        receipt_seq=2,
        revision_of=original.payload_sha256,
        payload_sha256="b" * 64,
        positions=(replace(original.positions[0], signed_size="4"),),
    )
    inputs = members, memberships, (*observations, corrected), marks
    before = report(inputs)
    after = report(inputs, known_ns=T + 2)
    assert before["quotes"]["USDC"]["long"] == "500"
    assert after["quotes"]["USDC"]["long"] == "800"
    before_cell = next(r for r in before["market_cells"] if r["cohort"] == "Long-only")
    after_cell = next(r for r in after["market_cells"] if r["cohort"] == "Long-only")
    assert before_cell["long"] == "300" and after_cell["long"] == "600"
    assert before_cell["key"] == after_cell["key"]
    future_membership = replace(
        memberships[1],
        effective_from_ns=T + 1,
        known_ns=T + 1,
        state="exited",
        revision="v2",
    )
    assert (
        report(
            (members, (*memberships, future_membership), observations, marks),
            known_ns=T + 2,
        )["market_cells"]
        == before["market_cells"]
    )


def test_native_identity_and_source_partitions_never_merge_display_symbols():
    members, memberships, observations, marks = inventory()
    alt = replace(
        observations[3], positions=(cohort.Position("BTC", "btc-2", "2", "BTC"),)
    )
    observations = (*observations[:3], alt, observations[4])
    marks = (*marks, replace(marks[0], contract_id="btc-2", quote_unit="USD"))
    result = report((members, memberships, observations, marks))
    longs = [r for r in result["market_cells"] if r["cohort"] == "Long-only"]
    assert {(r["contract"], r["unit"], r["gross"]) for r in longs} == {
        ("btc-1", "USDC", "100"),
        ("btc-2", "USD", "200"),
    }
    assert len({r["key"] for r in longs}) == 2

    members, memberships, observations, marks = inventory()
    observations = tuple(
        replace(o, source="other-controlled-state")
        if o.member_id == "controlled-long-b"
        else o
        for o in observations
    )
    split = report((members, memberships, observations, marks))
    longs = [r for r in split["market_cells"] if r["cohort"] == "Long-only"]
    assert {r["gross"] for r in longs} == {"100", "200"}
    assert all(r["concentration_eligible"] == 1 for r in longs)
    assert len({r["key"] for r in longs}) == 2


def test_market_keys_do_not_depend_on_actor_identity_input_order_or_page():
    inputs = inventory()
    renamed = tuple(
        tuple(
            replace(value, member_id="renamed-" + value.member_id) for value in values
        )
        if index < 3
        else values
        for index, values in enumerate(inputs)
    )
    assert report(renamed)["market_cells"] == report()["market_cells"]
    assert (
        report(tuple(tuple(reversed(values)) for values in inputs))["market_cells"]
        == report()["market_cells"]
    )
    lane = project()
    assert lane["columns"][-6:] == [
        "Row kind",
        "Cohort",
        "Market",
        "Contract",
        "DEX",
        "Base",
    ]
    assert [r["Row kind"] for r in cells(lane)][:2] == [
        "quote summary",
        "quote summary",
    ]
    assert lane["rows"][0]["key"] == "cohort:0:USDC"
    assert lane["rows"][1]["key"] == "cohort:0:USDT"
    assert cells(lane)[0]["Gross"] == "600"
    assert cells(lane)[2]["Eligible accounts"] == "2"
    assert all(
        value is None or (isinstance(value, str) and value)
        for row in lane["rows"]
        for value in row["values"]
    )
    for summary in lane["rows"][:2]:
        assert summary["values"][13:] == [None] * 5
    assert lane["rows"][0]["reason"] == (
        "Quote summary; cohort, market, contract, DEX and base dimensions are not applicable"
    )
    assert lane["rows"][1]["reason"] == (
        "Quote summary; cohort, market, contract, DEX and base dimensions are not applicable"
    )
    for native, cell, row in zip(
        report()["market_cells"], cells(lane)[2:], lane["rows"][2:], strict=True
    ):
        assert native["dex"] == ("" if native["market"] == "BTC" else "other")
        assert cell["DEX"] == (
            '(default DEX: "")' if native["dex"] == "" else native["dex"]
        )
        assert (cell["Market"], cell["Contract"], cell["Base"], cell["Quote"]) == (
            native["market"],
            native["contract"],
            native["base"],
            native["unit"],
        )
        identity = tuple(
            native[field]
            for field in (
                "cohort",
                "market",
                "contract",
                "dex",
                "base",
                "unit",
                "source",
                "mark_source",
            )
        )
        assert (
            native["key"]
            == sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()
        )
        market_key = sha256(
            json.dumps(
                ["controlled-fixture", "controlled", native["key"]],
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        assert row["key"] == f"cohort:market:{market_key}"
    for offset in range(lane["total"]):
        page = project(offset=offset, limit=1)
        assert page["rows"] == lane["rows"][offset : offset + 1]
        assert page["total"] == lane["total"]
        assert page["omitted"] == lane["total"] - 1
    assert project(list(reversed(records())))["rows"] == lane["rows"]
    wire = json.dumps(lane)
    assert all(m.member_id not in wire for m in inputs[0])
    assert "member_id" not in wire and "payload_sha256" not in wire


def test_actual_source_grant_keeps_quotes_without_authorizing_new_partitions():
    controlled = project()
    actual = project(records(source="authorized-actual", evidence_class="market"))
    assert actual["total"] == 2
    assert all(r["Row kind"] == "quote summary" for r in cells(actual))
    assert [r["values"][:11] for r in actual["rows"]] == [
        r["values"][:11] for r in controlled["rows"][:2]
    ]
    assert all(
        "does not authorize subpartitions" in r["Coverage and attrition"]
        for r in cells(actual)
    )
    combined = project(records(source="second-controlled") + records())
    assert [r["Row kind"] for r in cells(combined)][:4] == ["quote summary"] * 4
    market = [
        (r, row)
        for r, row in zip(cells(combined), combined["rows"])
        if r["Row kind"] == "market cell"
    ]
    assert len(market) == 8
    assert len({row["key"] for _, row in market}) == 8
    assert all(r["Gross"] in {"300", "200", "100", "30"} for r, _ in market)


def test_cell_budget_withholds_entire_breakdown_without_changing_totals(monkeypatch):
    expected = report()["quotes"]
    monkeypatch.setattr(cohort, "MAX_MARKET_CELLS", 1)
    result = report()
    assert result["quotes"] == expected
    assert result["market_cells"] == []
    assert "budget exceeded" in result["market_breakdown_reason"]
    lane = project()
    assert lane["total"] == 2
    assert "budget exceeded" in cells(lane)[0]["Coverage and attrition"]


@pytest.mark.parametrize(
    "dimension",
    ["coin", "contract_id", "dex", "base_unit", "quote_unit", "source", "mark_source"],
)
def test_every_native_identity_dimension_changes_the_cell_key(dimension):
    members, memberships, observations, marks = inventory()
    member, membership, observation, mark = (
        members[1],
        memberships[1],
        observations[2],
        marks[0],
    )
    inputs = (member,), (membership,), (observation,), (mark,)
    original = report(inputs)["market_cells"][0]
    if dimension in ("coin", "contract_id", "base_unit"):
        observation = replace(
            observation,
            positions=(
                replace(
                    observation.positions[0], **{dimension: "alternate-native-value"}
                ),
            ),
        )
        mark = replace(mark, **{dimension: "alternate-native-value"})
    elif dimension == "dex":
        member = replace(member, dexes=("other",))
        observation = replace(observation, dex="other")
        mark = replace(mark, dex="other")
    elif dimension == "quote_unit":
        mark = replace(mark, quote_unit="USD")
    elif dimension == "source":
        observation = replace(observation, source="alternate-state")
    else:
        mark = replace(mark, source="alternate-mark")
    changed = report(((member,), (membership,), (observation,), (mark,)))[
        "market_cells"
    ][0]
    assert changed["key"] != original["key"]
    assert changed["gross"] == original["gross"] == "100"


def test_same_native_coin_opposing_contracts_remain_mixed_not_netted_or_reclassified():
    members, memberships, observations, marks = inventory()
    member, membership = members[1], memberships[1]
    observation = replace(
        observations[2],
        positions=(
            cohort.Position("BTC", "btc-1", "2", "BTC"),
            cohort.Position("BTC", "btc-2", "-1", "BTC"),
        ),
    )
    marks = (marks[0], replace(marks[0], contract_id="btc-2"))
    result = report(((member,), (membership,), (observation,), marks))
    assert result["quotes"]["USDC"]["long"] == "200"
    assert result["quotes"]["USDC"]["short"] == "100"
    assert {(r["cohort"], r["contract"], r["net"]) for r in result["market_cells"]} == {
        ("Mixed", "btc-1", "200"),
        ("Mixed", "btc-2", "-100"),
    }
    incomplete = report(((member,), (membership,), (observation,), marks[:1]))
    assert incomplete["quotes"] == {} and incomplete["market_cells"] == []
