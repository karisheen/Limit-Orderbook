"""Authored synthetic fixtures: native semantics and exact, nonidentified zones."""

from dataclasses import replace
from fractions import Fraction as F

import pytest

from src.market_intelligence.liquidations import (
    BinanceSelector,
    Delivery,
    FillScope,
    Instrument,
    binance_force_order,
    bybit_all_liquidation,
    hyperliquid_fills,
    observation_bins,
    observation_snapshot,
)
from src.market_intelligence.zones import (
    Cohort,
    FlowAllocation,
    IsolatedPosition,
    MaintenanceTier,
    Mark,
    PriceTimeGrid,
    ReportedPosition,
    ScenarioInventory,
    ScenarioLot,
    TierSchedule,
    TurnoverInterval,
    advance_inventory,
    alternative_ranges,
    collateral_from_leverage,
    hypothetical_snapshot,
    reported_snapshot,
    solve_threshold,
)


INSTRUMENT = Instrument("synthetic", "BTCUSDT", "BTC", "USDT")
GRID = PriceTimeGrid(F(0), F(1), 200, 0, 10)


def delivery(sequence=1):
    return Delivery(
        "authored-session",
        sequence,
        3_000_000,
        4_000_000,
        "synthetic-v1",
        "authored fixture",
    )


def force_payload():
    return {
        "e": "forceOrder",
        "E": 2,
        "o": {
            "s": "BTCUSDT",
            "S": "SELL",
            "q": "10",
            "l": "1.25",
            "z": "3.75",
            "p": "100",
            "ap": "99.5",
            "T": 1,
            "X": "PARTIALLY_FILLED",
            "o": "LIMIT",
            "f": "IOC",
        },
    }


def force(payload=None, sequence=1, selector=None):
    return binance_force_order(
        force_payload() if payload is None else payload,
        instrument=replace(INSTRUMENT, venue="binance"),
        delivery=delivery(sequence),
        selector=selector or BinanceSelector("largest", "docs-2026-04-14"),
    )


def schedule(tiers=None, instrument=INSTRUMENT):
    return TierSchedule(
        instrument,
        "synthetic-tiers-v1",
        0,
        0,
        None,
        tiers or (MaintenanceTier(F(0), None, F(".005"), F(0)),),
        "authored mathematical fixture, not a venue schedule",
    )


def mark(price="100", instrument=INSTRUMENT, time=10):
    return Mark(instrument, F(price), time, time, "synthetic mark")


def solve(position, tiers=None, current=None, cutoff=10):
    return solve_threshold(
        position,
        schedule=tiers or schedule(),
        mark=current or mark(),
        cutoff_ns=cutoff,
        max_mark_age_ns=10,
    )


def position(side="long", entry="100", margin="10", size="1", fee="0", mode="isolated"):
    return IsolatedPosition(side, F(size), F(entry), F(margin), F(fee), mode)


def two_tiers():
    return schedule(
        (
            MaintenanceTier(F(0), F(100), F(".005"), F(0)),
            MaintenanceTier(F(100), None, F(".01"), F(".5")),
        )
    )


def test_binance_retains_quantity_price_time_roles_and_selected_snapshot_semantics():
    report = force().projection()
    assert report["quantities"] == {
        "original": "10",
        "last": "5/4",
        "accumulated": "15/4",
    }
    assert report["prices"] == {"order": "100", "average_execution": "199/2"}
    assert report["reported_price_valuations"] == {
        "requested_order": "1000",
        "reported_accumulated": "2985/8",
    }
    assert report["trade_ns"] == "1000000"
    assert report["event_ns"] == "2000000"
    assert report["native_fields"]["X"] == "PARTIALLY_FILLED"
    assert report["liquidated_side"] == "long"
    assert report["side_semantics"] == "closing_order"
    assert report["selector"]["effective"] == "unknown"
    assert report["economic_identity"] == "unavailable"
    assert report["additive_market_volume"] is False


def test_binance_documentation_era_does_not_imply_verified_backend_change():
    old = force(selector=BinanceSelector("latest", "docs-before-2026-04-14"))
    new = force()
    assert old.selector.documented != new.selector.documented
    assert old.selector.effective == new.selector.effective == "unknown"
    with pytest.raises(ValueError, match="backend"):
        BinanceSelector("largest", "2026-04-14", "largest")


