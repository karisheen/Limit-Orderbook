"""Controlled arithmetic fixtures, not observed exchange or delivery evidence."""

from dataclasses import replace
from decimal import Decimal, localcontext
from fractions import Fraction as F

import pytest

from src.market_intelligence.flow import (
    Amounts,
    Coverage,
    DeliveryTransaction,
    FlowBin,
    FX,
    Limits,
    Member,
    Membership,
    Observation,
    Reset,
    compute_native_rows,
    project_rows,
    public_value,
)
from src.market_intelligence.flow_adapters import (
    archive_kline_bin,
    archive_sql_bin,
    archive_trade,
    binance_sensor_trade,
    bybit_sensor_trades,
)


def member(name="spot", **changes):
    values = dict(
        id=name,
        source="controlled-fixture",
        venue="binance",
        family="spot",
        instrument="BTCUSDT",
        leg="spot",
        representation="trades",
        base="BTC",
        quote="USDT",
        native_unit="BTC",
        valuation="base",
        multiplier=F(1),
        valid_from_ns=0,
        valid_to_ns=10**15,
        known_ns=0,
        metadata_ref="controlled:metadata",
    )
    values.update(changes)
    return Member(**values)


def basket(*members, anchor_ns=0, **changes):
    return Membership(
        "controlled:population", members or (member(),), anchor_ns, 0, "BTC", **changes
    )


def obs(
    identity, quantity, side="buy", at=1, known=2, leg="spot", price="100", **changes
):
    values = dict(
        member_id=leg,
        identity=str(identity),
        event_ns=at,
        known_ns=known,
        quantity=F(quantity),
        price=F(price),
        side=side,
        provenance="controlled:row:" + str(identity),
        evidence="archive_event_order",
    )
    values.update(changes)
    return Observation(**values)


def proof(name="spot", start=0, end=10, status="full", known=2, **changes):
    return Coverage(
        name,
        start,
        end,
        known,
        status,
        "controlled reconciliation premise",
        "controlled:coverage:" + name,
        **changes,
    )


def native(membership, observations=(), **changes):
    values = dict(start_ns=0, end_ns=10, step_ns=10, cutoff_ns=20)
    values.update(changes)
    return compute_native_rows(membership, observations, **values)


def test_paired_exact_base_quote_divergence_and_public_strings():
    m = basket(member(), member("perp", family="um", leg="perp"))
    rows = native(
        m,
        (
            obs(1, 2),
            obs(2, 1, "sell", price="101"),
            obs(3, 3, "sell", leg="perp", price="103"),
            obs(4, 1, leg="perp", price="102"),
        ),
        coverage=(proof(), proof("perp")),
    )
    result = project_rows(m, rows, quote_unit="USDT")[0]
    assert result.full_base.known_net == -1
    assert result.full_quote.known_net == -108
    assert result.spot_base.known_net == 1
    assert result.perp_base.known_net == -2
    assert result.divergence == F(5, 6)
    assert result.cvd_strict == -1
    assert public_value(result)["full_quote"]["known_net"] == "-108"
    assert public_value(result)["start_ns"] == "0"
    assert public_value(result)["divergence"] == "5/6"


def test_future_suffix_cannot_change_old_known_prefix():
    m = basket()
    first = obs(1, 2)
    late = obs(2, "1/2", "unknown", known=15)
    conflict_future = replace(first, quantity=F(99), known_ns=30)
    original = project_rows(m, native(m, (first,), cutoff_ns=12, coverage=(proof(),)))
    with_future = project_rows(
        m,
        native(
            m,
            (first, late, conflict_future),
            cutoff_ns=12,
            coverage=(proof(), proof(status="gap", known=30)),
        ),
    )
    assert original == with_future
    revised = project_rows(
        m, native(m, (first, late), cutoff_ns=15, coverage=(proof(),))
    )[0]
    assert revised.observed_base.bounds == (F(3, 2), F(5, 2))
    assert revised.full_base is None
    assert revised.observed_base.imbalance is None
    assert revised.cvd_known == 2
    assert revised.cvd_strict is None


