"""Real-engine boundaries with exact costs and separately rounded posted debits."""

from dataclasses import replace
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from math import ceil

import pytest

from src.workstation.instruments import AssetId, OrderConstraints
from src.workstation.paper import PaperCheckpoint, PaperEngine, PaperStore
from src.workstation.precision import DERIVED_DECIMAL_POLICY
from src.workstation.wire import loads
from test_workstation_paper import deliver, observation
from test_workstation_paper_perpetual import config, instrument, submit

D = Decimal
# These synthetic witnesses declare the existing p80 posting contract. The hard
# liquidity oracle below does not import execution or valuation arithmetic.
POSTING = Context(prec=80, rounding=ROUND_HALF_EVEN)


def hard_cost(kind, face, price, quantity, leverage, fee):
    unit = Fraction(face) / Fraction(price) if kind == "inverse" else Fraction(price)
    return unit * Fraction(quantity) * (1 / Fraction(leverage) + Fraction(fee))


def posted_debits(kind, face, price, quantity, leverage, fee):
    with localcontext(POSTING):
        unit = D(face) / D(price) if kind == "inverse" else D(price)
        margin = unit * D(quantity) / D(leverage)
        charge = unit * D(quantity) * D(fee)
        return margin, charge, margin + charge


def open_engine(tmp_path, i, *, cash, leverage, fee, asks, bids):
    stream, book, batch = observation(i, asks=asks, bids=bids)
    store = PaperStore(tmp_path / "derivative-caps.sqlite")
    engine = PaperEngine((stream,), store, "synthetic:derivative-caps")
    at = deliver(engine, book, batch)
    engine.configure(
        config(i, cash=cash, leverage=leverage, fee=fee), now=at, delivery_index=1
    )
    return store, engine, stream, book, batch, at


def assert_reconstruction(store, engine, stream, book, batch, at):
    snapshot = engine.snapshot(at)
    restored = PaperEngine(
        (stream,), store, engine.source_id, run_id=snapshot.run.run_id
    )
    restored.restore(engine.checkpoint())
    assert restored.snapshot(at) == snapshot
    replay = PaperEngine((stream,), store, engine.source_id, run_id=snapshot.run.run_id)
    deliver(replay, book, batch)
    assert replay.snapshot(at) == snapshot


@pytest.mark.parametrize("cash", (".75", "1.50"))
def test_inverse_margin_cap_cannot_skip_to_worse_affordable_price(tmp_path, cash):
    i = replace(instrument("inverse"), lot_size=D(1))
    store, engine, stream, book, batch, at = open_engine(
        tmp_path,
        i,
        cash=cash,
        leverage="1",
        fee="0",
        asks=(("100", "1"), ("200", "1")),
        bids=(("99", "2"),),
    )
    try:
        order = submit(engine, i, at, "2")
        snapshot = engine.snapshot(at)
        (balance,) = snapshot.balances
        assert balance.asset_id == i.settlement.asset_id
        assert not snapshot.liquidations and not snapshot.positions
        assert not snapshot.funding_payments
        if cash == ".75":
            assert order.status == "cancelled" and order.filled_quantity == 0
            assert "insufficient_free_collateral" in order.reasons
            assert not snapshot.fills and not snapshot.perpetual_positions
            assert balance.available == D(cash)
            checkpoint = loads(
                engine.checkpoint(),
                PaperCheckpoint,
                decimal_policy=DERIVED_DECIMAL_POLICY,
            )
            assert not checkpoint.reservations
        else:
            assert order.status == "filled" and order.filled_quantity == 2
            (fill,) = snapshot.fills
            (position,) = snapshot.perpetual_positions
            assert tuple(
                (level.price, level.native_quantity) for level in fill.consumed_levels
            ) == ((D(100), D(1)), (D(200), D(1)))
            cost = sum(
                (
                    hard_cost(
                        "inverse",
                        "100",
                        level.price,
                        level.native_quantity,
                        "1",
                        "0",
                    )
                    for level in fill.consumed_levels
                ),
                Fraction(0),
            )
            assert cost == Fraction(cash)
            assert fill.quantity == position.quantity == 2
            assert fill.notional_quote == 200
            assert position.initial_margin == position.isolated_collateral == D("1.5")
            assert fill.fee_amount == position.fees_paid == 0
            assert fill.fee_asset_id == i.settlement.asset_id
            assert position.debt == position.liquidation_fees_paid == 0
            assert balance.available == 0
        assert_reconstruction(store, engine, stream, book, batch, at)
    finally:
        store.close()


