"""Consumer-level isolated accounting and durable source-time regression cases."""

from dataclasses import replace
from decimal import Decimal

import pytest

from src.workstation.costs import FeeSchedule, InventoryBalance
from src.workstation.events import Control, Gap, synthetic_envelope
from src.workstation.instruments import AssetIdentity, synthetic_instrument
from src.workstation.paper import (
    PaperConfig,
    PaperEngine,
    PaperError,
    PaperFee,
    PaperOrderRequest,
    PaperStore,
    PaperRiskModel,
    PaperFundingModel,
    PaperSnapshot,
    PaperCheckpoint,
)
from src.workstation.perpetual import PaperFundingEvent
from src.workstation.precision import DERIVED_DECIMAL_POLICY
from src.workstation.quality import ClockReading, EligibilityPolicy
from src.workstation.recording import RecordedBatch
from src.workstation.replay import ReplayClock
from src.workstation.wire import to_wire, from_wire, loads
from test_workstation_paper import observation, deliver

D = Decimal
FREE = FeeSchedule(D(0), provenance="test explicit fee assumption", asof_wall_ns=1)


def instrument(kind="linear"):
    base = synthetic_instrument(
        market_type="perpetual",
        instrument_id="synthetic:perpetual:BTC-USD",
        settlement_conversion="none",
    )
    if kind == "inverse":
        return replace(
            base,
            settlement=base.base,
            inverse=True,
            quantity_unit="contracts",
            contract_multiplier=D(100),
            contract_value_currency=base.quote.asset_id,
            lot_size=D(1),
        )
    if kind == "quanto":
        return replace(
            base,
            venue="hyperliquid",
            instrument_id="hyperliquid:perpetual:BTC",
            dex_namespace="default",
            settlement=AssetIdentity("USDC", "USDC"),
            settlement_conversion="quanto_no_fx",
            contract_specification_source="https://hyperliquid.gitbook.io/hyperliquid-docs/trading/contract-specifications",
        )
    if kind == "contracts":
        return replace(
            base,
            settlement=base.quote,
            quantity_unit="contracts",
            contract_multiplier=D("0.1"),
            contract_value_currency=base.base.asset_id,
            lot_size=D(1),
        )
    return replace(base, settlement=base.quote)


def config(i, *, cash="1000", leverage="10", fee="0", funding=None, **kwargs):
    return PaperConfig(
        (InventoryBalance(i.venue, i.settlement.asset_id, D(cash)),),
        (PaperFee(i.instrument_id, replace(FREE, rate=D(fee))),),
        risk_models=(
            PaperRiskModel(
                i.instrument_id,
                D(leverage),
                D("0.005"),
                D("0.01"),
                "synthetic modeled risk, not venue tiers",
                1,
            ),
        ),
        funding_models=(
            funding
            or PaperFundingModel(
                i.instrument_id, "none", "explicit synthetic no funding", 1
            ),
        ),
        policy=EligibilityPolicy(max_age_ns=10_000),
        **kwargs,
    )


def setup(
    tmp_path, kind="linear", *, cfg=None, asks=(("100", "10"),), bids=(("99", "10"),)
):
    i = instrument(kind)
    stream, book, batch = observation(i, asks=asks, bids=bids)
    store = PaperStore(tmp_path / "perpetual.sqlite")
    engine = PaperEngine((stream,), store, "synthetic:perpetual")
    at = deliver(engine, book, batch)
    engine.configure(cfg or config(i), now=at, delivery_index=1)
    return store, engine, stream, book, at


def submit(engine, i, at, quantity="1", side="buy", **kwargs):
    return engine.submit(
        PaperOrderRequest(i.instrument_id, side, D(quantity), **kwargs),
        now=at,
        delivery_index=engine.snapshot(at).delivery_index,
    )


def position(engine, at):
    return engine.snapshot(at).perpetual_positions[0]


def free(engine, at):
    return engine.snapshot(at).balances[0].available


def move(
    engine,
    i,
    *,
    mono=200,
    delivery=2,
    bid="109",
    ask="110",
    bid_size="10",
    ask_size="10",
):
    _, book, batch = observation(
        i,
        mono=mono,
        delivery=delivery,
        bids=((bid, bid_size),),
        asks=((ask, ask_size),),
    )
    return deliver(engine, book, batch)


@pytest.mark.parametrize(
    "kind,quantity,margin",
    [
        ("linear", "2", "20"),
        ("contracts", "20", "20"),
        ("quanto", "2", "20"),
        ("inverse", "2", "0.2"),
    ],
)
def test_native_open_close_settlement_and_no_spot_inventory(
    tmp_path, kind, quantity, margin
):
    store, engine, stream, _, at = setup(tmp_path, kind, asks=(("100", "100"),))
    i = stream.instrument
    order = submit(engine, i, at, quantity)
    assert order.status == "filled"
    p = position(engine, at)
    assert p.quantity == D(quantity) and p.entry_price == 100
    assert p.initial_margin == p.isolated_collateral == D(margin)
    assert free(engine, at) == 1000 - D(margin)
    assert not engine.snapshot(at).positions
    assert engine.snapshot(at).fills[0].quantity == D(quantity)
    assert engine.snapshot(at).fills[0].fee_asset_id == i.settlement.asset_id
    at = move(engine, i, bid="125", ask="126", bid_size="100")
    submit(engine, i, at, quantity, "sell", reduce_only=True)
    p = position(engine, at)
    expected = D("0.4") if kind == "inverse" else D("50")
    assert p.quantity == p.initial_margin == p.isolated_collateral == 0
    assert p.realized_pnl == expected
    assert free(engine, at) == 1000 + expected
    store.close()


@pytest.mark.parametrize("kind", ["linear", "inverse", "quanto"])
def test_short_profit_and_settlement_fees(tmp_path, kind):
    i = instrument(kind)
    store, engine, _, _, at = setup(
        tmp_path,
        kind,
        cfg=config(i, fee="0.001"),
        bids=(("100", "10"),),
        asks=(("101", "10"),),
    )
    submit(engine, i, at, "2", "sell")
    at = move(engine, i, bid="79", ask="80")
    submit(engine, i, at, "2", "buy", reduce_only=True)
    p = position(engine, at)
    profit, fees = (D("0.5"), D("0.0045")) if kind == "inverse" else (D(40), D("0.36"))
    assert p.realized_pnl == profit and p.fees_paid == fees
    assert free(engine, at) == 1000 + profit - fees
    assert p.quantity == 0
    store.close()


@pytest.mark.parametrize("kind,entry", [("linear", D("125")), ("inverse", D("120"))])
def test_arithmetic_linear_harmonic_inverse_entry(tmp_path, kind, entry):
    store, engine, stream, _, at = setup(tmp_path, kind)
    submit(engine, stream.instrument, at)
    at = move(engine, stream.instrument, bid="149", ask="150")
    submit(engine, stream.instrument, at)
    assert abs(position(engine, at).entry_price - entry) < D("1e-75")
    store.close()


def test_margin_cap_lot_rounding_and_fee_reserve(tmp_path):
    i = instrument()
    store, engine, _, _, at = setup(tmp_path, cfg=config(i, cash="15", fee="0.01"))
    order = submit(engine, i, at, "2")
    assert order.status == "partial" and order.filled_quantity == D("1.363")
    assert "insufficient_free_collateral" in order.reasons
    assert free(engine, at) == D("0.007")
    assert position(engine, at).isolated_collateral == D("13.63")
    assert position(engine, at).fees_paid == D("1.363")
    store.close()


def test_partial_close_reversal_and_reduce_only(tmp_path):
    store, engine, stream, _, at = setup(tmp_path)
    i = stream.instrument
    submit(engine, i, at, "2")
    assert submit(engine, i, at, "1", reduce_only=True).filled_quantity == 0
    submit(engine, i, at, "0.5", "sell", reduce_only=True)
    p = position(engine, at)
    assert p.quantity == D("1.5") and p.initial_margin == 15
    assert p.realized_pnl == D("-0.5")
    submit(engine, i, at, "2", "sell")
    p = position(engine, at)
    assert p.quantity == D("-0.5") and p.entry_price == 99
    assert p.realized_pnl == -2
    assert p.initial_margin == D("4.95")
    closed = submit(engine, i, at, "3", "buy", reduce_only=True)
    assert closed.filled_quantity == D("0.5")
    assert position(engine, at).quantity == 0
    assert free(engine, at) == D("997.5")
    store.close()


@pytest.mark.parametrize(
    "side,rate,expected",
    [("buy", "0.01", "1"), ("sell", "0.01", "-1.01"), ("buy", "-0.01", "-1")],
)
def test_periodic_funding_direction_timing_and_checkpoint_idempotency(
    tmp_path, side, rate, expected
):
    i = instrument()
    _, _, batch = observation(i)
    wall = batch.events[0].receive_wall_ns
    funding = PaperFundingModel(
        i.instrument_id,
        "periodic",
        "explicit test funding",
        1,
        D(rate),
        100,
        wall + 100,
    )
    store, engine, stream, book, at = setup(
        tmp_path,
        cfg=config(i, funding=funding),
        bids=(("100", "10"),),
        asks=(("101", "10"),),
    )
    submit(engine, i, at, side=side)
    before = position(engine, at).isolated_collateral
    engine.advance_time(replace(at, mono_ns=199, wall_ns=wall + 99))
    assert not engine.snapshot(at).funding_payments
    end = replace(at, mono_ns=200, wall_ns=wall + 100)
    engine.advance_time(end)
    payment = engine.snapshot(end).funding_payments[0]
    assert payment.amount == D(expected)
    assert position(engine, end).isolated_collateral == before - D(expected)
    saved = engine.checkpoint()
    reopened = PaperEngine(
        (stream,), store, engine.source_id, run_id=engine.snapshot(end).run.run_id
    )
    reopened.restore(saved)
    reopened.advance_time(end)
    assert reopened.snapshot(end) == engine.snapshot(end)
    replay = PaperEngine(
        (stream,), store, engine.source_id, run_id=engine.snapshot(end).run.run_id
    )
    _, _, initial = observation(i, bids=(("100", "10"),), asks=(("101", "10"),))
    deliver(replay, book, initial)
    replay.advance_time(end)
    assert replay.snapshot(end) == engine.snapshot(end)
    store.close()