def test_unknown_contaminates_strict_cvd_until_explicit_reset():
    m = basket()
    rows = native(
        m,
        (obs(1, "1/2", "unknown"), obs(2, 1, at=11), obs(3, 2, at=21)),
        end_ns=30,
        coverage=(proof(end=30),),
    )
    output = project_rows(m, rows, resets=(Reset(20, 3, "controlled:reset"),))
    assert output[0].cvd_bounds == (F(-1, 2), F(1, 2))
    assert output[1].full_base.known_net == 1
    assert output[1].cvd_strict is None
    assert output[1].cvd_bounds == (F(1, 2), F(3, 2))
    assert output[2].cvd_strict == 2
    assert output[2].anchor_ns == 20
    assert output[2].segment == 2


def test_gap_resets_cvd_and_future_gap_does_not_rewrite_prefix():
    m = basket()
    observations = (obs(1, 5), obs(2, 2, at=11), obs(3, "1/4", at=21))
    coverage = (proof(end=30), proof(start=10, end=20, status="gap", known=15))
    rows = native(m, observations, end_ns=30, coverage=coverage)
    output = project_rows(m, rows)
    assert output[0].cvd_strict == 5
    assert output[1].cvd_known is None
    assert output[2].cvd_strict == F(1, 4)
    assert output[2].anchor_ns == 20
    assert output[2].segment == 2
    earlier = project_rows(
        m, native(m, observations, end_ns=30, coverage=coverage, cutoff_ns=12)
    )
    assert earlier[1].cvd_strict == 7


def test_pre_anchor_and_omitted_prefix_never_accumulate():
    m = basket(anchor_ns=10)
    rows = native(
        m, (obs(1, 9), obs(2, 1, at=11)), end_ns=20, coverage=(proof(end=20),)
    )
    result = project_rows(m, rows)
    assert result[0].cvd_strict is None
    assert result[1].cvd_strict == 1
    after = native(
        m,
        (obs(2, 1, at=21), obs(3, 2, at=31)),
        start_ns=20,
        end_ns=40,
        coverage=(proof(start=20, end=40),),
    )
    assert all(row.cvd_known is None for row in project_rows(m, after))
    reset = project_rows(m, after, resets=(Reset(20, 2, "controlled:reset"),))
    assert reset[-1].cvd_strict == 3


def test_missing_member_preserves_subset_without_survivor_rescaling():
    m = basket(member(), member("perp", leg="perp", family="um"))
    result = project_rows(m, native(m, (obs(1, 1),), coverage=(proof(),)))[0]
    assert result.observed_base.known_net == 1
    assert result.full_base is None
    assert result.divergence is None
    assert result.cvd_strict is None
    assert result.expected_members == ("spot", "perp")
    assert result.observed_members == ("spot",)
    assert result.status == "partial"


def test_fx_requires_known_valid_nonstale_evidence_and_never_assumes_parity():
    m = basket()
    rows = native(m, (obs(1, 1),), coverage=(proof(),))
    good = FX(
        "USDT",
        "USD",
        F(99, 100),
        0,
        10,
        2,
        9,
        "controlled:fx",
        "midpoint",
        ("USDT", "USD"),
    )
    assert (
        project_rows(m, rows, quote_unit="USD", fx=(good,))[0].full_quote.known_net
        == 99
    )
    for rates in (
        (),
        (replace(good, known_ns=21),),
        (replace(good, valid_from_ns=1),),
        (replace(good, max_age_ns=8),),
        (replace(good, valid_to_ns=9),),
    ):
        result = project_rows(m, rows, quote_unit="USD", fx=rates)[0]
        assert result.full_quote is None
        assert result.observed_quote is None
        assert result.full_base.known_net == 1
        assert result.status == "partial"
    with pytest.raises(ValueError):
        FX("USDT", "USD", F(0), 0, 10, 2, 10, "controlled", "mid", ("USDT", "USD"))


def test_exact_boundaries_and_proven_quiet_zero_are_not_missing():
    m = basket()
    rows = native(
        m,
        (obs(1, 100, at=9), obs(2, 2, at=10), obs(3, 50, at=20)),
        start_ns=10,
        end_ns=20,
        coverage=(proof(start=10, end=20),),
    )
    assert rows[0].base.known_net == 2
    quiet = project_rows(m, native(m, coverage=(proof(),)))[0]
    assert quiet.full_base == Amounts()
    assert quiet.full_base.imbalance is None
    assert quiet.cvd_strict == 0
    missing = project_rows(m, native(m))[0]
    assert missing.observed_base is None
    assert missing.full_base is None
    assert missing.cvd_strict is None


