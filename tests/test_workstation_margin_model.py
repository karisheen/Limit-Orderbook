"""Bounded rational collateral certificates; no venue or liquidation claims.

Fast: 96 single-price adjacent-cap profiles, 24 two-level prefix boundaries,
four two-price histories, one declared p80 example and two injected-credit
controls. PHASE3_DEEP=1 expands single-price profiles to 1,536. All stores are
fresh SQLite memory stores; archives are off.
"""

from dataclasses import replace
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as F
from itertools import product
import os
from pathlib import Path

import pytest

from src.workstation.paper import PaperEngine, PaperStore
from test_workstation_paper import deliver, observation
from test_workstation_paper_perpetual import config, instrument, submit

D = Decimal
DEEP = os.environ.get("PHASE3_DEEP") == "1"


def decimal(value):
    """Encode terminating rational inputs without ambient Decimal arithmetic."""
    value = F(value)
    denominator, twos, fives = value.denominator, 0, 0
    while denominator % 2 == 0:
        denominator //= 2
        twos += 1
    while denominator % 5 == 0:
        denominator //= 5
        fives += 1
    assert denominator == 1, "rational profile accidentally became recurring"
    scale = max(twos, fives)
    coefficient = value.numerator * 2 ** (scale - twos) * 5 ** (scale - fives)
    return D(f"{coefficient}e-{scale}")


def value(kind, quantity, price):
    return quantity * (F(100, 1) / price if kind == "inverse" else price)


def profit(kind, quantity, entry, mark):
    if not quantity:
        return F(0)
    if kind == "inverse":
        return quantity * 100 * (1 / entry - 1 / mark)
    return quantity * (mark - entry)


def start(kind, side, price, cash, fee, leverage=2, *, mark=None, opening_levels=None):
    i = replace(instrument(kind), lot_size=D(1), tick_size=D("0.0001"))
    if mark is None:
        mark = price * (F(4, 5) if side == "buy" else F(5, 4))
    bid, ask = (mark, price) if side == "buy" else (price, mark)
    bids, asks = ((str(decimal(bid)), "64"),), ((str(decimal(ask)), "64"),)
    if opening_levels is not None:
        if side == "buy":
            asks = opening_levels
        else:
            bids = opening_levels
    stream, book, batch = observation(i, bids=bids, asks=asks)
    store = PaperStore(Path(":memory:"))
    engine = PaperEngine((stream,), store, "margin-certificate", archive_enabled=False)
    at = deliver(engine, book, batch)
    engine.configure(
        config(
            i, cash=str(decimal(cash)), fee=str(decimal(fee)), leverage=str(leverage)
        ),
        now=at,
        delivery_index=1,
    )
    return store, engine, stream, at, mark


def check(
    engine,
    at,
    kind,
    cash,
    *,
    quantity=F(0),
    entry=None,
    margin=F(0),
    fees=F(0),
    realized=F(0),
    mark=None,
):
    snapshot = engine.snapshot(at)
    free = F(snapshot.balances[0].available)
    assert free == cash + realized - fees - margin, "free_collateral"
    assert free >= 0, "posted_debit_safety"
    assert not snapshot.positions
    assert not snapshot.funding_payments and not snapshot.liquidations
    if not snapshot.perpetual_positions:
        assert quantity == margin == fees == realized == 0
        return
    p = snapshot.perpetual_positions[0]
    expected = {
        "quantity": quantity,
        "initial_margin": margin,
        "isolated_collateral": margin,
        "fees_paid": fees,
        "realized_pnl": realized,
        "funding_paid": F(0),
        "liquidation_fees_paid": F(0),
        "debt": F(0),
        "unrealized_pnl": profit(kind, quantity, entry, mark),
    }
    for field, amount in expected.items():
        assert F(getattr(p, field)) == amount, field
    assert p.entry_price == (decimal(entry) if quantity else None), "effective_entry"
    assert p.mark_price == (decimal(mark) if quantity else None), "mark_price"
    assert F(p.equity) == margin + expected["unrealized_pnl"], "equity"
    assert not p.liquidating and not p.reasons
    assert free + F(p.isolated_collateral) - F(p.debt) == (
        cash
        + F(p.realized_pnl)
        - F(p.fees_paid)
        - F(p.liquidation_fees_paid)
        - F(p.funding_paid)
    ), "conservation"