@pytest.mark.parametrize("peer_wall", (102, 1000))
def test_peer_wall_time_cannot_repeat_or_skip_funding_after_reopen(tmp_path, peer_wall):
    i = instrument()
    model = PaperFundingModel(
        i.instrument_id,
        "events",
        "explicit receive-clock regression",
        1,
        events=(
            PaperFundingEvent(110, D(".001")),
            PaperFundingEvent(130, D(".001")),
        ),
    )
    store, engine, stream, book, at = setup(
        tmp_path, cfg=config(i, fee=".001", funding=model)
    )
    try:
        peer_i = replace(
            i, instrument_id="synthetic:perpetual:ETH-USD", native_symbol="ETH-USD"
        )
        peer, _, _ = observation(peer_i)
        peer = replace(
            peer, stream_id="peer-trades", key=replace(peer.key, channel="trades")
        )
        engine.replace_streams((stream, peer), books=(book,), now=at)
        _, _, initial = observation(i, asks=(("100", "10"),), bids=(("99", "10"),))
        clock = ReplayClock()
        clock.advance(initial.events[0])
        assert at == ClockReading(at.clock_id, 100, 100)
        assert submit(engine, i, at).filled_quantity == 1
        tick = synthetic_envelope(
            peer_i,
            Control("heartbeat"),
            key=peer.key,
            stream_id=peer.stream_id,
            ordinal=2,
            mono_ns=120,
            receive_wall_ns=peer_wall,
        )
        second = RecordedBatch(2, (tick,))
        clock.advance(tick)
        engine.on_batch(second, (book,), clock)
        now = clock.reading
        assert now is not None
        paid = engine.snapshot(now).funding_payments
        assert len(paid) == 1 and paid[0].amount == D(".099")
        assert paid[0].at == ClockReading(at.clock_id, 110, 110)
        assert (
            submit(engine, i, now, side="sell", reduce_only=True).filled_quantity == 1
        )
        assert position(engine, now).quantity == 0
        assert free(engine, now) == D("998.702")
        assert submit(engine, i, now).filled_quantity == 1
        reopened = engine.snapshot(now)
        assert reopened.funding_payments == paid
        assert len(reopened.fills) == 3
        assert position(engine, now).quantity == 1
        assert position(engine, now).fees_paid == D(".299")
        assert position(engine, now).funding_paid == D(".099")
        assert position(engine, now).realized_pnl == D("-1")
        assert position(engine, now).isolated_collateral == D("10")
        assert free(engine, now) == D("988.602")

        # Restore at the reopen boundary, then cross a genuinely future event:
        # a peer's ahead wall must not move the cursor past the unpaid schedule.
        saved = engine.checkpoint()
        resumed = PaperEngine(
            (stream, peer), store, engine.source_id, run_id=reopened.run.run_id
        )
        resumed.restore(saved)
        resumed.advance_time(now)
        assert resumed.snapshot(now) == reopened
        future_tick = replace(
            tick, ingest_ordinal=3, receive_mono_ns=130, receive_wall_ns=peer_wall + 10
        )
        third = RecordedBatch(3, (future_tick,))
        clock.advance(future_tick)
        for observer in (engine, resumed):
            observer.on_batch(third, (book,), clock)
        end = clock.reading
        assert end is not None
        complete = engine.snapshot(end)
        assert [p.at.wall_ns for p in complete.funding_payments] == [110, 130]
        assert [p.amount for p in complete.funding_payments] == [D(".099"), D(".099")]
        assert len(complete.fills) == 3 and not complete.liquidations
        assert position(engine, end).fees_paid == D(".299")
        assert position(engine, end).funding_paid == D(".198")
        assert position(engine, end).isolated_collateral == D("9.901")
        assert free(engine, end) == D("988.602")
        assert resumed.snapshot(end) == complete
        archived = store.archived_snapshot(reopened.run.run_id)
        engine.reset()
        clock.reset()
        for batch in (initial, second, third):
            clock.advance(batch.events[0])
            engine.on_batch(batch, (book,), clock)
        assert engine.snapshot(end) == complete
        engine.advance_time(end)
        assert engine.snapshot(end) == complete
        assert store.archived_snapshot(reopened.run.run_id) == archived
    finally:
        store.close()


def test_dated_inverse_funding_and_unresolved_mark_are_not_zero_payments(tmp_path):
    i = instrument("inverse")
    _, _, batch = observation(i)
    wall = batch.events[0].receive_wall_ns
    model = PaperFundingModel(
        i.instrument_id,
        "events",
        "dated synthetic funding",
        1,
        events=(
            PaperFundingEvent(wall + 100, D("0.01")),
            PaperFundingEvent(wall + 20_000, D("0.02")),
        ),
    )
    store, engine, _, _, at = setup(
        tmp_path,
        "inverse",
        cfg=config(i, funding=model),
        bids=(("100", "10"),),
        asks=(("101", "10"),),
    )
    submit(engine, i, at)
    end = replace(at, mono_ns=200, wall_ns=wall + 100)
    engine.advance_time(end)
    assert engine.snapshot(end).funding_payments[0].amount == D("0.01")
    end = replace(at, mono_ns=20_100, wall_ns=wall + 20_000)
    engine.advance_time(end)
    payment = engine.snapshot(end).funding_payments[1]
    assert payment.amount is None and payment.mark_price is None
    assert (
        "funding_mark_unavailable_payment_unresolved" in position(engine, end).reasons
    )
    store.close()


def test_funding_boundary_precedes_same_time_new_order(tmp_path):
    i = instrument()
    _, _, batch = observation(i)
    wall = batch.events[0].receive_wall_ns
    model = PaperFundingModel(
        i.instrument_id, "periodic", "boundary test", 1, D("0.01"), 100, wall + 100
    )
    store, engine, _, _, at = setup(
        tmp_path, cfg=config(i, funding=model, order_latency_ns=100)
    )
    submit(engine, i, at)
    end = replace(at, mono_ns=200, wall_ns=wall + 100)
    engine.advance_time(end)
    assert position(engine, end).quantity == 1
    assert not engine.snapshot(end).funding_payments
    engine.advance_time(replace(end, mono_ns=300, wall_ns=wall + 200))
    assert len(engine.snapshot(end).funding_payments) == 1
    store.close()


@pytest.mark.parametrize("bid_size", ["1", "2"])
@pytest.mark.parametrize("arrival_tie", [False, True])
def test_delayed_boundary_book_funds_held_quantity_before_liquidation(
    tmp_path, bid_size, arrival_tie
):
    i = instrument()
    model = PaperFundingModel(
        i.instrument_id,
        "events",
        "delayed boundary model",
        1,
        events=(PaperFundingEvent(250, D(".01")),),
    )
    store, engine, stream, initial_book, at = setup(
        tmp_path,
        cfg=config(i, funding=model, feed_latency_ns=50, order_latency_ns=50),
    )
    submit(engine, i, at, "2")
    opened = ClockReading(at.clock_id, 150, 150)
    engine.advance_time(opened)
    assert position(engine, opened).quantity == 2
    observed = move(engine, i, mono=200, bid="80", ask="81", bid_size=bid_size)
    if arrival_tie:
        submit(engine, i, observed, "2", "sell", reduce_only=True)
    before = engine.checkpoint()
    boundary = ClockReading(at.clock_id, 250, 250)
    engine.advance_time(boundary)
    expected = engine.snapshot(boundary)
    assert len(expected.funding_payments) == len(expected.liquidations) == 1
    payment = expected.funding_payments[0]
    assert payment.quantity == 2 and payment.mark_price == 80
    assert payment.amount == D("1.6")
    liquidation = expected.liquidations[0]
    assert liquidation.filled_quantity == D(bid_size)
    p = expected.perpetual_positions[0]
    assert p.quantity == 2 - D(bid_size)
    if bid_size == "1":
        assert p.isolated_collateral == D("-2.4")
        assert p.shortfall == D("22.4") and p.debt == 0
    else:
        assert p.debt == D("23.2") and p.isolated_collateral == 0
    assert free(engine, boundary) == 980
    if arrival_tie:
        assert expected.orders[-1].filled_quantity == 0
    engine.advance_time(boundary)
    assert engine.snapshot(boundary) == expected
    # Both sides of the boundary checkpoint retain exactly-once accounting.
    for saved in (before, engine.checkpoint()):
        resumed = PaperEngine(
            (stream,), store, engine.source_id, run_id=expected.run.run_id
        )
        resumed.restore(saved)
        resumed.advance_time(boundary)
        assert resumed.snapshot(boundary) == expected
    replay = PaperEngine((stream,), store, engine.source_id, run_id=expected.run.run_id)
    _, _, initial = observation(i)
    deliver(replay, initial_book, initial)
    move(replay, i, mono=200, bid="80", ask="81", bid_size=bid_size)
    replay.advance_time(boundary)
    assert replay.snapshot(boundary) == expected
    archived = store.archived_snapshot(expected.run.run_id)
    assert archived is not None
    assert "archived_not_live_projection" in archived.reasons
    assert archived.balances == expected.balances
    assert archived.perpetual_positions == expected.perpetual_positions
    assert archived.funding_payments == expected.funding_payments
    assert archived.liquidations == expected.liquidations
    store.close()


def test_partial_liquidation_retries_on_funding_and_new_native_liquidity(tmp_path):
    i = instrument()
    model = PaperFundingModel(
        i.instrument_id,
        "events",
        "residual funding model",
        1,
        events=(PaperFundingEvent(300, D(".01")),),
    )
    store, engine, _, _, at = setup(tmp_path, cfg=config(i, funding=model))
    submit(engine, i, at, "2")
    at = move(engine, i, mono=200, bid="80", ask="81", bid_size="1")
    assert len(engine.snapshot(at).liquidations) == 1
    boundary = ClockReading(at.clock_id, 300, 300)
    engine.advance_time(boundary)
    funded = engine.snapshot(boundary)
    assert funded.funding_payments[0].quantity == 1
    assert funded.funding_payments[0].amount == D(".8")
    assert len(funded.liquidations) == 2
    assert funded.liquidations[-1].filled_quantity == 0
    assert funded.liquidations[-1].reasons == ("no_unreserved_depth",)
    assert position(engine, boundary).isolated_collateral == D("-1.6")
    engine.advance_time(boundary)
    assert engine.snapshot(boundary) == funded
    at = move(engine, i, mono=400, delivery=3, bid="80", ask="81", bid_size="2")
    closed = engine.snapshot(at)
    assert len(closed.liquidations) == 3
    assert closed.liquidations[-1].filled_quantity == 1
    assert closed.perpetual_positions[0].debt == D("22.4")
    assert closed.perpetual_positions[0].quantity == 0
    assert free(engine, at) == 980
    store.close()


