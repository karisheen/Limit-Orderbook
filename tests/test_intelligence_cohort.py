"""Protocol inventory arithmetic with synthetic accounts; no provider traffic."""

import json
from dataclasses import replace
from decimal import Inexact, ROUND_DOWN, ROUND_UP, localcontext
from fractions import Fraction

import pytest

from src.market_intelligence.cohort import (
    HLP_PARENT,
    Mark,
    Membership,
    Observation,
    Position,
    ProtocolMember,
    panel,
)
from src.market_intelligence.cohort_source import (
    CaptureAuthorization,
    CaptureBudget,
    account_received,
    context_received,
    import_asset_context,
    import_clearinghouse,
    plan_context_request,
    plan_request,
)

T = 10_000_000_000
AGE = 1_000_000_000


def state(positions=()):
    return {
        "time": (T - 100) // 1_000_000,
        "assetPositions": list(positions),
        "marginSummary": {},
        "crossMarginSummary": {},
        "crossMaintenanceMarginUsed": "0",
        "withdrawable": "0",
    }


def member(name="synthetic:one", dexes=("",), public=True):
    return ProtocolMember(name, dexes, public)


def admission(
    name="synthetic:one",
    *,
    effective=0,
    known=0,
    state="active",
    revision="1",
    end=None,
):
    return Membership(
        name, effective, end, known, revision, state, "reviewed protocol scope"
    )


def observation(
    name="synthetic:one",
    *,
    dex="",
    size="1",
    coin="BTC",
    source=T - 100,
    sent=T - 200,
    received=T - 50,
    seq=1,
    status="ok",
    empty=False,
):
    positions = (
        () if empty else (Position(coin, "btc-perp-epoch-1", size, "BTC", None),)
    )
    return Observation(
        name,
        dex,
        source,
        sent,
        received,
        seq,
        status,
        positions,
        "hyperliquid:info:clearinghouseState",
        "a" * 64,
    )


def mark(coin="BTC", price="100", *, dex="", source=T - 100, received=T - 50):
    return Mark(
        dex,
        coin,
        "btc-perp-epoch-1",
        coin,
        "USDC",
        price,
        source,
        received,
        "hyperliquid:info:metaAndAssetCtxs",
        "v1",
    )


def result(
    members, memberships, observations=(), marks=(), *, valid=T, known=T, **kwargs
):
    return panel(
        tuple(members),
        tuple(memberships),
        tuple(observations),
        tuple(marks),
        valid_ns=valid,
        known_ns=known,
        max_age_ns=AGE,
        max_skew_ns=500,
        **kwargs,
    )


def test_late_admission_interval_revision_exit_and_tombstone():
    m = member()
    history = (
        admission(effective=T - 1000, known=T + 100),
        admission(effective=T - 1000, known=T + 300, state="inactive", revision="2"),
        admission(effective=T + 500, known=T + 500, state="active", revision="3"),
        admission(effective=T + 900, known=T + 900, state="exited", revision="4"),
        admission(effective=T + 1200, known=T + 1200, state="tombstone", revision="5"),
    )
    assert result((m,), history, valid=T, known=T)["expected_cells"] == 0
    assert result((m,), history, valid=T, known=T + 100)["expected_cells"] == 1
    inactive = result((m,), history, valid=T, known=T + 300)
    assert inactive["attrition"]["inactive"] == 1
    assert inactive["expected_cells"] == 0
    assert result((m,), history, valid=T + 600, known=T + 600)["expected_cells"] == 1
    assert (
        result((m,), history, valid=T + 1000, known=T + 1000)["attrition"]["exited"]
        == 1
    )
    assert (
        result((m,), history, valid=T + 1300, known=T + 1300)["attrition"]["tombstone"]
        == 1
    )
    ended = admission(effective=T - 10, known=0, end=T)
    assert result((m,), (ended,), valid=T - 1)["expected_cells"] == 1
    assert result((m,), (ended,), valid=T)["expected_cells"] == 0