def restored(engine, store, stream, at):
    other = PaperEngine(
        (stream,),
        store,
        engine.source_id,
        run_id=engine.snapshot(at).run.run_id,
        archive_enabled=False,
    )
    other.restore(engine.checkpoint())
    return other


CAPS = tuple(
    product(
        ("linear", "inverse"),
        ("buy", "sell"),
        (128, 512),
        (F(0), F(1, 100), F(1, 40), F(1, 20)) if DEEP else (F(1, 100), F(1, 40)),
        (1, 2) if DEEP else (2,),
        range(1, 9) if DEEP else (1, 2),
        (-1, 0, 1),
    )
)


@pytest.mark.parametrize("kind,side,price,fee,leverage,lots,offset", CAPS)
def test_adjacent_collateral_prefixes(kind, side, price, fee, leverage, lots, offset):
    price = F(price)
    unit = value(kind, F(1), price)
    debit = unit * (F(1, leverage) + fee)
    cash = lots * debit + F(offset, 1_000_000)
    selected = lots - (offset < 0)
    # Adjacent points on the declared 1e-6 settlement grid, not Decimal ulps.
    assert selected * debit <= cash < (selected + 1) * debit, "lot_marginality"
    store, engine, stream, at, mark = start(kind, side, price, cash, fee, leverage)
    sign = 1 if side == "buy" else -1
    margin, fees = selected * unit / leverage, selected * unit * fee
    expected = dict(
        quantity=F(sign * selected), entry=price, margin=margin, fees=fees, mark=mark
    )
    try:
        check(engine, at, kind, cash)
        order = submit(engine, stream.instrument, at, str(lots + 1), side)
        assert order.filled_quantity == selected, "selected_lots"
        assert order.status == ("partial" if selected else "cancelled")
        assert "insufficient_free_collateral" in order.reasons
        check(engine, at, kind, cash, **expected)
        fills = engine.snapshot(at).fills
        assert tuple((F(f.quantity), F(f.fee_amount)) for f in fills) == (
            ((F(selected), fees),) if selected else ()
        ), "opening_fill_fee"
        engine = restored(engine, store, stream, at)
        check(engine, at, kind, cash, **expected)
        # A new command must not get another lot from rounded or reused credit.
        refused = submit(engine, stream.instrument, at, "1", side)
        assert refused.filled_quantity == 0, "continuation_lot_marginality"
        check(engine, at, kind, cash, **expected)
        if selected:
            closing = "sell" if side == "buy" else "buy"
            order = submit(
                engine, stream.instrument, at, str(selected), closing, reduce_only=True
            )
            assert order.filled_quantity == selected
            fees += value(kind, F(selected), mark) * fee
            realized = profit(kind, F(sign * selected), price, mark)
            check(engine, at, kind, cash, fees=fees, realized=realized)
    finally:
        store.close()


@pytest.mark.parametrize(
    "kind,side,fee,offset",
    tuple(
        product(
            ("linear", "inverse"),
            ("buy", "sell"),
            (F(1, 100), F(1, 40)),
            (-1, 0, 1),
        )
    ),
)
def test_two_level_collateral_prefix(kind, side, fee, offset):
    prices = (F(128), F(512)) if side == "buy" else (F(512), F(128))
    units = tuple(value(kind, F(1), p) for p in prices)
    cash = sum(units) * (1 + fee) + F(offset, 1_000_000)
    count = 1 if offset < 0 else 2
    selected_margin = sum(units[:count])
    assert selected_margin * (1 + fee) <= cash
    if count == 1:
        assert selected_margin * (1 + fee) + units[1] * (1 + fee) > cash
    store, engine, stream, at, mark = start(
        kind,
        side,
        prices[0],
        cash,
        fee,
        1,
        mark=F(125) if side == "buy" else F(625),
        opening_levels=tuple((str(decimal(p)), "1") for p in prices),
    )
    entry = prices[0] if count == 1 else F(1024, 5) if kind == "inverse" else F(320)
    expected = dict(
        quantity=F(count if side == "buy" else -count),
        entry=entry,
        margin=selected_margin,
        fees=selected_margin * fee,
        mark=mark,
    )
    try:
        check(engine, at, kind, cash)
        order = submit(engine, stream.instrument, at, "3", side)
        assert order.filled_quantity == count, "selected_prefix"
        assert order.status == "partial"
        assert (
            "insufficient_free_collateral" if count == 1 else "known_depth_exhausted"
        ) in order.reasons
        check(engine, at, kind, cash, **expected)
        fill = engine.snapshot(at).fills[0]
        assert tuple(
            (F(c.price), F(c.native_quantity)) for c in fill.consumed_levels
        ) == tuple((p, F(1)) for p in prices[:count]), "price_priority_prefix"
        assert F(fill.fee_amount) == selected_margin * fee, "opening_fill_fee"
        engine = restored(engine, store, stream, at)
        check(engine, at, kind, cash, **expected)
        assert submit(engine, stream.instrument, at, "1", side).filled_quantity == 0
        check(engine, at, kind, cash, **expected)
    finally:
        store.close()