def test_native_no_stable_ids_repeats_not_deduplicated_or_cumulative_summed():
    first = force()
    repeat = force(sequence=2)
    changed = force_payload()
    changed["o"]["z"] = "5"
    later = force(changed, sequence=3)
    result = observation_snapshot((first, repeat, later), cutoff_ns=4_000_000)
    assert len(result["rows"]) == 3
    assert result["rows"][1]["suspected_transport_repeat"] is True
    assert [row["quantities"]["accumulated"] for row in result["rows"]] == [
        "15/4",
        "15/4",
        "5",
    ]
    assert result["marketwide_quantity"] is None
    assert "total" not in result
    with pytest.raises(ValueError, match="same delivery"):
        observation_snapshot((first, first), cutoff_ns=4_000_000)


def test_binance_merged_inverse_contracts_have_no_linear_valuation():
    payload = force_payload()
    payload["o"].update(st=2, ps="BTCUSD")
    inverse = replace(
        INSTRUMENT, venue="binance", economics="inverse", quantity_unit="contracts"
    )
    result = binance_force_order(
        payload,
        instrument=inverse,
        delivery=delivery(),
        selector=BinanceSelector("largest", "synthetic-schema"),
    )
    assert result.projection()["reported_price_valuations"] == {}
    assert result.projection()["native_fields"]["ps"] == "BTCUSD"
    with pytest.raises(ValueError, match="subtype"):
        force(payload)


def test_bybit_all_batch_entries_and_bankruptcy_not_execution_price():
    item = {"s": "BTCUSDT", "S": "Buy", "v": "2.5", "p": "99", "T": 1}
    payload = {"topic": "allLiquidation.BTCUSDT", "ts": 2, "data": [item, dict(item)]}
    records = bybit_all_liquidation(
        payload, instrument=replace(INSTRUMENT, venue="bybit"), delivery=delivery()
    )
    assert len(records) == 2
    assert all(record.liquidated_side == "long" for record in records)
    result = observation_snapshot(records, cutoff_ns=4_000_000)
    assert [row["observation_id"][-1] for row in result["rows"]] == ["0", "1"]
    assert all(not row["suspected_transport_repeat"] for row in result["rows"])
    assert result["rows"][0]["prices"] == {"bankruptcy": "99"}
    assert result["rows"][0]["reported_price_valuations"] == {
        "bankruptcy_price": "495/2"
    }
    payload["topic"] = "liquidation.BTCUSDT"
    with pytest.raises(ValueError, match="deprecated"):
        bybit_all_liquidation(
            payload, instrument=replace(INSTRUMENT, venue="bybit"), delivery=delivery()
        )


def test_observation_bins_have_report_counts_and_roles_not_marketwide_amounts():
    result = observation_bins(
        (force(),),
        cutoff_ns=4_000_000,
        price_role="average_execution",
        price_origin="99",
        price_width=".5",
        price_count=3,
        time_origin_ns=0,
        time_step_ns=2_000_000,
    )
    cell = result["bins"][0]
    assert (cell["price_low"], cell["price_high"], cell["report_count"]) == (
        "199/2",
        "100",
        "1",
    )
    assert cell["start_ns"] == "0"
    assert result["marketwide_quantity"] is None
    empty = observation_snapshot((force(),), cutoff_ns=0)
    assert empty["status"] == "no_published_observations"
    assert empty["marketwide_quantity"] is None
    assert "total" not in empty


def hl_fill(**updates):
    value = {
        "coin": "dex:BTC",
        "time": 1,
        "tid": 1,
        "oid": 2,
        "side": "B",
        "startPosition": "-2",
        "sz": "1",
        "px": "101",
        "liquidation": {
            "liquidatedUser": "victim",
            "markPx": "100",
            "method": "market",
        },
    }
    value.update(updates)
    return value


def hl_records(fills, sequence=1, scope=None):
    return hyperliquid_fills(
        fills,
        instrument=Instrument("hyperliquid", "dex:BTC", "BTC", "USDC"),
        delivery=delivery(sequence),
        scope=scope
        or FillScope(
            "authored two-member cohort",
            frozenset(("victim", "other")),
            0,
            2_000_000,
            10,
        ),
    )