def test_duplicate_population_and_unannounced_member_are_rejected():
    raw = member()
    for replica in (
        replace(raw, id="aggregate", representation="aggTrades"),
        replace(raw, id="replica", source="different_source"),
        replace(raw, id="normal", rpi_policy="normal"),
        replace(raw, id="kline", representation="1m"),
    ):
        with pytest.raises(ValueError, match="duplicate execution population"):
            basket(raw, replica)
    with pytest.raises(ValueError, match="unannounced"):
        native(basket(), (obs(1, 1, leg="other"),))


def test_duplicate_identity_adds_zero_and_conflict_quarantines_all_economics():
    m = basket()
    first = obs(1, 2)
    duplicate = replace(first, known_ns=3, provenance="controlled:replica")
    rows = native(m, (first, duplicate), coverage=(proof(),))
    assert rows[0].base.known_net == 2
    assert "controlled:replica" in rows[0].provenance
    conflict = replace(first, quantity=F(4))
    result = project_rows(
        m, native(m, (first, conflict, obs(2, 1)), coverage=(proof(),))
    )[0]
    assert result.observed_base.known_net == 1
    assert result.full_base is None
    assert "spot:conflicting_identity" in result.reasons


def test_native_delivery_is_complete_transaction_order_not_event_sort():
    m = basket()
    later_event = obs(
        1, 2, at=8, evidence="native_delivery", receive_ns=1, clock="controlled:clock"
    )
    earlier_event = obs(
        2,
        1,
        "sell",
        at=2,
        evidence="native_delivery",
        receive_ns=2,
        clock="controlled:clock",
    )
    tx1 = DeliveryTransaction(
        "controlled:scope",
        "controlled:clock",
        1,
        5,
        1,
        (later_event,),
        "controlled:tx1",
        True,
        True,
    )
    tx2 = DeliveryTransaction(
        "controlled:scope",
        "controlled:clock",
        2,
        15,
        1,
        (earlier_event,),
        "controlled:tx2",
        True,
        True,
    )
    kwargs = dict(
        transactions=(tx1, tx2),
        delivery_scope="controlled:scope",
        delivery_highwater=2,
        coverage=(proof(),),
    )
    prefix = native(m, cutoff_ns=10, **kwargs)[0]
    assert prefix.base.known_net == 2
    assert prefix.delivery_highwater == 1
    assert native(m, **kwargs)[0].base.known_net == 1
    with pytest.raises(ValueError, match="regressed"):
        native(
            m,
            transactions=(tx2, tx1),
            delivery_scope="controlled:scope",
            delivery_highwater=2,
        )
    with pytest.raises(ValueError, match="complete admitted transaction"):
        native(m, (later_event,))
    with pytest.raises(ValueError, match="complete admitted"):
        replace(tx1, complete=False)
    with pytest.raises(ValueError, match="incomplete transaction"):
        replace(tx1, expected_count=2)
    with pytest.raises(ValueError, match="not owner delivery"):
        replace(tx1, receipts=(replace(later_event, evidence="arrival_only"),))


def test_receipt_clock_is_explicit_and_not_exchange_publication_time():
    m = basket(metadata_at_ns=100)
    sensor = obs(
        1, 1, at=100, evidence="arrival_only", receive_ns=5, clock="collector-a"
    )
    assert native(m, (sensor,))[0].base is None
    rows = native(
        m,
        (sensor,),
        basis="receive",
        clock="collector-a",
        coverage=(proof(basis="receive", clock="collector-a"),),
    )
    assert rows[0].base.known_net == 1
    assert rows[0].evidence == ("arrival_only",)
    with pytest.raises(ValueError, match="incomparable"):
        native(m, (sensor,), basis="receive", clock="collector-b")
    with pytest.raises(ValueError, match="archive does not provide"):
        replace(sensor, evidence="archive_event_order")