@pytest.mark.parametrize(
    "kind,side", tuple(product(("linear", "inverse"), ("buy", "sell")))
)
def test_two_price_entry_and_proportional_release(kind, side):
    # Both entry reciprocals, harmonic entry 204.8 and its reciprocal terminate.
    # Leverage one keeps even the deliberately wide adverse proxy marks solvent.
    prices = (F(128), F(512)) if side == "buy" else (F(512), F(128))
    cash, fee, sign = F(2000), F(1, 100), 1 if side == "buy" else -1
    store, engine, stream, at, mark = start(
        kind, side, prices[0], cash, fee, 1, mark=F(125) if side == "buy" else F(625)
    )
    margin = fees = F(0)
    try:
        check(engine, at, kind, cash)
        for index, price in enumerate(prices):
            if index:
                # Longs retain the original low bid; shorts retain the high ask.
                bid, ask = (mark, price) if side == "buy" else (price, mark)
                _, book, batch = observation(
                    stream.instrument,
                    mono=200,
                    delivery=2,
                    bids=((str(decimal(bid)), "64"),),
                    asks=((str(decimal(ask)), "64"),),
                )
                at = deliver(engine, book, batch)
                check(
                    engine,
                    at,
                    kind,
                    cash,
                    quantity=F(sign),
                    entry=prices[0],
                    margin=margin,
                    fees=fees,
                    mark=mark,
                )
            assert submit(engine, stream.instrument, at, "1", side).filled_quantity == 1
            margin += value(kind, F(1), price)
            fees += value(kind, F(1), price) * fee
            entry = (F(1024, 5) if kind == "inverse" else F(320)) if index else price
            check(
                engine,
                at,
                kind,
                cash,
                quantity=F(sign * (index + 1)),
                entry=entry,
                margin=margin,
                fees=fees,
                mark=mark,
            )
        engine = restored(engine, store, stream, at)
        check(
            engine,
            at,
            kind,
            cash,
            quantity=F(2 * sign),
            entry=entry,
            margin=margin,
            fees=fees,
            mark=mark,
        )
        half_margin, realized = margin / 2, F(0)
        closing = "sell" if side == "buy" else "buy"
        for remaining in (1, 0):
            assert (
                submit(
                    engine, stream.instrument, at, "1", closing, reduce_only=True
                ).filled_quantity
                == 1
            )
            realized += profit(kind, F(sign), entry, mark)
            fees += value(kind, F(1), mark) * fee
            check(
                engine,
                at,
                kind,
                cash,
                quantity=F(sign * remaining),
                entry=entry,
                margin=half_margin * remaining,
                fees=fees,
                realized=realized,
                mark=mark,
            )
    finally:
        store.close()