def test_protective_liquidation_partial_consumed_depth_residual_and_debt(tmp_path):
    store, engine, stream, _, at = setup(tmp_path)
    i = stream.instrument
    submit(engine, i, at, "2")
    at = move(engine, i, bid="80", ask="81", bid_size="1")
    snap = engine.snapshot(at)
    assert len(snap.liquidations) == 1
    assert sum(x.filled_quantity for x in snap.liquidations) == 1
    p = position(engine, at)
    assert p.quantity == 1 and p.liquidating
    assert p.isolated_collateral == D("-0.8")
    assert p.shortfall == D("20.8")
    count = len(snap.liquidations)
    engine.advance_time(at)
    assert len(engine.snapshot(at).liquidations) == count
    saved = engine.checkpoint()
    resumed = PaperEngine((stream,), store, engine.source_id, run_id=snap.run.run_id)
    resumed.restore(saved)
    resumed.advance_time(at)
    assert resumed.snapshot(at) == engine.snapshot(at)
    # A new observation of identical native depth is not replenishment.
    same = move(engine, i, mono=201, delivery=3, bid="80", ask="81", bid_size="1")
    assert len(engine.snapshot(same).liquidations) == count
    at = same
    assert submit(engine, i, at).filled_quantity == 0
    at = move(engine, i, mono=300, delivery=4, bid="79", ask="80", bid_size="1")
    p = position(engine, at)
    assert p.quantity == 0 and p.debt == D("22.59")
    assert p.liquidation_fees_paid == D("1.59")
    assert (
        free(engine, at) == 980
    )  # Isolated losses never raid remaining free collateral.
    assert submit(engine, i, at).filled_quantity == 0
    store.close()


def test_funding_breach_without_eligible_depth_retains_exposure(tmp_path):
    i = instrument()
    _, _, batch = observation(i)
    wall = batch.events[0].receive_wall_ns
    model = PaperFundingModel(
        i.instrument_id,
        "events",
        "stress funding",
        1,
        events=(PaperFundingEvent(wall + 100, D("0.2")),),
    )
    store, engine, stream, book, at = setup(
        tmp_path, cfg=config(i, funding=model), asks=(("100", "11"),)
    )
    submit(engine, i, at)
    # Consume all bids with a real close, then reopen using remaining asks.
    submit(engine, i, at, "10", "sell")
    submit(engine, i, at, "10", "buy")
    end = replace(at, mono_ns=200, wall_ns=wall + 100)
    engine.advance_time(end)
    p = position(engine, end)
    assert p.quantity == 1 and p.liquidating
    assert p.isolated_collateral < 0
    assert engine.snapshot(end).liquidations[-1].filled_quantity == 0
    assert "no_unreserved_depth" in engine.snapshot(end).liquidations[-1].reasons
    store.close()


def test_feed_delay_prevents_future_book_from_filling_arrival(tmp_path):
    i = instrument()
    store, engine, _, _, at = setup(
        tmp_path, cfg=config(i, feed_latency_ns=200, order_latency_ns=100)
    )
    submit(engine, i, at)
    at = move(engine, i, mono=200, bid="109", ask="110")
    assert engine.snapshot(at).orders[0].filled_quantity == 0
    assert not engine.snapshot(at).perpetual_positions
    store.close()


def test_unknown_risk_funding_settlement_and_future_assumptions_fail_closed(tmp_path):
    i = instrument()
    variants = [
        (replace(config(i), risk_models=()), "missing_perpetual_risk_model"),
        (replace(config(i), funding_models=()), "missing_explicit_funding_model"),
        (
            replace(
                config(i),
                risk_models=(replace(config(i).risk_models[0], asof_wall_ns=10**30),),
            ),
            "model_date_in_future",
        ),
    ]
    for index, (cfg, reason) in enumerate(variants):
        root = tmp_path / str(index)
        root.mkdir()
        store, engine, _, _, at = setup(root, cfg=cfg)
        with pytest.raises(PaperError, match=reason):
            submit(engine, i, at)
        assert not engine.snapshot(at).orders
        store.close()


def test_unsupported_quanto_and_builder_contracts_are_not_fx(tmp_path):
    from src.workstation.perpetual import economics_reason

    i = instrument("quanto")
    assert economics_reason(i) is None
    assert economics_reason(replace(i, venue="unknown"))
    assert economics_reason(replace(i, dex_namespace="builder"))
    assert economics_reason(replace(i, contract_specification_source=None))
    assert economics_reason(replace(i, settlement_conversion="unknown"))


def test_strict_legacy_shapes_and_captured_descriptor_preservation(tmp_path):
    from test_workstation_paper import setup as spot_setup

    store, engine, stream, _, at = spot_setup(tmp_path)
    submit(engine, stream.instrument, at)
    snapshot = engine.snapshot(at)
    wire = to_wire(snapshot)
    wire.pop("perpetual_positions")
    wire.pop("funding_payments")
    wire.pop("liquidations")
    wire["run"]["config"].pop("risk_models")
    wire["run"]["config"].pop("funding_models")
    for order in wire["orders"]:
        order["request"].pop("reduce_only")
    decoded = from_wire(wire, PaperSnapshot, decimal_policy=DERIVED_DECIMAL_POLICY)
    assert decoded == snapshot
    assert decoded.run.instruments == snapshot.run.instruments
    bad = dict(wire, perpetual_positions=[])
    with pytest.raises(ValueError, match="missing/unknown"):
        from_wire(bad, PaperSnapshot)
    bad = dict(wire, arbitrary=[])
    with pytest.raises(ValueError, match="missing/unknown"):
        from_wire(bad, PaperSnapshot)
    checkpoint = to_wire(
        loads(
            engine.checkpoint(), PaperCheckpoint, decimal_policy=DERIVED_DECIMAL_POLICY
        ),
        decimal_policy=DERIVED_DECIMAL_POLICY,
    )
    for name in (
        "perpetual_positions",
        "funding_payments",
        "funding_cursors",
        "liquidations",
        "frozen_reason",
    ):
        checkpoint.pop(name)
    restored = from_wire(
        checkpoint, PaperCheckpoint, decimal_policy=DERIVED_DECIMAL_POLICY
    )
    assert not restored.perpetual_positions
    store.close()


def test_reopened_archive_and_new_run_do_not_adopt_old_margin(tmp_path):
    store, engine, stream, _, at = setup(tmp_path)
    submit(engine, stream.instrument, at, "2")
    snap = engine.snapshot(at)
    old_run = snap.run.run_id
    state = engine.checkpoint()
    store.close()
    store = PaperStore(tmp_path / "perpetual.sqlite")
    archived = store.archived_snapshot(old_run)
    assert archived.perpetual_positions == snap.perpetual_positions
    assert archived.run.config.risk_models == snap.run.config.risk_models
    resumed = PaperEngine((stream,), store, engine.source_id, run_id=old_run)
    resumed.restore(state)
    assert resumed.snapshot(at) == snap
    new_id = resumed.configure(
        config(stream.instrument, cash="500"), now=at, delivery_index=1
    )
    fresh = resumed.snapshot(at)
    assert new_id != old_run and fresh.run.parent_run_id == old_run
    assert not fresh.perpetual_positions and free(resumed, at) == 500
    assert (
        store.archived_snapshot(old_run).perpetual_positions == snap.perpetual_positions
    )
    store.close()


def test_native_minimum_atomicity_and_failed_candidate_does_not_consume_depth(tmp_path):
    from src.workstation.instruments import OrderConstraints

    i = instrument()
    i = replace(
        i,
        constraints=OrderConstraints(
            min_notional=D("150"), min_notional_currency=i.quote.asset_id
        ),
    )
    stream, book, batch = observation(i, asks=(("100", "1"),), bids=(("99", "1"),))
    store = PaperStore(tmp_path / "bounded.sqlite")
    engine = PaperEngine((stream,), store, "synthetic:minimum")
    at = deliver(engine, book, batch)
    engine.configure(config(i), now=at, delivery_index=1)
    order = submit(engine, i, at, "2")
    assert order.filled_quantity == 0 and "below_order_minimum" in order.reasons
    assert free(engine, at) == 1000 and not engine.snapshot(at).perpetual_positions
    assert not loads(
        engine.checkpoint(), PaperCheckpoint, decimal_policy=DERIVED_DECIMAL_POLICY
    ).reservations
    store.close()


@pytest.mark.parametrize(
    "rate,remaining_collateral,released",
    [("0.01", "9.01", "19.01"), ("-0.01", "10.99", "20.99")],
)
def test_partial_close_releases_proportional_funded_collateral(
    tmp_path, rate, remaining_collateral, released
):
    i = instrument()
    model = PaperFundingModel(
        i.instrument_id,
        "events",
        "funded close model",
        1,
        events=(PaperFundingEvent(200, D(rate)),),
    )
    store, engine, _, _, at = setup(tmp_path, cfg=config(i, funding=model))
    submit(engine, i, at, "2")
    engine.advance_time(ClockReading(at.clock_id, 200, 200))
    at = move(engine, i, mono=300, bid="110", ask="111")
    before = free(engine, at)
    submit(engine, i, at, "1", "sell", reduce_only=True)
    p = position(engine, at)
    assert p.quantity == 1 and p.initial_margin == 10
    assert p.isolated_collateral == D(remaining_collateral)
    assert free(engine, at) - before == D(released)
    store.close()


def test_documented_parent_smoke_exact_funding_fees_and_close(tmp_path):
    i = instrument()
    model = PaperFundingModel(
        i.instrument_id,
        "events",
        "explicit parent smoke funding",
        1,
        events=(PaperFundingEvent(200, D(".001")),),
    )
    store, engine, _, _, at = setup(tmp_path, cfg=config(i, fee=".001", funding=model))
    submit(engine, i, at, "2")
    engine.advance_time(ClockReading(at.clock_id, 200, 200))
    assert engine.snapshot(at).funding_payments[0].amount == D(".198")
    at = move(engine, i, mono=300, bid="110", ask="111")
    submit(engine, i, at, "2", "sell", reduce_only=True)
    assert free(engine, at) == D("1019.382")
    store.close()