def test_hyperliquid_attribution_requires_owner_identity_and_reduction():
    records = hl_records(
        (("victim", hl_fill()), ("other", hl_fill(oid=3, side="A", startPosition="2")))
    )
    assert records[0].liquidated_side == "short"
    assert records[1].liquidated_side == "unknown"
    row = records[0].projection()
    assert row["prices"] == {"execution": "101", "liquidation_mark": "100"}
    assert row["instrument"]["symbol"] == "dex:BTC"
    assert "victim" not in str(row)
    assert (
        hl_records((("victim", hl_fill(startPosition="1")),))[0].liquidated_side
        == "unknown"
    )
    assert hl_records((("victim", hl_fill(sz="3")),))[0].liquidated_side == "unknown"
    assert hl_records((("victim", hl_fill(liquidation=None)),)) == ()


def test_hyperliquid_scoped_identity_dedup_and_conflicts():
    assert len(hl_records((("victim", hl_fill()), ("victim", hl_fill())))) == 1
    with pytest.raises(ValueError, match="conflicting"):
        hl_records((("victim", hl_fill()), ("victim", hl_fill(px="102"))))
    first = hl_records((("victim", hl_fill()),), sequence=1)
    reconnect = hl_records((("victim", hl_fill()),), sequence=2)
    result = observation_snapshot(first + reconnect, cutoff_ns=4_000_000)
    assert len(result["rows"]) == 1
    assert result["rows"][0]["economic_identity"] == "scoped_fill"


def test_hyperliquid_scope_bounds_never_expand_into_marketwide_lookup():
    with pytest.raises(ValueError, match="owner outside"):
        hl_records((("unlisted", hl_fill()),))
    with pytest.raises(ValueError, match="time outside"):
        hl_records((("victim", hl_fill(time=2)),))
    with pytest.raises(ValueError, match="scope"):
        hl_records(
            (("victim", hl_fill()), ("victim", hl_fill(oid=4))),
            scope=FillScope("one record", frozenset(("victim",)), 0, 2_000_000, 1),
        )
    with pytest.raises(ValueError, match="nonaggregated"):
        FillScope("unsupported", frozenset(("victim",)), 0, 2_000_000, 1, True)


def test_native_float_numbers_are_rejected_instead_of_rounded():
    payload = force_payload()
    payload["o"]["ap"] = 99.5
    with pytest.raises(ValueError, match="exact"):
        force(payload)


def test_exact_isolated_linear_long_short_roots_and_explicit_fee_reserve():
    long = solve(position())
    short = solve(position("short"))
    assert long.price == F(18000, 199)
    assert short.price == F(22000, 201)
    assert long.adverse_bps == F(190000, 199)
    assert solve(position(fee=".001")).price == F(45000, 497)
    assert solve(position(fee=".001")).price > long.price
    assert solve(position("short", fee=".001")).price < short.price
    assert solve(position(margin="20")).price < long.price
    assert (
        collateral_from_leverage(
            size_base="1",
            entry="100",
            leverage="10",
            extra_margin_quote="3",
            settled_costs_quote="1",
        )
        == 12
    )


def test_root_uses_destination_tier_and_exact_half_open_boundary():
    tiers = two_tiers()
    crossed = solve(
        position(entry="110", margin="20"), tiers=tiers, current=mark("110")
    )
    assert crossed.price == F(18000, 199)
    assert crossed.tier_index == 0
    short = solve(position("short"), tiers=tiers)
    assert short.price == F(11050, 101)
    assert short.tier_index == 1
    boundary = solve(
        position(entry="110", margin="10.5"), tiers=tiers, current=mark("110")
    )
    assert boundary.price == 100
    assert boundary.tier_index == 1
    assert (
        tiers.tiers[0].rate * 100 - tiers.tiers[0].deduction
        == tiers.tiers[1].rate * 100 - tiers.tiers[1].deduction
    )


def test_schedule_floor_and_finite_upper_refuse_out_of_domain_roots():
    finite = schedule((MaintenanceTier(F(0), F(105), F(".005"), F(0)),))
    assert solve(position("short"), tiers=finite).status == "unsupported"
    assert (
        solve(position("short"), tiers=finite).reason
        == "root_outside_supported_schedule"
    )
    floor = schedule((MaintenanceTier(F(95), None, F(".005"), F(0)),))
    assert solve(position(), tiers=floor).reason == "root_outside_supported_schedule"
    assert (
        solve(position(), tiers=floor, current=mark("94")).reason
        == "current_notional_outside_schedule"
    )
    with pytest.raises(ValueError, match="continuous"):
        schedule(
            (
                MaintenanceTier(F(0), F(100), F(".005"), F(0)),
                MaintenanceTier(F(100), None, F(".01"), F(0)),
            )
        )