def test_same_source_time_correction_old_snapshot_and_failure_supersession():
    m = member()
    initial = observation(size="1", received=T - 80, seq=1)
    corrected = observation(size="-2", received=T - 40, seq=2)
    older_late = observation(size="8", source=T - 300, received=T - 20, seq=3)
    history = (initial, corrected, older_late)
    before = result(
        (m,), (admission(),), history, (mark(received=T - 90),), known=T - 70
    )
    assert before["quotes"]["USDC"]["net"] == "100"
    after = result((m,), (admission(),), history, (mark(),))
    assert after["quotes"]["USDC"]["net"] == "-200"
    failure = observation(status="failed", source=None, sent=T - 30, received=T - 10)
    failed = result((m,), (admission(),), (*history, failure), (mark(),))
    assert failed["excluded_cells"] == {"failed": 1}
    assert failed["fresh_cells"] == 0
    recovered = observation(size="3", source=T - 5, sent=T - 8, received=T - 2)
    recovery = result(
        (m,), (admission(),), (*history, failure, recovered), (mark(source=T - 5),)
    )
    assert recovery["quotes"]["USDC"]["gross"] == "300"


def test_absent_stale_future_skew_and_failed_are_not_confirmed_empty():
    members = tuple(member(f"synthetic:{n}") for n in range(5))
    memberships = tuple(admission(m.member_id) for m in members)
    observations = (
        observation(members[0].member_id, empty=True),
        observation(members[1].member_id, source=T - AGE - 1, empty=True),
        observation(members[2].member_id, source=T + 1, empty=True),
        observation(members[3].member_id, status="failed", source=None),
    )
    p = result(members, memberships, observations)
    assert p["expected_cells"] == 5
    assert p["fresh_cells"] == p["confirmed_empty_cells"] == 1
    assert p["excluded_cells"] == {"stale": 1, "future": 1, "failed": 1, "absent": 1}
    assert p["inventory_classes"]["flat"] == 1
    assert not p["coherent"]
    skew = result(
        members[:2],
        memberships[:2],
        (
            observation(members[0].member_id, empty=True),
            observation(members[1].member_id, source=T - 900, empty=True),
        ),
    )
    assert skew["source_skew_ns"] == "800"
    assert skew["excluded_cells"] == {"skew": 1}
    assert not skew["coherent"]


def test_mixed_inventory_exact_ratios_zero_denominators_and_quote_isolation():
    members = (member("synthetic:a", ("", "dexA")), member("synthetic:b"))
    entries = tuple(admission(m.member_id) for m in members)
    obs = (
        observation("synthetic:a", size="1.25"),
        observation("synthetic:a", dex="dexA", size="-0.25"),
        observation("synthetic:b", size="-1"),
    )
    p = result(members, entries, obs, (mark(), mark(dex="dexA")))
    assert p["coherent"]
    assert p["inventory_classes"] == {
        "long_only": 0,
        "short_only": 1,
        "mixed": 1,
        "flat": 0,
    }
    assert p["quotes"]["USDC"]["long"] == "125.00"
    assert p["quotes"]["USDC"]["short"] == "125.00"
    assert p["quotes"]["USDC"]["net"] == "0.00"
    assert p["quotes"]["USDC"]["bias"] == "0.00/250.00"
    assert p["quotes"]["USDC"]["concentration_hhi"] == "32500.0000/62500.0000"
    assert p["oi_fraction"] is None
    flat = result(
        (members[1],), (entries[1],), (observation("synthetic:b", empty=True),)
    )
    assert flat["quotes"] == {}
    assert flat["inventory_classes"]["flat"] == 1
    long_only = result(
        (members[1],), (entries[1],), (observation("synthetic:b", size="1"),), (mark(),)
    )
    assert long_only["quotes"]["USDC"]["long_short_ratio"] is None
    assert long_only["quotes"]["USDC"]["ratio_null_reason"] == "zero_short"