def test_sql_bins_match_receipt_sums_without_float_or_closing_price_math():
    m = basket()
    physical = archive_sql_bin(
        m.members[0],
        dict(
            start_ns=0,
            end_ns=10,
            native_buy=Decimal("2"),
            native_sell=Decimal("1"),
            native_unknown=0,
            quote_buy=Decimal("200"),
            quote_sell=Decimal("101"),
            quote_unknown=0,
        ),
        known_ns=2,
        provenance=("controlled:physical",),
    )
    result = native(m, bins=(physical,), coverage=(proof(),))[0]
    assert result.base.known_net == 1
    assert result.quote.known_net == 99
    with pytest.raises(ValueError, match="overlapping"):
        native(m, (obs(1, 2),), bins=(physical,))
    with pytest.raises(ValueError, match="overlapping"):
        native(m, bins=(physical, physical))
    with pytest.raises(ValueError, match="boundaries"):
        native(m, bins=(replace(physical, end_ns=9),))
    with pytest.raises(ValueError, match="float"):
        archive_sql_bin(
            m.members[0],
            dict(
                start_ns=0, end_ns=10, native_buy=0.1, native_sell=0, native_unknown=0
            ),
            known_ns=2,
            provenance=("controlled:bad-sql",),
        )


def test_inverse_and_large_decimal_sums_ignore_decimal_context_rounding():
    inverse = member(
        valuation="inverse", multiplier=F(100), native_unit="contract", quote="USD"
    )
    with localcontext() as context:
        context.prec = 3
        rows = native(
            basket(inverse), (obs(1, 100, price="50000"),), coverage=(proof(),)
        )
        assert rows[0].base.known_net == F(1, 5)
        assert rows[0].quote.known_net == 10000
        amounts = Amounts(Decimal("123456789.123456789")) + Amounts(
            Decimal("0.000000001")
        )
        assert amounts.buy == F("123456789.123456790")
    thirds = native(basket(inverse), (obs(2, 1, price="3"),), coverage=(proof(),))[0]
    assert thirds.base.known_net == F(100, 3)
    assert public_value(thirds)["base"]["known_net"] == "100/3"


def test_excluded_legs_and_metadata_validity_remain_visible():
    excluded = member("reference", family="um", leg="perp", product="stock")
    m = basket(member(), excluded)
    result = project_rows(m, native(m, (obs(1, 1),), coverage=(proof(),)))[0]
    assert result.expected_members == ("spot",)
    assert result.excluded_members == (("reference", "unsupported_underlying_product"),)
    assert result.full_base.known_net == 1
    expired = basket(member(valid_to_ns=5))
    assert not native(expired, (obs(1, 1),), coverage=(proof(),))[0].eligible
    with pytest.raises(ValueError, match="metadata not known"):
        basket(member(known_ns=1))
    with pytest.raises(ValueError, match="incomparable base"):
        basket(member(base="ETH"))


def test_caps_bound_rows_grid_members_and_coverage_expansion():
    with pytest.raises(ValueError, match="bin cap"):
        native(basket(limits=Limits(max_bins=1)), end_ns=20)
    with pytest.raises(ValueError, match="cap"):
        native(basket(limits=Limits(max_rows=1)), (obs(1, 1), obs(2, 1)))
    with pytest.raises(ValueError, match="cap"):
        native(basket(limits=Limits(max_rows=2)), end_ns=30, coverage=(proof(end=30),))


def test_binance_schema_strict_boolean_product_and_rpi_populations():
    raw = member()
    payload = dict(e="trade", s="BTCUSDT", t=1, T=123, E=999, p="100", q="2", m=False)
    kwargs = dict(
        known_ns=1000,
        receive_ns=900,
        clock="controlled:collector",
        provenance="controlled:wire",
    )
    result = binance_sensor_trade(raw, payload, **kwargs)
    assert result.event_ns == 123_000_000
    assert result.receive_ns == 900
    assert result.side == "buy"
    assert result.evidence == "arrival_only"
    for invalid in ("false", 0, 1, "true"):
        with pytest.raises(ValueError, match="boolean"):
            binance_sensor_trade(raw, dict(payload, m=invalid), **kwargs)
    assert binance_sensor_trade(raw, dict(payload, m=None), **kwargs).side == "unknown"
    assert binance_sensor_trade(raw, dict(payload, st=2), **kwargs).excluded_reason
    aggregate = replace(
        raw, family="um", leg="perp", representation="aggTrades", rpi_policy="normal"
    )
    aggregate_payload = dict(
        e="aggTrade", s="BTCUSDT", a=2, f=1, l=3, T=123, p="100", q="2", m=True
    )
    unknown = binance_sensor_trade(aggregate, aggregate_payload, **kwargs)
    assert unknown.excluded_reason == "unknown_rpi_decomposition"
    normal = binance_sensor_trade(
        aggregate, dict(aggregate_payload, nq="1.25"), **kwargs
    )
    assert normal.quantity == F(5, 4)
    assert normal.side == "sell"
    with pytest.raises(ValueError, match="exceeds"):
        binance_sensor_trade(aggregate, dict(aggregate_payload, nq="3"), **kwargs)
    with pytest.raises(ValueError, match="canonical representation"):
        binance_sensor_trade(raw, aggregate_payload, **kwargs)