def test_cross_inverse_and_excessive_reserve_are_not_linear_fallbacks():
    assert solve(position(mode="cross")).status == "unsupported"
    assert solve(position(mode="portfolio")).status == "unsupported"
    inverse = replace(INSTRUMENT, economics="inverse", quantity_unit="contracts")
    result = solve_threshold(
        position(),
        schedule=schedule(instrument=inverse),
        mark=mark(instrument=inverse),
        cutoff_ns=10,
        max_mark_age_ns=10,
    )
    assert result.reason == "requires_linear_base_economics"
    assert solve(position(fee=".995")).status == "unsupported"


def test_zero_position_no_positive_root_and_already_breached_are_distinct():
    assert solve(position(size="0")).status == "zero_position"
    assert solve(position(margin="0")).status == "already_breached"
    assert solve(position(margin=".5")).status == "already_breached"
    assert solve(position(margin="100")).status == "no_positive_root"
    zero_maintenance = schedule((MaintenanceTier(F(0), None, F(0), F(0)),))
    assert (
        solve(position(margin="100"), tiers=zero_maintenance).status
        == "no_positive_root"
    )
    assert solve(position("short"), tiers=zero_maintenance).price == 110
    breached = solve(position(), current=mark("90"))
    assert breached.status == "already_breached"
    assert breached.price is None


def test_schedule_and_mark_must_be_known_effective_fresh_and_same_instrument():
    future_schedule = replace(schedule(), known_ns=11)
    assert (
        solve(position(), tiers=future_schedule).reason
        == "schedule_not_known_or_not_effective"
    )
    assert (
        solve(position(), tiers=replace(schedule(), valid_until_ns=10)).status
        == "unsupported"
    )
    future_mark = replace(mark(), known_ns=11)
    assert solve(position(), current=future_mark).status == "missing_mark"
    assert solve(position(), current=mark(time=0), cutoff=20).status == "stale_mark"
    with pytest.raises(ValueError, match="instrument"):
        solve(position(), current=mark(instrument=replace(INSTRUMENT, quote="USD")))


def reported(member, size, price, mode="isolated", observed=10, known=10, unit="base"):
    return ReportedPosition(
        member,
        "long",
        observed,
        known,
        None if size is None else F(size),
        None if price is None else F(price),
        mode,
        unit,
    )


def test_reported_inventory_disjoint_known_mass_null_zero_incomplete_and_cross():
    members = frozenset((letter, "long") for letter in "abcdefghij")
    cohort = Cohort(
        "authored cohort", INSTRUMENT, members, "synthetic source", "authored fixture"
    )
    states = [
        reported("a", "1", "90"),
        reported("b", "2", None),
        reported("c", "3", "0"),
        reported("d", "4", "150", "cross"),
        reported("e", "5", "100", "cross"),
        reported("f", None, "100"),
        reported("g", "6", "90", observed=0),
        reported("i", "7", "100", unit="contracts"),
        reported("j", "0", None),
        reported("a", "99", "95", known=30),
        reported("a", "8", "80", observed=5, known=15),
    ]
    result = reported_snapshot(
        cohort,
        states,
        cutoff_ns=20,
        max_age_ns=10,
        grid=PriceTimeGrid(F(0), F(1), 110, 0, 10),
    )
    long = result["sides"]["long"]
    assert long["eligible_known_base"] == "15"
    assert long["known_threshold_base"] == "10"
    assert long["threshold_coverage"] == "2/3"
    assert long["status"] == "incomplete_cohort"
    assert long["partition_base"] == {
        "located_isolated": "1",
        "located_cross": "5",
        "located_portfolio": "0",
        "out_of_grid": "4",
        "null_threshold": "2",
        "zero_threshold": "3",
    }
    assert sum(map(F, long["partition_base"].values())) == 15
    assert long["excluded_last_reported_stale_base"] == "6"
    assert long["counts"]["missing_state"] == "1"
    assert long["counts"]["missing_size"] == "1"
    assert long["counts"]["zero_position"] == "1"
    assert result["marketwide_quantity"] is None
    assert "members" not in result
    assert {cell["margin_mode"] for cell in long["bins"]} == {"isolated", "cross"}