def test_missing_namespace_and_invalid_mark_cannot_become_flat():
    m = member(dexes=("", "dexA"))
    p = result((m,), (admission(),), (observation(empty=True),))
    assert p["expected_cells"] == 2 and p["fresh_cells"] == 1
    assert p["eligible_accounts"] == 0 and p["inventory_classes"]["flat"] == 0
    p = result((member(),), (admission(),), (observation(),), (mark(price="0"),))
    assert p["eligible_accounts"] == 0 and p["excluded_cells"] == {"mark_or_units": 1}
    assert p["inventory_classes"]["long_only"] == 1
    p = result((member(),), (admission(),), (observation(),), (mark(source=T + 1),))
    assert p["eligible_accounts"] == 0


def test_public_parent_empty_scope_does_not_discover_child_or_expose_liquidation():
    raw = json.dumps(state()).encode()
    obs = import_clearinghouse(
        raw,
        member_id=HLP_PARENT,
        dex="",
        universe={"BTC": ("btc", "BTC")},
        sent_ns=T - 200,
        received_ns=T - 50,
        receipt_seq=1,
        mode="standard",
        authorized=True,
    )
    assert obs.status == "ok" and obs.positions == ()
    parent = result((member(HLP_PARENT),), (admission(HLP_PARENT),), (obs,))
    assert parent["confirmed_empty_cells"] == 1 and parent["expected_accounts"] == 1
    assert "liquidation" not in json.dumps(parent).lower()
    assert "child" not in json.dumps(parent).lower()
    with pytest.raises(PermissionError):
        import_clearinghouse(
            raw,
            member_id="0x" + "1" * 40,
            dex="",
            universe={},
            sent_ns=1,
            received_ns=2,
            receipt_seq=1,
            mode="standard",
            authorized=True,
        )


def test_importer_preserves_size_liquidation_and_rejects_unknown_symbol_mode():
    raw = json.dumps(
        state(
            [
                {
                    "position": {
                        "coin": "BTC",
                        "szi": "-0.00001",
                        "liquidationPx": "123.456",
                    }
                }
            ]
        )
    ).encode()
    args = dict(
        member_id=HLP_PARENT,
        dex="",
        sent_ns=T - 200,
        received_ns=T - 50,
        receipt_seq=2,
        mode="standard",
        authorized=True,
    )
    obs = import_clearinghouse(raw, universe={"BTC": ("btc-epoch", "BTC")}, **args)
    assert obs.positions[0].signed_size == "-0.00001"
    assert obs.positions[0].liquidation_px == "123.456"
    assert import_clearinghouse(raw, universe={}, **args).status == "unknown_symbol"
    assert (
        import_clearinghouse(
            raw, universe={"BTC": ("btc", "BTC")}, **(args | {"mode": "unverified"})
        ).status
        == "unsupported_mode"
    )
    assert import_clearinghouse(b"{", universe={}, **args).status == "malformed"
    assert (
        import_clearinghouse(
            b'{"time": 1, "assetPositions": []}', universe={}, **args
        ).status
        == "malformed"
    )
    metadata = json.dumps(
        [
            {"universe": [{"name": "BTC"}, {"name": "ETH"}]},
            [{"markPx": "100.125"}, {"markPx": "20"}],
        ]
    ).encode()
    marks = import_asset_context(
        metadata,
        dex="",
        universe={"BTC": ("btc-epoch", "BTC", "USDC")},
        received_ns=T - 50,
        version="asset-v1",
    )
    assert len(marks) == 1 and marks[0].price == "100.125"
    assert marks[0].clock_domain == "local_receipt"
    source = import_clearinghouse(
        json.dumps(
            state([{"position": {"coin": "BTC", "szi": "1", "liquidationPx": None}}])
        ).encode(),
        universe={"BTC": ("btc-epoch", "BTC")},
        **args,
    )
    view = result((member(HLP_PARENT),), (admission(HLP_PARENT),), (source,), marks)
    assert view["quotes"]["USDC"]["gross"] == "100.125"
    assert "liquidation" not in json.dumps(view).lower()