def test_declared_p80_recurring_inverse_debit():
    # This is a p80 operation-order example, not a rational equality theorem.
    # Distinct from exact-grid certificates: 100/3 recurs, then margin/fee round.
    store, engine, stream, at, mark = start("inverse", "buy", F(3), F(20), F(1, 100))
    try:
        with localcontext(Context(prec=80, rounding=ROUND_HALF_EVEN)):
            unit = D(100) / D(3)
            margin, fee = unit / D(2), unit * D("0.01")
            debit = margin + fee
            unrealized = D(100) * (D(1) / D(3) - D(1) / decimal(mark))
            equity = margin + unrealized
            free = D(20) - debit
        assert F(debit) <= 20 < F(debit) * 2, "posted_debit_safety"
        check(engine, at, "inverse", F(20))
        order = submit(engine, stream.instrument, at, "2")
        assert order.filled_quantity == 1
        assert "insufficient_free_collateral" in order.reasons
        for phase in range(4):
            if phase == 2:
                engine = restored(engine, store, stream, at)
            elif phase in (1, 3):
                assert submit(engine, stream.instrument, at, "1").filled_quantity == 0
            snapshot = engine.snapshot(at)
            p = snapshot.perpetual_positions[0]
            assert snapshot.balances[0].available == free >= 0
            assert p.initial_margin == p.isolated_collateral == margin
            assert p.fees_paid == snapshot.fills[0].fee_amount == fee
            assert p.quantity == 1 and p.entry_price == 3
            assert p.unrealized_pnl == unrealized and p.equity == equity
            assert (
                p.realized_pnl
                == p.funding_paid
                == p.liquidation_fees_paid
                == p.debt
                == 0
            )
            assert not snapshot.liquidations and not snapshot.funding_payments
            with localcontext(Context(prec=80, rounding=ROUND_HALF_EVEN)):
                conservation = (
                    snapshot.balances[0].available + p.isolated_collateral + p.fees_paid
                )
            assert conservation == 20, "p80_conservation"
    finally:
        store.close()


@pytest.mark.parametrize("kind", ("linear", "inverse"))
def test_real_extra_credit_control(monkeypatch, kind):
    # Minimal witness: one buy with cash equal to margin, not margin plus fee.
    # Temporarily lending exactly the fee bypasses its admission reserve; taking
    # it back after real execution exposes the genuinely unfunded trading debit.
    original = PaperEngine._execute_perpetual
    unit = value(kind, F(1), F(128))
    margin, fee = unit / 2, unit / 100
    credit = decimal(fee)

    def omitted_fee_reserve(self, order, book, i, **kwargs):
        key = (i.venue, i.settlement.asset_id)
        self._balances[key] += credit
        try:
            return original(self, order, book, i, **kwargs)
        finally:
            self._balances[key] -= credit

    for cash, injected in ((margin, False), (margin + fee, False), (margin, True)):
        store, engine, stream, at, mark = start(kind, "buy", F(128), cash, F(1, 100))
        try:
            with monkeypatch.context() as patch:
                if injected:
                    patch.setattr(
                        PaperEngine, "_execute_perpetual", omitted_fee_reserve
                    )
                check(engine, at, kind, cash)
                root = engine.snapshot(at)
                assert not root.fills and not root.perpetual_positions
                order = submit(engine, stream.instrument, at, "1")
                snapshot = engine.snapshot(at)
                if injected:
                    with pytest.raises(AssertionError, match="selected_lots"):
                        assert order.filled_quantity == 0, "selected_lots"
                    assert order.filled_quantity == 1 and order.status == "filled"
                    assert F(snapshot.balances[0].available) == -fee < 0, (
                        "unfunded_fee_debit"
                    )
                    p = snapshot.perpetual_positions[0]
                    assert p.quantity == 1 and p.entry_price == 128
                    assert F(p.initial_margin) == F(p.isolated_collateral) == margin
                    assert F(p.fees_paid) == F(snapshot.fills[0].fee_amount) == fee
                    assert F(p.unrealized_pnl) == profit(kind, F(1), F(128), mark)
                    assert (
                        p.realized_pnl
                        == p.funding_paid
                        == p.liquidation_fees_paid
                        == p.debt
                        == 0
                    )
                    assert not snapshot.liquidations
                    assert (
                        F(snapshot.balances[0].available) + F(p.isolated_collateral)
                        == cash - fee
                    )
                elif cash == margin:
                    assert order.filled_quantity == 0 and order.status == "cancelled"
                    assert "insufficient_free_collateral" in order.reasons
                    assert not snapshot.fills and not snapshot.perpetual_positions
                    check(engine, at, kind, cash)
                else:
                    assert order.filled_quantity == 1 and order.status == "filled"
                    assert snapshot.balances[0].available == 0
                    check(
                        engine,
                        at,
                        kind,
                        cash,
                        quantity=F(1),
                        entry=F(128),
                        margin=margin,
                        fees=fee,
                        mark=mark,
                    )
        finally:
            store.close()