def test_reported_price_is_never_replaced_by_hypothetical_root_and_unknown_is_not_zero():
    cohort = Cohort(
        "cohort", INSTRUMENT, frozenset((("a", "long"),)), "source", "fixture"
    )
    value = reported_snapshot(
        cohort, (reported("a", "1", "42"),), cutoff_ns=10, max_age_ns=0, grid=GRID
    )
    assert value["sides"]["long"]["bins"][0]["price_low"] == "42"
    unknown = reported_snapshot(cohort, (), cutoff_ns=10, max_age_ns=0, grid=GRID)
    assert unknown["sides"]["long"]["threshold_coverage"] is None
    assert unknown["sides"]["long"]["counts"]["missing_state"] == "1"
    assert unknown["sides"]["long"]["status"] == "incomplete_cohort"
    with pytest.raises(ValueError, match="ambiguous"):
        reported_snapshot(
            cohort,
            (reported("a", "1", "42"), reported("a", "2", "42")),
            cutoff_ns=10,
            max_age_ns=0,
            grid=GRID,
        )


def lot(
    identity,
    side="long",
    size="1",
    entry="100",
    margin="10",
    created=0,
    mode="isolated",
):
    return ScenarioLot(
        identity,
        side,
        created,
        F(size),
        None if entry is None else F(entry),
        None if margin is None else F(margin),
        F(0),
        mode,
    )


def seed():
    lots = tuple(
        lot(f"old-{side}-{index:02}", side)
        for side in ("long", "short")
        for index in range(10)
    )
    return ScenarioInventory(
        "seed",
        INSTRUMENT,
        "synthetic matched universe",
        0,
        0,
        "seed-v1",
        F(10),
        lots,
        ("Ten one-base accounts per side, entry 100 and collateral 10 each.",),
    )


def interval(**updates):
    values = dict(
        instrument=INSTRUMENT,
        population="synthetic matched universe",
        start_ns=0,
        end_ns=10,
        known_ns=10,
        oi_start_base=F(10),
        oi_end_base=F(12),
        turnover_base=F(6),
        input_vintage="same-oi-turnover-v1",
        complete=True,
    )
    values.update(updates)
    return TurnoverInterval(**values)


def alternative(name, allocation, long_count, short_count):
    entrants = tuple(
        lot(f"new-{side}-{index:02}", side, margin="5", created=10)
        for side, count in (("long", long_count), ("short", short_count))
        for index in range(count)
    )
    inventory = advance_inventory(
        seed(),
        interval(),
        allocation,
        entrants=entrants,
        scenario_id=name,
        assumptions=(
            "Entrants assumed at 100, one-base accounts with collateral 5 each.",
        ),
    )
    return hypothetical_snapshot(
        inventory,
        schedule=schedule(),
        mark=mark(),
        cutoff_ns=10,
        max_mark_age_ns=0,
        grid=GRID,
    )


def test_same_oi_and_turnover_do_not_identify_threshold_inventory_or_leverage():
    paired = alternative("paired churn", FlowAllocation(F(2), F(0)), 4, 4)
    transfers = alternative("side transfers", FlowAllocation(F(0), F(3)), 5, 3)
    for snapshot in (paired, transfers):
        assert snapshot["oi_one_side_base"] == "12"
        assert snapshot["label"].startswith("HYPOTHETICAL")
        for side in ("long", "short"):
            assert sum(map(F, snapshot["sides"][side]["partition_base"].values())) == 12
    assert paired["sides"]["long"]["within_adverse_bps_base"] == "4"
    assert transfers["sides"]["long"]["within_adverse_bps_base"] == "5"
    assert paired["sides"]["short"]["within_adverse_bps_base"] == "4"
    assert transfers["sides"]["short"]["within_adverse_bps_base"] == "3"
    assert {
        cell["price_index"]: cell["base_size"]
        for cell in paired["sides"]["long"]["bins"]
    } == {"90": "8", "95": "4"}
    ranges = alternative_ranges((paired, transfers))
    assert ranges["additive"] is False
    assert ranges["sides"]["long"]["within_adverse_bps_base"] == {
        "min": "4",
        "max": "5",
    }
    assert ranges["sides"]["short"]["within_adverse_bps_base"] == {
        "min": "3",
        "max": "4",
    }
    assert "total" not in ranges