def test_periodic_catchup_preflight_is_bounded_and_atomic(tmp_path):
    i = instrument()
    model = PaperFundingModel(
        i.instrument_id, "periodic", "small interval stress model", 1, D(".001"), 1, 101
    )
    store, engine, _, _, at = setup(tmp_path, cfg=config(i, funding=model))
    submit(engine, i, at)
    before = engine.checkpoint()
    with pytest.raises(PaperError, match="funding_catchup_limit"):
        engine.advance_time(ClockReading(at.clock_id, 10**18, 10**18))
    assert engine.checkpoint() == before
    assert not engine.snapshot(at).funding_payments
    revision = engine.snapshot(at).run.revision
    with pytest.raises(PaperError, match="funding_catchup_limit"):
        submit(
            engine,
            i,
            ClockReading(at.clock_id, 10**18, 10**18),
            side="sell",
            reduce_only=True,
        )
    assert engine.snapshot(at).run.revision == revision
    store.close()


@pytest.mark.parametrize("mode", ("none", "events"))
def test_full_funding_history_allows_exhausted_or_disabled_schedule(
    tmp_path, monkeypatch, mode
):
    from src.workstation import paper

    i = instrument()
    _, _, batch = observation(i)
    wall = batch.events[0].receive_wall_ns
    model = PaperFundingModel(
        i.instrument_id,
        mode,
        "explicit bounded funding schedule",
        1,
        events=(PaperFundingEvent(wall + 100, D(".001")),) if mode == "events" else (),
    )
    monkeypatch.setattr(paper, "MAX_PERPETUAL_RECORDS", 1 if mode == "events" else 0)
    store, engine, _, _, at = setup(tmp_path, cfg=config(i, funding=model))
    assert submit(engine, i, at).filled_quantity == 1
    end = replace(at, mono_ns=at.mono_ns + 100, wall_ns=wall + 100)
    engine.advance_time(end)
    paid = engine.snapshot(end).funding_payments
    assert len(paid) == (1 if mode == "events" else 0)
    if paid:
        assert paid[0].amount == D(".099")
    # At the exact final boundary, increasing, closing and reopening exposure
    # still produce complete recorded fills without needing any funding record.
    assert submit(engine, i, end).filled_quantity == 1
    assert position(engine, end).quantity == 2
    assert submit(engine, i, end, "2", "sell", reduce_only=True).filled_quantity == 2
    assert submit(engine, i, end, side="sell").filled_quantity == 1
    later = replace(end, mono_ns=end.mono_ns + 100, wall_ns=end.wall_ns + 100)
    engine.advance_time(later)
    snapshot = engine.snapshot(later)
    assert snapshot.funding_payments == paid
    assert position(engine, later).quantity == -1
    assert len(snapshot.fills) == 4
    assert free(engine, later) == D("988.1") - (D(".099") if paid else 0)
    assert store.archived_snapshot(snapshot.run.run_id).funding_payments == paid
    store.close()


@pytest.mark.parametrize("mode", ("periodic", "events"))
def test_full_funding_history_retains_paid_prefix_before_next_payment(
    tmp_path, monkeypatch, mode
):
    from src.workstation import paper

    i = instrument()
    _, _, batch = observation(i)
    wall = batch.events[0].receive_wall_ns
    model = (
        PaperFundingModel(
            i.instrument_id,
            mode,
            "bounded periodic funding",
            1,
            D(".001"),
            100,
            wall + 100,
        )
        if mode == "periodic"
        else PaperFundingModel(
            i.instrument_id,
            mode,
            "bounded dated funding",
            1,
            events=(
                PaperFundingEvent(wall + 100, D(".001")),
                PaperFundingEvent(wall + 200, D(".001")),
            ),
        )
    )
    monkeypatch.setattr(paper, "MAX_PERPETUAL_RECORDS", 1)
    store, engine, _, _, at = setup(tmp_path, cfg=config(i, funding=model))
    submit(engine, i, at)
    end = replace(at, mono_ns=at.mono_ns + 100, wall_ns=wall + 100)
    engine.advance_time(end)
    before_order = engine.snapshot(end)
    rejected = submit(engine, i, end)
    assert rejected.filled_quantity == 0
    assert "funding_record_limit" in rejected.reasons
    snapshot = engine.snapshot(end)
    assert snapshot.balances == before_order.balances
    assert snapshot.perpetual_positions == before_order.perpetual_positions
    assert snapshot.fills == before_order.fills
    assert snapshot.funding_payments == before_order.funding_payments
    assert len(snapshot.funding_payments) == 1
    checkpoint = engine.checkpoint()
    archive = store.archived_snapshot(snapshot.run.run_id)
    due = replace(end, mono_ns=end.mono_ns + 100, wall_ns=end.wall_ns + 100)
    with pytest.raises(PaperError, match="funding_catchup_limit"):
        engine.advance_time(due)
    assert engine.checkpoint() == checkpoint
    assert store.archived_snapshot(snapshot.run.run_id) == archive
    with pytest.raises(PaperError, match="funding_catchup_limit"):
        submit(engine, i, due, side="sell", reduce_only=True)
    assert engine.checkpoint() == checkpoint
    assert store.archived_snapshot(snapshot.run.run_id) == archive
    store.close()


@pytest.mark.parametrize("side,bid,ask", [("buy", "80", "81"), ("sell", "124", "125")])
def test_inverse_protective_liquidation_retains_base_settled_debt(
    tmp_path, side, bid, ask
):
    store, engine, stream, _, at = setup(
        tmp_path, "inverse", bids=(("100", "10"),), asks=(("100.01", "10"),)
    )
    i = stream.instrument
    submit(engine, i, at, "2", side)
    at = move(engine, i, bid=bid, ask=ask)
    p = position(engine, at)
    assert p.quantity == 0 and p.debt > 0
    assert p.settlement_asset_id == i.base.asset_id
    assert engine.snapshot(at).liquidations[-1].filled_quantity == 2
    assert p.liquidation_fees_paid > 0
    debt = p.debt
    engine.advance_time(at)
    assert position(engine, at).debt == debt
    store.close()


def test_real_default_hyperliquid_descriptor_uses_native_token_settlement(tmp_path):
    from test_workstation_hyperliquid import instruments

    i = next(item for item in instruments() if item.native_symbol == "BTC")
    stream, book, batch = observation(
        i, mono=200, asks=(("100", "2"),), bids=(("99", "2"),)
    )
    store = PaperStore(tmp_path / "native-hl.sqlite")
    engine = PaperEngine((stream,), store, "synthetic:documented-hl")
    at = deliver(engine, book, batch)
    engine.configure(config(i), now=at, delivery_index=1)
    assert submit(engine, i, at).filled_quantity == 1
    p = position(engine, at)
    assert i.quote.asset_id == "USDT"
    assert p.settlement_asset_id == "hyperliquid:hypercore:token:0xusdc"
    assert p.initial_margin == 10 and free(engine, at) == 990
    assert engine.snapshot(at).fills[0].fee_asset_id == p.settlement_asset_id
    store.close()


def test_legacy_nested_payloads_with_exact_baseline_resume_without_descriptor_rewrite(
    tmp_path,
):
    import json
    import sqlite3
    from test_workstation_paper import setup as spot_setup

    store, engine, stream, book, at = spot_setup(tmp_path)
    submit(engine, stream.instrument, at)
    expected = engine.snapshot(at)
    checkpoint = engine.checkpoint()
    store.close()

    additions = {
        "PaperConfig": ("risk_models", "funding_models"),
        "PaperOrderRequest": ("reduce_only",),
        "PaperSnapshot": ("perpetual_positions", "funding_payments", "liquidations"),
        "PaperCheckpoint": (
            "perpetual_positions",
            "funding_payments",
            "funding_cursors",
            "liquidations",
            "frozen_reason",
        ),
    }

    def legacy(payload):
        def visit(value):
            if isinstance(value, dict):
                for key in additions.get(value.get("$type"), ()):
                    value.pop(key)
                for child in value.values():
                    visit(child)
            elif isinstance(value, list):
                for child in value:
                    visit(child)

        value = json.loads(payload)
        visit(value)
        return json.dumps(value).encode()

    # Only nested wire fields are legacy. The separate exact run baseline remains
    # intact; this is not evidence that a historical database can invent one.
    with sqlite3.connect(tmp_path / "paper.sqlite") as db:
        for table in ("runs", "commands", "archives"):
            for rowid, payload in db.execute(
                f"SELECT rowid,payload FROM {table}"
            ).fetchall():
                db.execute(
                    f"UPDATE {table} SET payload=? WHERE rowid=?",
                    (legacy(payload), rowid),
                )
    store = PaperStore(tmp_path / "paper.sqlite")
    resumed = PaperEngine(
        (stream,), store, expected.run.source_id, run_id=expected.run.run_id
    )
    resumed.restore(legacy(checkpoint))
    assert resumed.snapshot(at) == expected
    archived = store.archived_snapshot(expected.run.run_id)
    assert archived.fills == expected.fills
    assert archived.run.instruments == expected.run.instruments
    assert not archived.perpetual_positions
    store.close()


def test_catchup_batch_is_atomic_and_freeze_requires_explicit_fresh_run(tmp_path):
    i = instrument()
    model = PaperFundingModel(
        i.instrument_id, "periodic", "bounded run", 1, D(".001"), 1, 101
    )
    store, engine, stream, _, at = setup(tmp_path, cfg=config(i, funding=model))
    submit(engine, i, at)
    previous = engine.checkpoint()
    _, current_book, batch = observation(i, mono=10**18, delivery=2)
    with pytest.raises(PaperError, match="funding_catchup_limit"):
        deliver(engine, current_book, batch)
    assert engine.checkpoint() == previous
    engine.freeze()
    assert engine.frozen_reason == "funding_catchup_limit"
    with pytest.raises(AttributeError):
        engine.frozen_reason = None
    later = ClockReading(at.clock_id, 10**18, 10**18)
    frozen = engine.snapshot(later)
    assert frozen.at == at and frozen.delivery_index == 1
    assert "paper_frozen" in frozen.reasons
    assert frozen.perpetual_positions[0].quantity == 1
    with pytest.raises(PaperError, match="funding_catchup_limit"):
        submit(engine, i, at)
    reopened = PaperEngine((stream,), store, engine.source_id, run_id=frozen.run.run_id)
    reopened.restore(engine.checkpoint())
    assert reopened.frozen_reason == "funding_catchup_limit"
    assert reopened.snapshot(later) == frozen
    with pytest.raises(PaperError, match="frozen_run_requires_current_books"):
        engine.configure(config(i), now=later, delivery_index=2)
    engine.configure(config(i), now=later, delivery_index=2, books=(current_book,))
    fresh = engine.snapshot(later)
    assert fresh.run.parent_run_id == frozen.run.run_id
    assert not fresh.reasons and not fresh.perpetual_positions
    assert engine.frozen_reason is None
    assert submit(engine, i, later).filled_quantity == 1
    store.close()