def test_bybit_schema_keeps_quote_and_unknown_side_and_rejects_truthy_flags():
    bybit = member(
        venue="bybit", family="linear", leg="perp", quote="USDC", instrument="BTCPERP"
    )
    row = dict(
        T=123, s="BTCPERP", S="Sell", v="0.5", p="100", i="trade-a", BT=False, RPI=True
    )
    payload = dict(topic="publicTrade.BTCPERP", data=[row])
    kwargs = dict(
        known_ns=1000,
        receive_ns=900,
        clock="controlled:bybit",
        provenance="controlled:wire",
    )
    result = bybit_sensor_trades(bybit, payload, **kwargs)[0]
    assert result.quantity == F(1, 2)
    assert result.side == "sell"
    assert (
        native(
            basket(bybit),
            (result,),
            start_ns=120_000_000,
            end_ns=130_000_000,
            step_ns=10_000_000,
            cutoff_ns=1000,
        )[0].quote_unit
        == "USDC"
    )
    for field in ("BT", "RPI"):
        with pytest.raises(ValueError, match="boolean"):
            bybit_sensor_trades(
                bybit, dict(payload, data=[dict(row, **{field: "false"})]), **kwargs
            )
    unknown = bybit_sensor_trades(
        bybit, dict(payload, data=[dict(row, S="unexpected")]), **kwargs
    )[0]
    assert unknown.side == "unknown"
    excluded = bybit_sensor_trades(
        replace(bybit, rpi_policy="normal"), payload, **kwargs
    )[0]
    assert excluded.excluded_reason == "excluded_rpi_population"


def test_archive_agg_raw_kline_are_distinct_and_have_no_receipt_clock():
    raw = member()
    row = dict(id=1, event_ns=2, price="100", quantity="2", buyer_maker=False)
    result = archive_trade(raw, row, known_ns=10, provenance="controlled:archive")
    assert result.receive_ns is None
    assert result.clock is None
    assert result.evidence == "archive_event_order"
    with pytest.raises(ValueError, match="boolean"):
        archive_trade(
            raw,
            dict(row, buyer_maker="False"),
            known_ns=10,
            provenance="controlled:archive",
        )
    kline = replace(raw, representation="1m")
    bar = archive_kline_bin(
        kline,
        dict(event_ns=0, volume="3", buy_volume="2", close="9999"),
        known_ns=10,
        provenance="controlled:kline",
    )
    assert bar.base.known_net == 1
    assert bar.quote is None
    with pytest.raises(ValueError, match="exceeds"):
        archive_kline_bin(
            kline,
            dict(event_ns=0, volume="1", buy_volume="2"),
            known_ns=10,
            provenance="controlled:kline",
        )
    with pytest.raises(ValueError, match="minute aligned"):
        archive_kline_bin(
            kline,
            dict(event_ns=1, volume="1", buy_volume="0"),
            known_ns=10,
            provenance="controlled:kline",
        )


def test_divergence_requires_aligned_increments_and_not_cumulative_levels():
    m = basket(member(), member("perp", family="um", leg="perp"))
    rows = native(
        m,
        (
            obs(1, 100),
            obs(2, 100, "sell", leg="perp"),
            obs(3, 1, "sell", at=11),
            obs(4, 1, at=11, leg="perp"),
        ),
        end_ns=20,
        coverage=(proof(end=20), proof("perp", end=20)),
    )
    result = project_rows(m, rows)
    assert result[0].divergence == 2
    assert result[1].divergence == -2
    assert result[1].cvd_known == 0
    with pytest.raises(ValueError, match="unaligned"):
        project_rows(m, (rows[0], replace(rows[1], end_ns=11)))
    with pytest.raises(ValueError, match="splits a bin"):
        project_rows(m, rows, resets=(Reset(5, 2, "controlled:reset"),))