def test_alternatives_refuse_incompatible_population_times_units_and_lanes():
    first = alternative("A", FlowAllocation(F(2), F(0)), 4, 4)
    second = alternative("B", FlowAllocation(F(0), F(3)), 5, 3)
    for field, value in (
        ("population", "different"),
        ("start_ns", "20"),
        ("input_vintage", "revised"),
        ("quantity_unit", "USD"),
        ("instrument", {"symbol": "other"}),
    ):
        with pytest.raises(ValueError, match="incompatible"):
            alternative_ranges((first, {**second, field: value}))
    with pytest.raises(ValueError, match="lanes"):
        alternative_ranges((first, {**second, "lane": "reported_cohort"}))
    with pytest.raises(ValueError, match="distinct"):
        alternative_ranges((first, first))


def test_flow_constraints_reject_missing_rolling_double_counted_and_impossible_inputs():
    for fields in (
        dict(complete=False),
        dict(oi_convention="both_sides"),
        dict(turnover_convention="both_counterparties"),
        dict(interval_kind="rolling"),
        dict(turnover_base=F(1)),
        dict(oi_end_base=F(-1)),
    ):
        with pytest.raises(ValueError):
            interval(**fields)
    with pytest.raises(ValueError, match="incompatible"):
        FlowAllocation(F(3), F(0)).resolve(interval())
    with pytest.raises(ValueError, match="pre-interval"):
        FlowAllocation(F(0), F(11)).resolve(interval(turnover_base=F(24)))
    with pytest.raises(ValueError, match="opening allocation"):
        advance_inventory(
            seed(),
            interval(),
            FlowAllocation(F(2), F(0)),
            entrants=(),
            scenario_id="bad",
            assumptions=("explicit but inconsistent",),
        )


def test_fifo_partial_close_retains_collateral_and_unknown_reservoir_exactly():
    inventory = ScenarioInventory(
        "initial",
        INSTRUMENT,
        "synthetic matched universe",
        0,
        0,
        "seed",
        F(2),
        (
            lot("a", size="2", margin="20"),
            lot("b", "short", size="2", entry=None, margin=None),
        ),
        ("Unknown initial short entry retained as reservoir.",),
    )
    flow = interval(oi_start_base=F(2), oi_end_base=F("1.5"), turnover_base=F(".5"))
    result = advance_inventory(
        inventory,
        flow,
        FlowAllocation(F(".5"), F(0)),
        entrants=(),
        scenario_id="partial",
        assumptions=("Paired closure of .5 base.",),
    )
    assert result.lots[0].size_base == F(3, 2)
    assert result.lots[0].collateral_quote == 15
    assert result.lots[1].size_base == F(3, 2)
    assert result.lots[1].entry is result.lots[1].collateral_quote is None
    snapshot = hypothetical_snapshot(
        result,
        schedule=schedule(),
        mark=mark(),
        cutoff_ns=10,
        max_mark_age_ns=0,
        grid=GRID,
    )
    assert (
        snapshot["sides"]["short"]["partition_base"]["unknown_entry_or_collateral"]
        == "3/2"
    )


def test_hypothetical_mass_partition_does_not_remove_breached_or_unknown_accounts():
    lots = (
        lot("located"),
        lot("unknown", entry=None),
        lot("cross", mode="cross"),
        lot("no-root", margin="100"),
        lot("breached", margin="0"),
        lot("out-of-grid", entry="150", margin="100"),
        lot("zero", size="0"),
        lot("short-reservoir", "short", size="6", entry=None, margin=None),
    )
    inventory = ScenarioInventory(
        "mixed",
        INSTRUMENT,
        "population",
        10,
        10,
        "v1",
        F(6),
        lots,
        ("Independent synthetic account assumptions, not estimated accounts.",),
    )
    narrow = PriceTimeGrid(F(90), F(1), 2, 0, 10)
    snapshot = hypothetical_snapshot(
        inventory,
        schedule=schedule(),
        mark=mark(),
        cutoff_ns=10,
        max_mark_age_ns=0,
        grid=narrow,
    )
    partition = snapshot["sides"]["long"]["partition_base"]
    assert {
        key: partition[key]
        for key in (
            "located",
            "unknown_entry_or_collateral",
            "unsupported_margin",
            "no_positive_root",
            "already_breached",
            "out_of_grid",
        )
    } == {
        "located": "1",
        "unknown_entry_or_collateral": "1",
        "unsupported_margin": "1",
        "no_positive_root": "1",
        "already_breached": "1",
        "out_of_grid": "1",
    }
    assert sum(map(F, partition.values())) == 6
    assert snapshot["sides"]["long"]["within_adverse_bps_base"] == "0"
    assert (
        snapshot["sides"]["long"]["lots"][-1]["threshold"]["status"] == "zero_position"
    )