def test_perpetual_orders_share_nonreplenishing_native_depth(tmp_path):
    store, engine, stream, _, at = setup(
        tmp_path, asks=(("100", "1"),), bids=(("99", "1"),)
    )
    i = stream.instrument
    submit(engine, i, at)
    submit(engine, i, at, side="sell", reduce_only=True)
    before = free(engine, at)
    assert submit(engine, i, at).filled_quantity == 0
    at = move(engine, i, bid="99", ask="100", bid_size="1", ask_size="1")
    assert submit(engine, i, at).filled_quantity == 0
    assert free(engine, at) == before and position(engine, at).quantity == 0
    at = move(
        engine, i, mono=300, delivery=3, bid="99", ask="100", bid_size="1", ask_size="2"
    )
    assert submit(engine, i, at, "2").filled_quantity == 1
    assert position(engine, at).quantity == 1
    store.close()


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize(
    "order_type,quantity,maximum",
    [
        ("market", "101", "10000"),
        ("limit", "201", "20000"),
    ],
)
def test_parsed_okx_native_constraints_apply_to_commands_and_execution(
    tmp_path, legacy, order_type, quantity, maximum
):
    import json
    from src.workstation.adapters.okx import OKXAdapter

    payload = {
        "code": "0",
        "data": [
            {
                "instType": "SWAP",
                "instId": "BTC-USDT-SWAP",
                "instFamily": "BTC-USDT",
                "ctType": "linear",
                "ctVal": "0.01",
                "ctValCcy": "BTC",
                "settleCcy": "USDT",
                "tickSz": "0.1",
                "lotSz": "1",
                "minSz": "2",
                "maxLmtSz": "20000",
                "maxMktSz": "10000",
                "state": "live",
            }
        ],
    }
    i = (
        OKXAdapter()
        .parse_metadata(json.dumps(payload).encode(), inst_type="SWAP", fetch_wall_ns=1)
        .instruments[0]
    )
    if legacy:
        i = replace(
            i,
            metadata_version=i.metadata_version.replace("okx-v2-native-size", "okx-v1"),
            constraints=replace(
                i.constraints,
                min_base=D(".02"),
                max_limit_base=D("200"),
                max_market_base=D("100"),
            ),
        )
    original = to_wire(i)
    stream, book, batch = observation(i, asks=(("100", "1"),), bids=(("99", "1000"),))
    store = PaperStore(tmp_path / "native-okx.sqlite")
    engine = PaperEngine((stream,), store, "synthetic:parsed-okx")
    at = deliver(engine, book, batch)
    engine.configure(config(i), now=at, delivery_index=1)
    options: dict[str, str | Decimal] = {"order_type": order_type}
    if order_type == "limit":
        options["limit_price"] = D("100")
    for invalid in ("1", str(D(maximum) + 1)):
        with pytest.raises(PaperError, match="native_order_quantity_constraint"):
            submit(engine, i, at, invalid, **options)
    # The request meets minSz, but the observed partial fill does not. Neither
    # collateral nor depth may be committed under the legacy base-sized minimum.
    rejected = submit(engine, i, at, "2", **options)
    assert rejected.filled_quantity == 0
    assert "below_order_minimum" in rejected.reasons
    assert not engine.snapshot(at).perpetual_positions
    assert free(engine, at) == 1000
    at = move(
        engine,
        i,
        mono=200,
        bid="99",
        ask="100",
        bid_size="1000",
        ask_size=quantity,
    )
    filled = submit(engine, i, at, quantity, **options)
    assert filled.status == "filled" and filled.filled_quantity == D(quantity)
    p = position(engine, at)
    assert p.quantity == D(quantity)
    assert p.initial_margin == D(quantity) / 10
    assert p.settlement_asset_id == i.settlement.asset_id
    assert to_wire(p.instrument) == original
    saved = engine.checkpoint()
    resumed = PaperEngine(
        (stream,),
        store,
        engine.source_id,
        run_id=engine.snapshot(at).run.run_id,
    )
    resumed.restore(saved)
    assert resumed.snapshot(at) == engine.snapshot(at)
    assert to_wire(resumed.snapshot(at).run.instruments[0]) == original
    store.close()


def test_partial_liquidation_records_eligibility_transitions_without_clock_churn(
    tmp_path,
):
    store, engine, stream, _, at = setup(tmp_path)
    i = stream.instrument
    submit(engine, i, at, "2")
    at = move(engine, i, mono=200, bid="80", ask="81", bid_size="1")
    stale = ClockReading(at.clock_id, 10_201, 10_201)
    engine.advance_time(stale)
    unavailable = engine.snapshot(stale)
    assert len(unavailable.liquidations) == 2
    assert unavailable.liquidations[-1].filled_quantity == 0
    assert unavailable.liquidations[-1].reasons
    assert unavailable.liquidations[-1].reasons != ("no_unreserved_depth",)
    engine.advance_time(ClockReading(at.clock_id, 10_202, 10_202))
    assert engine.snapshot(stale).liquidations == unavailable.liquidations
    recovered = move(
        engine, i, mono=10_300, delivery=3, bid="80", ask="81", bid_size="1"
    )
    snap = engine.snapshot(recovered)
    assert len(snap.liquidations) == 3
    assert snap.liquidations[-1].reasons == ("no_unreserved_depth",)
    engine.advance_time(recovered)
    assert engine.snapshot(recovered).liquidations == snap.liquidations
    at = move(engine, i, mono=10_400, delivery=4, bid="80", ask="81", bid_size="2")
    assert position(engine, at).quantity == 0
    assert position(engine, at).debt == D("21.6")
    store.close()


@pytest.mark.parametrize(
    "payload",
    (
        Gap("lost_liquidation_path"),
        Control("disconnect", "lost_transport"),
        Control("reset", "replacement_book"),
        Control("source_change", "new_connection"),
    ),
)
@pytest.mark.parametrize("fresh_book", (False, True))
def test_perpetual_gap_preserves_exposure_before_missed_funding_and_risk(
    tmp_path, payload, fresh_book
):
    i = instrument()
    model = PaperFundingModel(
        i.instrument_id,
        "events",
        "explicit boundary funding",
        1,
        events=(PaperFundingEvent(150, D(".01")),),
    )
    store, engine, stream, book, at = setup(tmp_path, cfg=config(i, funding=model))
    submit(engine, i, at, "2")
    prefix = engine.snapshot(at)
    # A missing interval could have crossed liquidation and funding boundaries.
    # Even an actually supplied low replacement book cannot reconstruct that path.
    _, crash_book, batch = observation(
        i, mono=200, delivery=2, bids=(("80", "10"),), asks=(("81", "10"),)
    )
    event = replace(
        batch.events[0], payload=payload, connection_epoch=0 if fresh_book else 1
    )
    clock = ReplayClock()
    clock.observe_frontier(at)
    clock.advance(event)
    engine.on_batch(
        RecordedBatch(2, (event,)), (crash_book if fresh_book else book,), clock
    )
    later = clock.reading
    assert later is not None
    frozen = engine.snapshot(later)
    assert frozen.at == at and frozen.delivery_index == 1
    assert frozen.orders == prefix.orders and frozen.fills == prefix.fills
    assert frozen.balances == prefix.balances
    assert not frozen.funding_payments and not frozen.liquidations
    p = frozen.perpetual_positions[0]
    assert p.quantity == 2
    assert p.isolated_collateral == prefix.perpetual_positions[0].isolated_collateral
    assert p.mark_price is None and p.equity is None
    assert "observation_gap" in p.reasons
    recovered_at = move(engine, i, mono=300, delivery=3)
    assert engine.snapshot(recovered_at) == frozen
    with pytest.raises(PaperError, match="observation_gap"):
        engine.advance_time(recovered_at)
    archived = store.archived_snapshot(prefix.run.run_id)
    assert archived.fills == prefix.fills
    assert archived.perpetual_positions == frozen.perpetual_positions
    state = engine.checkpoint()
    store.close()
    reopened = PaperStore(tmp_path / "perpetual.sqlite")
    assert reopened.archived_snapshot(prefix.run.run_id) == archived
    resumed = PaperEngine(
        (stream,), reopened, engine.source_id, run_id=prefix.run.run_id
    )
    resumed.restore(state)
    assert resumed.snapshot(recovered_at) == frozen
    _, recovered_book, _ = observation(i, mono=300, delivery=3)
    resumed.configure(
        config(i, cash="500"),
        now=recovered_at,
        delivery_index=3,
        books=(recovered_book,),
        streams=(stream,),
    )
    fresh = resumed.snapshot(recovered_at)
    assert fresh.run.parent_run_id == prefix.run.run_id
    assert not fresh.perpetual_positions and not fresh.orders and not fresh.fills
    assert not fresh.funding_payments and not fresh.liquidations
    assert free(resumed, recovered_at) == 500
    assert reopened.archived_snapshot(prefix.run.run_id) == archived
    reopened.close()


def test_unrelated_native_book_loss_does_not_freeze_perpetual_funding(tmp_path):
    i = instrument()
    model = PaperFundingModel(
        i.instrument_id,
        "events",
        "explicit boundary funding",
        1,
        events=(PaperFundingEvent(150, D(".01")),),
    )
    store, engine, stream, book, at = setup(tmp_path, cfg=config(i, funding=model))
    foreign = replace(
        i, instrument_id="synthetic:perpetual:ETH-USD", native_symbol="ETH-USD"
    )
    other_stream, other_book, _ = observation(foreign)
    other_stream = replace(other_stream, stream_id="foreign-book-stream")
    engine.replace_streams((stream, other_stream), books=(book, other_book), now=at)
    submit(engine, i, at)
    assert not engine.observation_gap(
        "foreign_native_gap", affected_keys=frozenset((other_stream.key,)), at=at
    )
    later = ClockReading(at.clock_id, 150, 150)
    engine.advance_time(later)
    assert engine.frozen_reason is None
    assert len(engine.snapshot(later).funding_payments) == 1
    assert position(engine, later).quantity == 1
    store.close()