@pytest.mark.parametrize("fund_one_extra", (False, True))
@pytest.mark.parametrize(
    "kind,face,price,bid,leverage,requested,cash,fee,expected",
    [
        pytest.param(
            "linear",
            "1",
            "32",
            "31",
            "3",
            3,
            "32.96",
            ".01",
            3,
            id="linear-fee-equality",
        ),
        pytest.param(
            "inverse",
            "100",
            "6",
            "5",
            "3",
            9,
            "50",
            "0",
            9,
            id="inverse-hard-equality",
        ),
        pytest.param(
            "inverse",
            "100",
            "96",
            "95",
            "3",
            18,
            "6.25",
            "0",
            17,
            id="inverse-posted-overrun",
        ),
        pytest.param(
            "inverse",
            "100",
            "103",
            "102",
            "3",
            21,
            "7",
            ".01",
            20,
            id="inverse-fee-posted-overrun",
        ),
        pytest.param(
            "linear",
            "1",
            "1",
            ".9",
            "6",
            6,
            "1",
            "0",
            6,
            id="linear-sixths",
        ),
        pytest.param(
            "inverse",
            "1",
            "6",
            "5.9",
            "7",
            21,
            ".5",
            "0",
            20,
            id="inverse-sixths-sevenths",
        ),
    ],
)
def test_opening_uses_maximal_hard_and_posted_affordable_lots(
    tmp_path,
    kind,
    face,
    price,
    bid,
    leverage,
    requested,
    cash,
    fee,
    expected,
    fund_one_extra,
):
    i = replace(instrument(kind), lot_size=D(1))
    if kind == "inverse":
        i = replace(i, contract_multiplier=D(face))
    if fund_one_extra:
        # Fund the previously excluded lot, including a positive sub-ulp posted
        # overrun. This must not turn into an unconditional one-lot haircut.
        requested = expected = expected + 1
        debit = posted_debits(kind, face, price, requested, leverage, fee)[2]
        cash = str(
            ceil(
                max(
                    hard_cost(kind, face, price, requested, leverage, fee),
                    Fraction(debit),
                )
            )
        )
    budget = Fraction(cash)

    def affordable(lots):
        debit = posted_debits(kind, face, price, lots, leverage, fee)[2]
        return (
            hard_cost(kind, face, price, lots, leverage, fee) <= budget
            and Fraction(debit) <= budget
        )

    assert max(lots for lots in range(requested + 1) if affordable(lots)) == expected
    if not fund_one_extra:
        assert not affordable(expected + 1)
        if expected < requested:
            assert hard_cost(kind, face, price, requested, leverage, fee) == budget
            debit = posted_debits(kind, face, price, requested, leverage, fee)[2]
            assert Fraction(debit) > budget
    store, engine, stream, book, batch, at = open_engine(
        tmp_path,
        i,
        cash=cash,
        leverage=leverage,
        fee=fee,
        asks=((price, "50"),),
        bids=((bid, "50"),),
    )
    try:
        order = submit(engine, i, at, str(requested))
        assert order.filled_quantity == expected
        assert order.status == ("filled" if expected == requested else "partial")
        if expected < requested:
            assert "insufficient_free_collateral" in order.reasons
        snapshot = engine.snapshot(at)
        (position,) = snapshot.perpetual_positions
        (fill,) = snapshot.fills
        (balance,) = snapshot.balances
        margin, charge, debit = posted_debits(
            kind, face, price, expected, leverage, fee
        )
        with localcontext(POSTING):
            remaining = D(cash) - debit
        assert balance.asset_id == i.settlement.asset_id
        assert balance.available == remaining >= 0
        assert position.quantity == fill.quantity == expected
        assert position.initial_margin == position.isolated_collateral == margin
        assert position.fees_paid == fill.fee_amount == charge
        assert position.debt == position.funding_paid == 0
        assert position.liquidation_fees_paid == 0
        assert fill.fee_asset_id == i.settlement.asset_id
        (level,) = fill.consumed_levels
        assert level.price == D(price) and level.native_quantity == expected
        assert (
            hard_cost(kind, face, level.price, level.native_quantity, leverage, fee)
            <= budget
        )
        assert not snapshot.positions and not snapshot.liquidations
        assert_reconstruction(store, engine, stream, book, batch, at)
    finally:
        store.close()