def test_metadata_expiration_hides_valuation_but_preserves_native_observation():
    m = basket(member(valid_to_ns=5))
    row = native(m, (obs(1, 2, at=6),), coverage=(proof(),))[0]
    assert row.native.known_net == 2
    assert row.base is None
    assert row.quote is None
    assert not row.eligible
    assert "metadata_invalid_for_observation" in row.reasons
    result = project_rows(m, (row,))[0]
    assert result.observed_base is None
    assert result.cvd_known is None


def test_receive_clocks_do_not_join_event_time_fx_or_metadata_implicitly():
    m = basket(metadata_at_ns=100)
    sensor = obs(1, 1, at=100, evidence="arrival_only", receive_ns=5, clock="collector")
    kwargs = dict(
        basis="receive",
        clock="collector",
        coverage=(proof(basis="receive", clock="collector"),),
    )
    with pytest.raises(ValueError, match="metadata anchor"):
        native(basket(), (sensor,), **kwargs)
    rows = native(m, (sensor,), **kwargs)
    rate = FX(
        "USDT",
        "USD",
        F(1),
        0,
        1000,
        2,
        1000,
        "controlled:fx",
        "midpoint",
        ("USDT", "USD"),
    )
    result = project_rows(m, rows, quote_unit="USD", fx=(rate,))[0]
    assert result.full_base.known_net == 1
    assert result.full_quote is None
    assert "fx_requires_event_time_bins:spot" in result.reasons


def test_fx_interval_join_handles_expiration_ambiguity_and_shared_quote():
    m = basket(member(), member("perp", family="um", leg="perp"))
    rows = native(
        m,
        (
            obs(1, 1),
            obs(2, 1, leg="perp"),
            obs(3, 1, at=11),
            obs(4, 1, at=11, leg="perp"),
        ),
        end_ns=20,
        coverage=(proof(end=20), proof("perp", end=20)),
    )
    first = FX(
        "USDT",
        "USD",
        F(99, 100),
        0,
        10,
        2,
        100,
        "controlled:fx:first",
        "midpoint",
        ("USDT", "USD"),
    )
    second = replace(
        first,
        rate=F(98, 100),
        valid_from_ns=10,
        valid_to_ns=20,
        source="controlled:fx:second",
    )
    result = project_rows(m, rows, quote_unit="USD", fx=(second, first))
    assert result[0].full_quote.known_net == 198
    assert result[1].full_quote.known_net == 196
    ambiguous = project_rows(
        m,
        rows,
        quote_unit="USD",
        fx=(
            first,
            replace(first, rate=F(1), source="controlled:fx:conflict"),
        ),
    )
    assert ambiguous[0].full_quote is None
    assert ambiguous[0].divergence is None
    assert ambiguous[1].full_quote is None


def test_known_rpi_exclusions_are_not_unknown_sign_or_missing_population():
    m = basket(member(rpi_policy="normal"))
    known_normal = obs(1, 2)
    excluded = obs(2, 9, excluded_reason="excluded_rpi_population")
    row = native(m, (known_normal, excluded), coverage=(proof(),))[0]
    assert row.eligible
    assert row.base == Amounts(2)
    assert "excluded_rpi_population" in row.reasons
    assert excluded.provenance in row.provenance
    assert project_rows(m, (row,))[0].cvd_strict == 2


def test_physical_bin_units_and_public_float_boundary_are_enforced():
    bad = FlowBin(
        "spot",
        0,
        10,
        2,
        Amounts(1),
        Amounts(2),
        Amounts(100),
        ("controlled:bad-units",),
    )
    with pytest.raises(ValueError, match="contradict native units"):
        native(basket(), bins=(bad,))
    with pytest.raises(ValueError, match="floats"):
        public_value({"quantity": 0.1})


def test_physical_unknown_sign_cannot_be_laundered_by_a_quote_sum():
    with pytest.raises(ValueError, match="sign populations disagree"):
        FlowBin(
            "spot",
            0,
            10,
            2,
            Amounts(unknown=1),
            Amounts(unknown=1),
            Amounts(buy=100),
            ("controlled:bad-side-sql",),
        )