def test_departed_perpetual_observation_never_rejoins_as_repaired_history(tmp_path):
    store, engine, stream, book, at = setup(tmp_path)
    submit(engine, stream.instrument, at)
    prefix = engine.snapshot(at)
    later = ClockReading(at.clock_id, 200, 200)
    engine.replace_streams((), books=(), now=later)
    frozen = engine.snapshot(later)
    assert frozen.at == at and frozen.balances == prefix.balances
    assert frozen.perpetual_positions[0].quantity == 1
    assert "observation_gap" in frozen.reasons
    engine.replace_streams((stream,), books=(book,), now=later)
    assert engine.snapshot(later) == frozen
    assert not frozen.liquidations and not frozen.funding_payments
    store.close()


def retained_perpetual_book_after_trade_gap():
    i = instrument()
    stream, book, initial = observation(i, asks=(("100", "4"),), bids=(("99", "4"),))
    trades = replace(
        stream, stream_id="perpetual-trades", key=replace(stream.key, channel="trades")
    )
    gap = synthetic_envelope(
        i,
        Gap("missing_native_book", affected_streams=(stream.stream_id,)),
        key=trades.key,
        stream_id=trades.stream_id,
        ordinal=2,
        mono_ns=200,
        receive_wall_ns=200,
    )
    return i, (stream, trades), book, (initial, RecordedBatch(2, (gap,)))


@pytest.mark.parametrize("baseline", ("implicit", "empty"))
@pytest.mark.parametrize("restart", ("reset", "checkpoint", "reopen"))
def test_new_perpetual_run_after_trade_gap_has_no_invented_exposure(
    tmp_path, baseline, restart
):
    i, streams, retained, batches = retained_perpetual_book_after_trade_gap()
    model = PaperFundingModel(
        i.instrument_id,
        "events",
        "explicit absent-baseline funding",
        1,
        events=(
            PaperFundingEvent(300, D(".01")),
            PaperFundingEvent(400, D(".02")),
            PaperFundingEvent(500, D(".01")),
        ),
    )
    path = tmp_path / "absent-perpetual-baseline.sqlite"
    store = PaperStore(path)
    source = "synthetic:absent-perpetual-baseline"
    engine = PaperEngine(streams, store, source)
    try:
        for batch in batches:
            at = deliver(engine, retained, batch)
        options = {} if baseline == "implicit" else {"books": ()}
        run_id = engine.configure(
            config(i, fee=".001", funding=model),
            now=at,
            delivery_index=2,
            **options,
        )
        rejected = submit(engine, i, at)
        assert rejected.status == "cancelled" and rejected.filled_quantity == 0
        assert "instrument_not_observed" in rejected.reasons
        saved = engine.checkpoint()
        if restart == "checkpoint":
            engine = PaperEngine(streams, store, source, run_id=run_id)
            engine.restore(saved)
        else:
            if restart == "reopen":
                store.close()
                store = PaperStore(path)
                engine = PaperEngine(streams, store, source, run_id=run_id)
            else:
                engine.reset()
            deliver(engine, retained, batches[0])
            early = engine.snapshot(ClockReading(at.clock_id, 100, 100))
            assert not early.orders and not early.fills and not early.balances
            deliver(engine, retained, batches[1])

        end = ClockReading(at.clock_id, 300, 300)
        engine.advance_time(end)
        snap = engine.snapshot(end)
        assert snap.delivery_index == 2 and snap.at == end
        assert [(o.status, o.filled_quantity) for o in snap.orders] == [
            ("cancelled", D(0))
        ]
        assert not snap.fills and not snap.perpetual_positions
        assert not snap.funding_payments and not snap.liquidations
        assert [(b.asset_id, b.available) for b in snap.balances] == [
            (i.settlement.asset_id, D(1000))
        ]
        state = loads(
            engine.checkpoint(), PaperCheckpoint, decimal_policy=DERIVED_DECIMAL_POLICY
        )
        assert not state.books and not state.source_books and not state.delayed
        assert not state.reservations and not state.funding_cursors
        assert state.applied == 1

        # Genuine later native evidence may open exposure, but cannot retroactively
        # fill the cancelled command or charge funding for the missing interval.
        _, fresh, third = observation(
            i, mono=400, delivery=3, asks=(("101", "2"),), bids=(("100", "2"),)
        )
        opened = deliver(engine, fresh, third)
        assert submit(engine, i, opened).filled_quantity == 1
        end = ClockReading(at.clock_id, 500, 500)
        engine.advance_time(end)
        snap = engine.snapshot(end)
        assert len(snap.fills) == 1 and snap.fills[0].at == opened
        fill = snap.fills[0]
        assert fill.quantity == 1 and fill.notional_quote == 101
        assert fill.fee_amount == D(".101") and fill.book_asof == fresh.asof
        assert [(c.price, c.native_quantity) for c in fill.consumed_levels] == [
            (D(101), D(1))
        ]
        p = snap.perpetual_positions[0]
        assert (
            p.quantity == 1 and p.entry_price == 101 and p.initial_margin == D("10.1")
        )
        assert p.isolated_collateral == D("9.1") and p.funding_paid == 1
        assert p.fees_paid == D(".101") and p.realized_pnl == 0 and p.debt == 0
        assert free(engine, end) == D("989.799")
        assert [
            (f.at, f.quantity, f.mark_price, f.amount) for f in snap.funding_payments
        ] == [(end, D(1), D(100), D(1))]
        state = loads(
            engine.checkpoint(), PaperCheckpoint, decimal_policy=DERIVED_DECIMAL_POLICY
        )
        assert [
            (c.instrument_id, c.through_wall_ns) for c in state.funding_cursors
        ] == [(i.instrument_id, 500)]
        assert [
            (r.side, r.price, r.displayed, r.consumed) for r in state.reservations
        ] == [("buy", D(101), D(2), D(1))]
        engine.advance_time(end)
        assert engine.snapshot(end) == snap
    finally:
        store.close()


@pytest.mark.parametrize("restart", ("reset", "reopen"))
def test_cancelled_same_cut_commands_do_not_invent_periodic_funding(tmp_path, restart):
    i, streams, retained, batches = retained_perpetual_book_after_trade_gap()
    model = PaperFundingModel(
        i.instrument_id, "periodic", "exact command-cut funding", 1, D(".001"), 1, 201
    )
    path = tmp_path / "cancelled-command-cut.sqlite"
    store = PaperStore(path)
    source = "synthetic:cancelled-command-cut"
    engine = PaperEngine(streams, store, source)
    try:
        for batch in batches:
            at = deliver(engine, retained, batch)
        run_id = engine.configure(
            config(i, funding=model), now=at, delivery_index=2, books=()
        )
        end = ClockReading(at.clock_id, 10201, 10201)
        for command_at in (at, end):
            order = engine.submit(
                PaperOrderRequest(i.instrument_id, "buy", D(1)),
                now=command_at,
                delivery_index=2,
            )
            assert order.status == "cancelled" and order.filled_quantity == 0
            assert "instrument_not_observed" in order.reasons
        expected = engine.snapshot(end)
        assert len(expected.orders) == 2
        assert not expected.fills and not expected.perpetual_positions
        assert not expected.funding_payments and not expected.liquidations

        if restart == "reopen":
            store.close()
            store = PaperStore(path)
            engine = PaperEngine(streams, store, source, run_id=run_id)
        else:
            engine.reset()
        for batch in batches:
            deliver(engine, retained, batch)
        assert engine.snapshot(end) == expected
        assert store.archived_snapshot(run_id) == replace(
            expected, reasons=(*expected.reasons, "archived_not_live_projection")
        )

        # Later native evidence starts real exposure, with no invented charges
        # for either cancelled intention or the long empty interval.
        _, fresh, third = observation(
            i, mono=10202, delivery=3, asks=(("100", "4"),), bids=(("99", "4"),)
        )
        opened = deliver(engine, fresh, third)
        order = engine.submit(
            PaperOrderRequest(i.instrument_id, "buy", D(1)),
            now=opened,
            delivery_index=3,
        )
        assert order.filled_quantity == 1
        due = ClockReading(at.clock_id, 10203, 10203)
        engine.advance_time(due)
        continued = engine.snapshot(due)
        assert continued.orders[:2] == expected.orders
        assert len(continued.fills) == 1 and continued.fills[0].at == opened
        assert [
            (payment.at, payment.quantity, payment.amount)
            for payment in continued.funding_payments
        ] == [(due, D(1), D(".099"))]
        assert continued.perpetual_positions[0].quantity == 1
        assert continued.perpetual_positions[0].isolated_collateral == D("9.901")
        assert continued.balances[0].available == D(990)
        assert store.archived_snapshot(run_id) == replace(
            continued, reasons=(*continued.reasons, "archived_not_live_projection")
        )
    finally:
        store.close()