@pytest.mark.parametrize("fee", ("0", ".01"))
@pytest.mark.parametrize("tiny_prefix", (False, True))
def test_native_gross_maximum_retains_sub_p80_consumption(tmp_path, fee, tiny_prefix):
    i = replace(
        instrument(),
        tick_size=D("1e-38"),
        lot_size=D("1e-38"),
        constraints=OrderConstraints(
            max_notional=D(20000), min_notional_currency=AssetId("USD")
        ),
    )
    asks = ((("2e-38", "1e-38"),) if tiny_prefix else ()) + (("20000", "1"),)
    store, engine, stream, book, batch, at = open_engine(
        tmp_path,
        i,
        cash="30000",
        leverage="1",
        fee=fee,
        asks=asks,
        bids=(("1e-38", "1"),),
    )
    try:
        order = submit(engine, i, at, "2")
        assert order.filled_quantity == 1 and order.status == "partial"
        snapshot = engine.snapshot(at)
        (fill,) = snapshot.fills
        (position,) = snapshot.perpetual_positions
        (balance,) = snapshot.balances
        levels = fill.consumed_levels
        lot = Fraction(i.lot_size)
        expected_levels = (
            ((Fraction("2e-38"), lot), (Fraction(20000), 1 - lot))
            if tiny_prefix
            else ((Fraction(20000), Fraction(1)),)
        )
        assert (
            tuple((Fraction(c.price), Fraction(c.native_quantity)) for c in levels)
            == expected_levels
        )
        gross = sum((p * q for p, q in expected_levels), Fraction(0))
        assert gross <= 20000 < gross + 20000 * lot
        assert sum((Fraction(c.native_quantity) for c in levels), Fraction(0)) == 1
        if tiny_prefix:
            # The rejected next lot costs 20000 + 2e-76, not exactly 20000.
            assert gross + 20000 * lot == 20000 + Fraction("2e-76")
        else:
            assert gross == 20000
        assert gross * (1 + Fraction(fee)) <= 30000
        with localcontext(POSTING):
            margin = charge = D(0)
            remaining = D(30000)
            for level in levels:
                posted_margin, posted_fee, debit = posted_debits(
                    "linear", "1", level.price, level.native_quantity, "1", fee
                )
                margin += posted_margin
                charge += posted_fee
                remaining -= debit
        assert fill.quantity == position.quantity == 1
        assert fill.notional_quote == margin
        assert position.initial_margin == position.isolated_collateral == margin
        assert fill.fee_amount == position.fees_paid == charge
        assert fill.fee_asset_id == balance.asset_id == i.settlement.asset_id
        assert balance.available == remaining >= 0
        assert position.debt == 0
        assert not snapshot.liquidations and not snapshot.positions
        assert_reconstruction(store, engine, stream, book, batch, at)
    finally:
        store.close()


@pytest.mark.parametrize("kind", ("linear", "inverse"))
@pytest.mark.parametrize("depth", (1, 2, 3))
def test_native_minimum_and_maximum_include_exact_equality(tmp_path, kind, depth):
    i = replace(
        instrument(kind),
        lot_size=D(1),
        constraints=OrderConstraints(
            min_notional=D(200),
            max_notional=D(200),
            min_notional_currency=AssetId("USD"),
        ),
    )
    store, engine, _, _, _, at = open_engine(
        tmp_path,
        i,
        cash="1000",
        leverage="3",
        fee="0",
        asks=(("100", str(depth)),),
        bids=(("99", "3"),),
    )
    try:
        order = submit(engine, i, at, "3")
        snapshot = engine.snapshot(at)
        if depth == 1:
            assert order.filled_quantity == 0
            assert "below_order_minimum" in order.reasons
            assert snapshot.balances[0].available == 1000
            assert not snapshot.perpetual_positions and not snapshot.fills
        else:
            assert order.filled_quantity == 2
            (fill,) = snapshot.fills
            (position,) = snapshot.perpetual_positions
            (level,) = fill.consumed_levels
            unit_quote = Fraction(100) if kind == "inverse" else Fraction(level.price)
            assert unit_quote * Fraction(level.native_quantity) == 200
            assert fill.notional_quote == 200
            margin, charge, debit = posted_debits(kind, "100", "100", 2, "3", "0")
            with localcontext(POSTING):
                remaining = D(1000) - debit
            assert position.initial_margin == position.isolated_collateral == margin
            assert fill.fee_amount == position.fees_paid == charge == 0
            assert snapshot.balances[0].available == remaining >= 0
            assert position.debt == 0
    finally:
        store.close()