def test_budget_requires_explicit_prospective_public_scope_and_privacy():
    grant = CaptureAuthorization("hlp_protocol_inventory", T - 100, T + 100, 1, 65536)
    url, body, budget = plan_request(HLP_PARENT, "", grant, CaptureBudget(), T)
    assert url == "https://api.hyperliquid.xyz/info"
    assert body == {"type": "clearinghouseState", "user": HLP_PARENT, "dex": ""}
    assert account_received(budget, 300, grant).bytes_received == 300
    with pytest.raises(PermissionError):
        plan_request(HLP_PARENT, "", grant, budget, T)
    with pytest.raises(PermissionError):
        plan_request("synthetic:private", "", grant, CaptureBudget(), T)
    with pytest.raises(PermissionError):
        plan_request(HLP_PARENT, "", None, CaptureBudget(), T)
    context_grant = CaptureAuthorization(
        "hlp_protocol_inventory", T - 100, T + 100, 2, 2 * 256 * 1024
    )
    _, context, next_budget = plan_context_request(
        "", context_grant, CaptureBudget(), T
    )
    assert context == {"type": "metaAndAssetCtxs", "dex": ""}
    assert context_received(next_budget, 72_733, context_grant).bytes_received == 72_733
    with pytest.raises(PermissionError):
        plan_context_request("unreviewed", context_grant, CaptureBudget(), T)
    with pytest.raises(PermissionError):
        plan_context_request("", context_grant, next_budget, T + 1)
    private = tuple(member(f"synthetic:private-{n}", public=False) for n in range(11))
    revisions = tuple(admission(m.member_id) for m in private)
    observations = tuple(
        observation(m.member_id, empty=n > 0) for n, m in enumerate(private)
    )
    suppressed = result(private, revisions, observations, (mark(),))
    assert suppressed["suppressed"] == "small_cell"
    assert suppressed["quotes"] == {} and suppressed["inventory_classes"] is None
    assert all(m.member_id not in json.dumps(suppressed) for m in private)
    all_flat = result(
        private, revisions, tuple(observation(m.member_id, empty=True) for m in private)
    )
    assert all_flat["suppressed"] is None
    assert all_flat["inventory_classes"]["flat"] == 11


def test_private_dominance_and_small_quote_cells_are_withheld_entirely():
    members = tuple(member(f"synthetic:group-{i}", public=False) for i in range(10))
    revisions = tuple(admission(m.member_id) for m in members)
    observations = tuple(
        observation(m.member_id, size="91" if i == 0 else "1")
        for i, m in enumerate(members)
    )
    output = result(members, revisions, observations, (mark(),))
    assert output["suppressed"] == "dominant_member"
    assert output["expected_cells"] is None
    assert output["attrition"] is None
    assert output["quotes"] == {}
    assert output["scope"] == "suppressed"


def test_distinct_quote_units_never_sum_and_late_restated_receipt():
    m = member()
    first = observation(size="1", received=T - 50)
    correction = observation(size="-1", received=T + 100, seq=2)
    initial = result((m,), (admission(),), (first, correction), (mark(),), known=T)
    restated = result(
        (m,), (admission(),), (first, correction), (mark(),), known=T + 100
    )
    assert initial["quotes"]["USDC"]["net"] == "100"
    assert restated["quotes"]["USDC"]["net"] == "-100"
    late = replace(correction, sent_ns=T + 10, revision_of=first.payload_sha256)
    unlinked = replace(correction, sent_ns=T + 10, revision_of=None)
    assert (
        result((m,), (admission(),), (first, unlinked), (mark(),), known=T + 100)[
            "quotes"
        ]["USDC"]["net"]
        == "100"
    )
    assert (
        result((m,), (admission(),), (first, late), (mark(),), known=T + 100)["quotes"][
            "USDC"
        ]["net"]
        == "-100"
    )
    eth = Observation(
        m.member_id,
        "",
        T - 100,
        T - 200,
        T - 50,
        3,
        "ok",
        (
            Position("BTC", "btc-perp-epoch-1", "1", "BTC"),
            Position("ETH", "eth-epoch", "-2", "ETH"),
        ),
        "hyperliquid:info:clearinghouseState",
        "a" * 64,
    )
    eth_mark = Mark(
        "",
        "ETH",
        "eth-epoch",
        "ETH",
        "USDT",
        "20",
        T - 100,
        T - 50,
        "hyperliquid:info:metaAndAssetCtxs",
        "v1",
    )
    output = result((m,), (admission(),), (eth,), (mark(), eth_mark))
    assert output["quotes"]["USDC"]["long"] == "100"
    assert output["quotes"]["USDT"]["short"] == "40"
    assert output["inventory_classes"]["mixed"] == 1
    assert "gross" not in output  # No fabricated cross-quote grand total.
    zero = result((m,), (admission(),), (observation(size="0"),))
    assert zero["eligible_accounts"] == 1
    assert zero["inventory_classes"]["flat"] == 1