@pytest.mark.parametrize("delivery", (0, 1))
@pytest.mark.parametrize("baseline", ("empty", "nonmarketable"))
@pytest.mark.parametrize("continuation", ("command", "callback"))
def test_delayed_cancelled_creation_cut_has_no_periodic_exposure(
    tmp_path, delivery, baseline, continuation
):
    i = instrument()
    stream, book, initial = observation(i, mono=200)
    at = ClockReading(initial.events[0].clock_id, 200, 200)
    model = PaperFundingModel(
        i.instrument_id,
        "periodic",
        "delayed creation-cut funding",
        1,
        D(".001"),
        1,
        201,
    )
    path = tmp_path / "delayed-cancelled-cut.sqlite"
    store = PaperStore(path)
    source = "synthetic:delayed-cancelled-cut"
    engine = PaperEngine((stream,), store, source)
    try:
        if delivery:
            assert deliver(engine, book, initial) == at
        run_id = engine.configure(
            config(i, fee=".001", funding=model, order_latency_ns=50),
            now=at,
            delivery_index=delivery,
            books=() if baseline == "empty" else (book,),
        )
        request = PaperOrderRequest(
            i.instrument_id, "buy", D(1), order_type="limit", limit_price=D(99)
        )
        pending = engine.submit(request, now=at, delivery_index=delivery)
        assert pending.status == "pending" and pending.filled_quantity == 0
        arrived = ClockReading(at.clock_id, 250, 250)
        engine.advance_time(arrived)
        cancelled = engine.snapshot(arrived)
        assert cancelled.orders[0].status == "cancelled"
        assert cancelled.orders[0].filled_quantity == 0
        if baseline == "empty":
            assert "instrument_not_observed" in cancelled.orders[0].reasons
        assert not cancelled.fills and not cancelled.perpetual_positions
        assert not cancelled.funding_payments and not cancelled.liquidations
        assert [(b.asset_id, b.available) for b in cancelled.balances] == [
            (i.settlement.asset_id, D(1000))
        ]

        saved = engine.checkpoint()
        engine = PaperEngine((stream,), store, source, run_id=run_id)
        engine.restore(saved)
        assert engine.snapshot(arrived) == cancelled
        later = ClockReading(at.clock_id, 10251, 10251)
        next_delivery = delivery + 1
        if continuation == "command":
            second = engine.submit(request, now=later, delivery_index=delivery)
            assert second.status == "pending" and second.filled_quantity == 0
            end = ClockReading(at.clock_id, 10301, 10301)
            engine.advance_time(end)
        else:
            _, fresh, callback = observation(
                i, mono=later.mono_ns, delivery=next_delivery
            )
            end = deliver(engine, fresh, callback)
            next_delivery += 1
        expected = engine.snapshot(end)
        assert expected.orders[:1] == cancelled.orders
        assert all(
            order.status == "cancelled" and order.filled_quantity == 0
            for order in expected.orders
        )
        assert len(expected.orders) == (2 if continuation == "command" else 1)
        assert expected.balances == cancelled.balances
        assert not expected.fills and not expected.perpetual_positions
        assert not expected.funding_payments and not expected.liquidations
        archived = store.archived_snapshot(run_id)
        persisted = expected if continuation == "command" else cancelled
        assert archived == replace(
            persisted, reasons=(*persisted.reasons, "archived_not_live_projection")
        )

        store.close()
        store = PaperStore(path)
        engine = PaperEngine((stream,), store, source, run_id=run_id)
        if delivery:
            deliver(engine, book, initial)
        if continuation == "callback":
            deliver(engine, fresh, callback)
        engine.advance_time(end)
        assert engine.snapshot(end) == expected
        assert store.archived_snapshot(run_id) == archived

        # Only fresh native evidence and a new intention can create exposure.
        opened = move(
            engine,
            i,
            mono=end.mono_ns + 1,
            delivery=next_delivery,
            bid="100",
            ask="101",
        )
        assert submit(engine, i, opened).status == "pending"
        filled_at = ClockReading(at.clock_id, opened.mono_ns + 50, opened.wall_ns + 50)
        engine.advance_time(filled_at)
        filled = engine.snapshot(filled_at)
        assert filled.orders[:-1] == expected.orders
        assert filled.orders[-1].status == "filled"
        assert len(filled.fills) == 1 and filled.fills[0].at == filled_at
        assert filled.fills[0].notional_quote == 101
        assert filled.fills[0].fee_amount == D(".101")
        assert filled.fills[0].book_asof.receive_mono_ns == opened.mono_ns
        assert not filled.funding_payments
        due = ClockReading(at.clock_id, filled_at.mono_ns + 1, filled_at.wall_ns + 1)
        engine.advance_time(due)
        funded = engine.snapshot(due)
        assert [
            (payment.at, payment.quantity, payment.mark_price, payment.amount)
            for payment in funded.funding_payments
        ] == [(due, D(1), D(100), D(".1"))]
        p = funded.perpetual_positions[0]
        assert p.quantity == 1 and p.entry_price == 101
        assert p.initial_margin == D("10.1") and p.isolated_collateral == 10
        assert p.funding_paid == D(".1") and p.fees_paid == D(".101")
        assert p.realized_pnl == 0 and p.debt == 0
        assert free(engine, due) == D("989.799") and not funded.liquidations
        engine.advance_time(due)
        assert engine.snapshot(due) == funded
    finally:
        store.close()


@pytest.mark.parametrize("restart", ("reset", "reopen"))
@pytest.mark.parametrize("opening_quantity", ("1", "2"))
def test_delayed_close_creation_cut_bounds_periodic_funding(
    tmp_path, restart, opening_quantity
):
    i = instrument()
    stream, book, initial = observation(i, mono=200, asks=(("100", "2"),))
    at = ClockReading(initial.events[0].clock_id, 200, 200)
    model = PaperFundingModel(
        i.instrument_id, "periodic", "delayed close funding", 1, D(".001"), 1, 501
    )
    path = tmp_path / "delayed-close-cut.sqlite"
    store = PaperStore(path)
    source = "synthetic:delayed-close-cut"
    engine = PaperEngine((stream,), store, source)
    try:
        run_id = engine.configure(
            config(i, funding=model, order_latency_ns=50),
            now=at,
            delivery_index=0,
            books=(book,),
        )
        assert submit(engine, i, at, opening_quantity).status == "pending"
        opened_at = ClockReading(at.clock_id, 250, 250)
        engine.advance_time(opened_at)
        assert position(engine, opened_at).quantity == D(opening_quantity)
        assert (
            submit(engine, i, opened_at, side="sell", reduce_only=True).status
            == "pending"
        )
        closed_at = ClockReading(at.clock_id, 300, 300)
        engine.advance_time(closed_at)
        closed = engine.snapshot(closed_at)
        assert [(f.at, f.quantity, f.notional_quote) for f in closed.fills] == [
            (opened_at, D(opening_quantity), D(opening_quantity) * 100),
            (closed_at, D(1), D(99)),
        ]
        assert all(f.fee_amount == 0 and f.book_asof == book.asof for f in closed.fills)
        assert all(order.status == "filled" for order in closed.orders)
        p = closed.perpetual_positions[0]
        assert p.quantity == D(opening_quantity) - 1
        assert p.initial_margin == p.isolated_collateral == p.quantity * 10
        assert p.realized_pnl == -1 and p.funding_paid == p.fees_paid == p.debt == 0
        assert closed.balances[0].available == D(999) - p.isolated_collateral
        assert not closed.funding_payments and not closed.liquidations

        later = ClockReading(at.clock_id, 11000, 11000)
        if p.quantity:
            # A partial close cannot waive catch-up for the unit still held.
            before = engine.checkpoint()
            archived = store.archived_snapshot(run_id)
            with pytest.raises(PaperError, match="funding_catchup_limit"):
                submit(engine, i, later)
            assert engine.checkpoint() == before
            with pytest.raises(PaperError, match="funding_catchup_limit"):
                engine.advance_time(later)
            assert engine.checkpoint() == before
            assert engine.snapshot(closed_at) == closed
            assert engine.frozen_reason is None
            assert store.archived_snapshot(run_id) == archived

            if restart == "reopen":
                store.close()
                store = PaperStore(path)
                engine = PaperEngine((stream,), store, source, run_id=run_id)
            else:
                engine.reset()
            engine.advance_time(opened_at)
            staged = engine.snapshot(opened_at)
            assert staged.perpetual_positions[0].quantity == D(opening_quantity)
            assert staged.fills == closed.fills[:1]
            assert [order.status for order in staged.orders] == ["filled", "pending"]
            assert staged.orders[-1].filled_quantity == 0
            before = engine.checkpoint()

            # The staged partial close still leaves one unit exposed.
            with pytest.raises(PaperError, match="funding_catchup_limit"):
                submit(engine, i, later)
            assert engine.checkpoint() == before
            with pytest.raises(PaperError, match="funding_catchup_limit"):
                engine.advance_time(later)
            assert engine.checkpoint() == before
            assert engine.snapshot(opened_at) == staged
            assert engine.frozen_reason is None
            assert store.archived_snapshot(run_id) == archived
            return

        assert submit(engine, i, later).status == "pending"
        expected = engine.snapshot(later)
        assert expected.orders[:2] == closed.orders
        assert expected.orders[-1].filled_quantity == 0
        assert expected.fills == closed.fills
        assert expected.balances == closed.balances
        assert expected.perpetual_positions == closed.perpetual_positions
        assert not expected.funding_payments and not expected.liquidations
        archived = store.archived_snapshot(run_id)
        assert archived == replace(
            expected, reasons=(*expected.reasons, "archived_not_live_projection")
        )
        if restart == "reopen":
            store.close()
            store = PaperStore(path)
            engine = PaperEngine((stream,), store, source, run_id=run_id)
        else:
            engine.reset()
        engine.advance_time(later)
        assert engine.snapshot(later) == expected
        assert store.archived_snapshot(run_id) == archived
    finally:
        store.close()


@pytest.mark.parametrize("delivery", (0, 1))
@pytest.mark.parametrize("exposure", ("pending", "active"))
@pytest.mark.parametrize("operation", ("clock", "command", "callback"))
def test_delayed_creation_cut_funding_overflow_is_atomic(
    tmp_path, delivery, exposure, operation
):
    i = instrument()
    stream, book, initial = observation(i, mono=200)
    at = ClockReading(initial.events[0].clock_id, 200, 200)
    model = PaperFundingModel(
        i.instrument_id, "periodic", "atomic delayed funding", 1, D(".001"), 1, 201
    )
    store = PaperStore(tmp_path / "delayed-overflow.sqlite")
    engine = PaperEngine((stream,), store, "synthetic:delayed-overflow")
    try:
        if delivery:
            deliver(engine, book, initial)
        run_id = engine.configure(
            config(i, funding=model, order_latency_ns=50),
            now=at,
            delivery_index=delivery,
            books=(book,),
        )
        assert submit(engine, i, at).status == "pending"
        if exposure == "active":
            at = ClockReading(at.clock_id, 250, 250)
            engine.advance_time(at)
        before = engine.checkpoint()
        snapshot = engine.snapshot(at)
        assert snapshot.orders[0].status == (
            "pending" if exposure == "pending" else "filled"
        )
        archived = store.archived_snapshot(run_id)
        later = ClockReading(at.clock_id, 10251, 10251)
        _, fresh, callback = observation(i, mono=10251, delivery=delivery + 1)
        with pytest.raises(PaperError, match="funding_catchup_limit"):
            if operation == "clock":
                engine.advance_time(later)
            elif operation == "command":
                submit(engine, i, later)
            else:
                deliver(engine, fresh, callback)
        assert engine.checkpoint() == before
        assert engine.snapshot(at) == snapshot
        assert engine.frozen_reason is None
        assert store.archived_snapshot(run_id) == archived
    finally:
        store.close()