def test_hypothetical_tiers_apply_per_account_not_aggregate_histogram_size():
    inventory = ScenarioInventory(
        "accounts",
        INSTRUMENT,
        "scope",
        10,
        10,
        "v1",
        F(2),
        (lot("a"), lot("b"), lot("s", "short", size="2", entry=None)),
        ("Two distinct one-base isolated long accounts.",),
    )
    snapshot = hypothetical_snapshot(
        inventory,
        schedule=two_tiers(),
        mark=mark(),
        cutoff_ns=10,
        max_mark_age_ns=0,
        grid=GRID,
    )
    assert [row["threshold"]["price"] for row in snapshot["sides"]["long"]["lots"]] == [
        "18000/199",
        "18000/199",
    ]
    assert snapshot["sides"]["long"]["bins"][0]["base_size"] == "2"


def test_unseeded_mass_and_backdated_known_inventory_are_rejected():
    with pytest.raises(ValueError, match="each side"):
        ScenarioInventory(
            "missing", INSTRUMENT, "scope", 0, 0, "v1", F(1), (), ("No seed.",)
        )
    inventory = replace(seed(), known_ns=20)
    with pytest.raises(ValueError, match="not known"):
        hypothetical_snapshot(
            inventory,
            schedule=schedule(),
            mark=mark(),
            cutoff_ns=10,
            max_mark_age_ns=0,
            grid=GRID,
        )
    with pytest.raises(ValueError, match="grid boundary"):
        hypothetical_snapshot(
            seed(),
            schedule=schedule(),
            mark=mark(),
            cutoff_ns=11,
            max_mark_age_ns=0,
            grid=GRID,
        )


def test_snapshot_never_publishes_future_mark_or_schedule_assumptions():
    for tiers, current in (
        (replace(schedule(), known_ns=11), mark()),
        (schedule(), replace(mark(), known_ns=11)),
    ):
        with pytest.raises(ValueError, match="not known"):
            hypothetical_snapshot(
                seed(),
                schedule=tiers,
                mark=current,
                cutoff_ns=10,
                max_mark_age_ns=0,
                grid=GRID,
            )


def test_zero_hypothetical_inventory_and_missing_mark_are_explicit_not_observed_zeros():
    zero = ScenarioInventory(
        "zero",
        INSTRUMENT,
        "scope",
        10,
        10,
        "v1",
        F(0),
        (),
        ("Explicit zero one-sided synthetic initial inventory.",),
    )
    snapshot = hypothetical_snapshot(
        zero, schedule=schedule(), mark=None, cutoff_ns=10, max_mark_age_ns=0, grid=GRID
    )
    assert snapshot["lane"] == "hypothetical"
    assert snapshot["sides"]["long"]["assumed_base"] == "0"
    assert snapshot["sides"]["long"]["bins"] == []
    missing = hypothetical_snapshot(
        seed(),
        schedule=schedule(),
        mark=None,
        cutoff_ns=10,
        max_mark_age_ns=0,
        grid=GRID,
    )
    assert missing["sides"]["long"]["partition_base"]["missing_mark"] == "10"
    assert missing["sides"]["short"]["partition_base"]["missing_mark"] == "10"


def test_native_scope_and_bin_dimensions_refuse_float_clocks_or_counts():
    with pytest.raises(ValueError, match="integers"):
        FillScope("scope", frozenset(("victim",)), 0.0, 2_000_000, 1)
    with pytest.raises(ValueError, match="integers"):
        observation_bins(
            (),
            cutoff_ns=0,
            price_role="execution",
            price_origin="0",
            price_width="1",
            price_count=2.0,
            time_origin_ns=0,
            time_step_ns=1,
        )