@pytest.mark.parametrize("precision,rounding", [(6, ROUND_DOWN), (28, ROUND_UP)])
def test_inventory_and_ratios_are_exact_independent_of_decimal_context(
    precision, rounding
):
    sizes = (
        "123456789012345678901234567890.123456789",
        "0.000000000000000000000000000007",
        "-123456789012345678901234567891.123456789",
    )
    price = "987654321098765432109876543210.987654321"
    members = tuple(member(f"synthetic:exact-{i}") for i in range(len(sizes)))
    observations = tuple(
        observation(m.member_id, size=size) for m, size in zip(members, sizes)
    )
    with localcontext() as context:
        context.clear_flags()
        context.prec = precision
        context.rounding = rounding
        context.Emin = -9
        context.Emax = 9
        context.traps[Inexact] = True
        output = result(
            members,
            tuple(admission(m.member_id) for m in members),
            observations,
            (mark(price=price),),
        )
        assert context.prec == precision
        assert context.rounding == rounding
        assert context.Emin == -9 and context.Emax == 9
        assert not context.flags[Inexact]

    values = tuple(Fraction(size) * Fraction(price) for size in sizes)
    long = sum((value for value in values if value > 0), Fraction())
    short = -sum((value for value in values if value < 0), Fraction())
    gross = long + short
    quote = output["quotes"]["USDC"]
    assert output["coherent"]
    assert Fraction(quote["long"]) == long
    assert Fraction(quote["short"]) == short
    assert Fraction(quote["gross"]) == gross
    assert Fraction(quote["net"]) == long - short
    expected_ratios = {
        "bias": (long - short) / gross,
        "long_share": long / gross,
        "long_short_ratio": long / short,
        "concentration_hhi": sum((value * value for value in values), Fraction())
        / (gross * gross),
        "largest_share": max(abs(value) for value in values) / gross,
    }
    for name, expected in expected_ratios.items():
        numerator, denominator = quote[name].split("/")
        assert Fraction(numerator) / Fraction(denominator) == expected


@pytest.mark.parametrize(
    "largest,suppressed",
    [
        ("2.249999999999999999999999999999", None),
        ("2.25", None),
        ("2.250000000000000000000000000001", "dominant_member"),
    ],
)
def test_private_dominance_threshold_uses_exact_inventory(largest, suppressed):
    members = tuple(member(f"synthetic:private-{i}", public=False) for i in range(10))
    observations = tuple(
        observation(m.member_id, size=largest if i == 0 else "1")
        for i, m in enumerate(members)
    )
    with localcontext() as context:
        context.prec = 6
        context.traps[Inexact] = True
        output = result(
            members,
            tuple(admission(m.member_id) for m in members),
            observations,
            (mark(price="1"),),
        )
    assert output["suppressed"] == suppressed
    if suppressed is not None:
        assert output["quotes"] == {}
        assert output["eligible_accounts"] is None
    else:
        assert output["eligible_accounts"] == 10
        assert Fraction(output["quotes"]["USDC"]["gross"]) == Fraction(largest) + 9


def test_roster_namespace_cap_applies_across_all_members():
    members = (
        member("synthetic:one", ("",)),
        member("synthetic:two", ("dexA",)),
        member("synthetic:inactive", ("dexB",)),
    )
    memberships = (
        admission(members[0].member_id),
        admission(members[1].member_id),
        admission(members[2].member_id, state="inactive"),
    )
    with pytest.raises(ValueError, match="total DEX scope"):
        result(members, memberships)