@pytest.mark.parametrize("order_latency", (0, 50))
def test_periodic_overflow_precedes_discontinuity_mutation(tmp_path, order_latency):
    i = instrument()
    model = PaperFundingModel(
        i.instrument_id,
        "periodic",
        "atomic discontinuity funding",
        1,
        D(".001"),
        1,
        101,
    )
    store, engine, stream, book, at = setup(
        tmp_path, cfg=config(i, funding=model, order_latency_ns=order_latency)
    )
    try:
        peer_i = replace(
            i, instrument_id="synthetic:perpetual:ETH-USD", native_symbol="ETH-USD"
        )
        peer, _, _ = observation(peer_i)
        peer = replace(
            peer, stream_id="peer-trades", key=replace(peer.key, channel="trades")
        )
        engine.replace_streams((stream, peer), books=(book,), now=at)
        order = engine.submit(
            PaperOrderRequest(i.instrument_id, "buy", D(1)),
            now=at,
            delivery_index=1,
        )
        assert order.status == ("pending" if order_latency else "filled")
        before = engine.checkpoint()
        snapshot = engine.snapshot(at)
        event = synthetic_envelope(
            peer_i,
            Gap("missing_trade_observations"),
            key=peer.key,
            stream_id=peer.stream_id,
            ordinal=2,
            mono_ns=10201,
            receive_wall_ns=10201,
        )
        with pytest.raises(PaperError, match="funding_catchup_limit"):
            deliver(engine, book, RecordedBatch(2, (event,)))
        assert engine.checkpoint() == before
        assert engine.frozen_reason is None
        assert store.archived_snapshot(snapshot.run.run_id) == replace(
            snapshot, reasons=(*snapshot.reasons, "archived_not_live_projection")
        )
    finally:
        store.close()


@pytest.mark.parametrize("feed_latency", (0, 50))
@pytest.mark.parametrize(
    "restart", ("reset", "checkpoint_before", "checkpoint_after", "reopen")
)
def test_explicit_perpetual_baseline_release_and_funding_survive_restart(
    tmp_path, feed_latency, restart
):
    i, streams, retained, batches = retained_perpetual_book_after_trade_gap()
    model = PaperFundingModel(
        i.instrument_id,
        "events",
        "explicit accepted-baseline funding",
        1,
        events=(
            PaperFundingEvent(250, D(".01")),
            PaperFundingEvent(350, D(".01")),
            PaperFundingEvent(450, D(".02")),
        ),
    )
    path = tmp_path / "accepted-perpetual-baseline.sqlite"
    store = PaperStore(path)
    source = "synthetic:accepted-perpetual-baseline"
    engine = PaperEngine(streams, store, source)

    def assert_funded_boundary(observer):
        boundary = ClockReading(at.clock_id, 350, 350)
        snap = observer.snapshot(boundary)
        assert snap.at == boundary and snap.delivery_index == 2
        assert [o.filled_quantity for o in snap.orders] == [D(1), D(1)]
        assert [o.status for o in snap.orders] == ["filled", "filled"]
        assert [
            (f.at.mono_ns, f.quantity, f.notional_quote, f.fee_amount)
            for f in snap.fills
        ] == [
            (250, D(1), D(100), D(".1")),
            (350, D(1), D(100), D(".1")),
        ]
        assert all(f.book_asof == retained.asof for f in snap.fills)
        assert [
            [(c.price, c.native_quantity) for c in f.consumed_levels]
            for f in snap.fills
        ] == [[(D(100), D(1))], [(D(100), D(1))]]
        p = snap.perpetual_positions[0]
        assert p.quantity == 2 and p.entry_price == 100 and p.initial_margin == 20
        assert p.isolated_collateral == D("19.01") and p.funding_paid == D(".99")
        assert p.fees_paid == D(".2") and p.realized_pnl == 0 and p.debt == 0
        assert free(observer, boundary) == D("979.8") and not snap.liquidations
        assert [
            (f.at, f.quantity, f.mark_price, f.amount) for f in snap.funding_payments
        ] == [(boundary, D(1), D(99), D(".99"))]
        state = loads(
            observer.checkpoint(),
            PaperCheckpoint,
            decimal_policy=DERIVED_DECIMAL_POLICY,
        )
        assert [
            (c.instrument_id, c.through_wall_ns) for c in state.funding_cursors
        ] == [(i.instrument_id, 350)]
        assert [
            (r.side, r.price, r.displayed, r.consumed) for r in state.reservations
        ] == [("buy", D(100), D(4), D(2))]
        assert not state.delayed and state.applied == 2
        return snap

    try:
        for batch in batches:
            at = deliver(engine, retained, batch)
        run_id = engine.configure(
            config(
                i,
                fee=".001",
                funding=model,
                feed_latency_ns=feed_latency,
                order_latency_ns=50,
            ),
            now=at,
            delivery_index=2,
            books=(retained,),
        )
        assert submit(engine, i, at).status == "pending"
        before_release = ClockReading(at.clock_id, 249, 249)
        engine.advance_time(before_release)
        assert not engine.snapshot(before_release).fills
        assert not engine.snapshot(before_release).perpetual_positions
        assert free(engine, before_release) == 1000
        state = loads(
            engine.checkpoint(), PaperCheckpoint, decimal_policy=DERIVED_DECIMAL_POLICY
        )
        if feed_latency:
            assert not state.books
            assert [(d.book, d.available_at) for d in state.delayed] == [
                (retained, ClockReading(at.clock_id, 250, 250))
            ]
        else:
            assert state.books == (retained,) and not state.delayed
        if restart.startswith("checkpoint"):
            pending = engine.checkpoint()
            engine = PaperEngine(streams, store, source, run_id=run_id)
            engine.restore(pending)
            engine.advance_time(before_release)
            assert not engine.snapshot(before_release).fills
        release = ClockReading(at.clock_id, 250, 250)
        engine.advance_time(release)
        assert position(engine, release).quantity == 1
        assert position(engine, release).isolated_collateral == 10
        assert free(engine, release) == D("989.9")
        opened = engine.snapshot(release)
        assert len(opened.fills) == 1 and opened.fills[0].at == release
        assert not opened.funding_payments
        state = loads(
            engine.checkpoint(), PaperCheckpoint, decimal_policy=DERIVED_DECIMAL_POLICY
        )
        assert [
            (c.instrument_id, c.through_wall_ns) for c in state.funding_cursors
        ] == [(i.instrument_id, 250)]
        second_at = ClockReading(at.clock_id, 300, 300)
        engine.advance_time(second_at)
        assert submit(engine, i, second_at).status == "pending"
        before = engine.checkpoint()
        boundary = ClockReading(at.clock_id, 350, 350)
        engine.advance_time(boundary)
        expected = assert_funded_boundary(engine)
        after = engine.checkpoint()

        if restart.startswith("checkpoint"):
            engine = PaperEngine(streams, store, source, run_id=run_id)
            engine.restore(before if restart == "checkpoint_before" else after)
        else:
            if restart == "reopen":
                store.close()
                store = PaperStore(path)
                engine = PaperEngine(streams, store, source, run_id=run_id)
            else:
                engine.reset()
            deliver(engine, retained, batches[0])
            early = engine.snapshot(ClockReading(at.clock_id, 100, 100))
            assert not early.balances and not early.orders and not early.fills
            deliver(engine, retained, batches[1])
        engine.advance_time(boundary)
        assert assert_funded_boundary(engine) == expected
        engine.advance_time(boundary)
        assert assert_funded_boundary(engine) == expected

        # Continuation charges only the two held units, then releases the
        # funded collateral on a real reduce-only close using the remaining bids.
        future = ClockReading(at.clock_id, 450, 450)
        engine.advance_time(future)
        snap = engine.snapshot(future)
        assert [
            (f.at.wall_ns, f.quantity, f.amount) for f in snap.funding_payments
        ] == [(350, D(1), D(".99")), (450, D(2), D("3.96"))]
        assert position(engine, future).quantity == 2
        assert position(engine, future).isolated_collateral == D("15.05")
        assert position(engine, future).funding_paid == D("4.95")
        assert free(engine, future) == D("979.8")
        assert (
            submit(engine, i, future, "2", "sell", reduce_only=True).status == "pending"
        )
        closed_at = ClockReading(at.clock_id, 500, 500)
        engine.advance_time(closed_at)
        closed = engine.snapshot(closed_at)
        p = closed.perpetual_positions[0]
        assert p.quantity == 0 and p.initial_margin == 0 and p.isolated_collateral == 0
        assert p.realized_pnl == -2 and p.funding_paid == D("4.95")
        assert p.fees_paid == D(".398") and p.debt == 0
        assert free(engine, closed_at) == D("992.652")
        assert len(closed.fills) == 3 and not closed.liquidations
        fill = closed.fills[-1]
        assert (
            fill.at == closed_at and fill.quantity == 2 and fill.notional_quote == 198
        )
        assert fill.fee_amount == D(".198") and fill.book_asof == retained.asof
        assert [(c.price, c.native_quantity) for c in fill.consumed_levels] == [
            (D(99), D(2))
        ]
        state = loads(
            engine.checkpoint(), PaperCheckpoint, decimal_policy=DERIVED_DECIMAL_POLICY
        )
        assert [
            (c.instrument_id, c.through_wall_ns) for c in state.funding_cursors
        ] == [(i.instrument_id, 450)]
        assert sorted(
            (r.side, r.price, r.displayed, r.consumed) for r in state.reservations
        ) == [("buy", D(100), D(4), D(2)), ("sell", D(99), D(4), D(2))]
        assert closed.funding_payments == snap.funding_payments
        engine.advance_time(closed_at)
        assert engine.snapshot(closed_at) == closed
    finally:
        store.close()


def test_gap_boundary_precedes_funding_catchup_preflight(tmp_path):
    i = instrument()
    model = PaperFundingModel(
        i.instrument_id, "periodic", "bounded gap regression", 1, D(".001"), 1, 101
    )
    store, engine, _, _, at = setup(tmp_path, cfg=config(i, funding=model))
    submit(engine, i, at)
    before = engine.snapshot(at)
    _, book, batch = observation(i, mono=10**18, delivery=2)
    gap = replace(batch.events[0], payload=Gap("unobserved_funding_interval"))
    later = deliver(engine, book, RecordedBatch(2, (gap,)))
    frozen = engine.snapshot(later)
    assert "observation_gap" in frozen.reasons
    assert frozen.at == at and frozen.balances == before.balances
    assert frozen.fills == before.fills and frozen.delivery_index == 1
    assert not frozen.funding_payments and not frozen.liquidations
    saved = engine.checkpoint()
    engine.freeze()
    assert engine.checkpoint() == saved
    assert engine.frozen_reason in store.archived_snapshot(frozen.run.run_id).reasons
    store.close()
