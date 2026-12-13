"""Bounded rational solvency histories; synthetic fills are not venue execution."""

from dataclasses import dataclass, replace
from decimal import Decimal
from fractions import Fraction as F
from itertools import product
import os

import pytest

from src.workstation.events import Gap
from src.workstation.paper import PaperEngine, PaperError, PaperStore
from src.workstation.perpetual import PaperFundingEvent, PaperFundingModel
from src.workstation.quality import ClockReading
from src.workstation.recording import RecordedBatch
from test_workstation_paper import deliver, observation
from test_workstation_paper_perpetual import config, instrument, submit

D = Decimal
SCALES = (1, 2, 4, 8) if os.environ.get("PHASE3_DEEP") == "1" else (1,)
PROFILES = tuple(
    product(
        ("linear", "inverse"),
        (-1, 1),
        SCALES,
        ("finish", "gap"),
        ("checkpoint", "reload"),
    )
)


@dataclass
class Ledger:
    kind: str
    initial: F = F(10000)
    free: F = F(10000)
    quantity: F = F(0)
    margin: F = F(0)
    collateral: F = F(0)
    realized: F = F(0)
    fees: F = F(0)
    penalty: F = F(0)
    funding: F = F(0)
    debt: F = F(0)
    protective_quantity: F = F(0)
    liquidating: bool = False

    def value(self, quantity, price):
        return F(quantity) * (F(100, price) if self.kind == "inverse" else price)

    def profit(self, quantity, price):
        return (
            F(quantity) * 100 * (F(1, 100) - F(1, price))
            if self.kind == "inverse"
            else F(quantity) * (price - 100)
        )

    def open(self, quantity):
        self.quantity = F(quantity)
        self.margin = self.value(quantity, 100) / 2
        self.collateral = self.margin
        self.fees = self.value(quantity, 100) / 100
        self.free -= self.margin + self.fees

    def fund(self, price, rate):
        amount = self.value(self.quantity, price) * rate
        self.collateral -= amount
        self.funding += amount
        return amount

    def close(self, quantity, price, *, protective=False):
        # Partition the already funded collateral, not the original requirement.
        fraction = F(quantity) / self.quantity
        remaining_share = self.collateral * (1 - fraction)
        proceeds = self.profit(quantity, price)
        fee = self.value(quantity, price) / 100
        penalty = fee if protective else F(0)
        closing_share = self.collateral * fraction + proceeds - fee - penalty
        total = remaining_share + closing_share
        payout = max(F(0), min(total, closing_share))
        self.quantity -= quantity
        self.margin *= 1 - fraction
        self.collateral = total - payout
        self.free += payout
        self.realized += proceeds
        self.fees += fee
        self.penalty += penalty
        if protective:
            self.protective_quantity += quantity
            self.liquidating = bool(self.quantity)
        if not self.quantity:
            self.free += max(F(0), self.collateral)
            self.debt += max(F(0), -self.collateral)
            self.collateral = F(0)


def equal(actual, expected, field):
    if actual is None or F(actual) != expected:
        raise AssertionError(field)


def compare(snapshot, ledger, price, *, frozen=False):
    p = snapshot.perpetual_positions[0]
    for field, expected in (
        ("quantity", ledger.quantity),
        ("initial_margin", ledger.margin),
        ("isolated_collateral", ledger.collateral),
        ("realized_pnl", ledger.realized),
        ("fees_paid", ledger.fees),
        ("funding_paid", ledger.funding),
        ("liquidation_fees_paid", ledger.penalty),
        ("debt", ledger.debt),
    ):
        equal(getattr(p, field), expected, field)
    equal(snapshot.balances[0].available, ledger.free, "free")
    assert p.liquidating == ledger.liquidating, "liquidating"
    assert p.entry_price == (D(100) if ledger.quantity else None), "entry_price"
    assert p.settlement_asset_id == p.instrument.settlement.asset_id
    equal(sum((f.fee_amount for f in snapshot.fills), D(0)), ledger.fees, "fill fees")
    assert all(f.amount is not None for f in snapshot.funding_payments)
    equal(
        sum((f.amount for f in snapshot.funding_payments), D(0)),
        ledger.funding,
        "funding payments",
    )
    equal(
        sum((r.filled_quantity for r in snapshot.liquidations), D(0)),
        ledger.protective_quantity,
        "protective quantity",
    )
    equal(
        sum((r.fee_amount for r in snapshot.liquidations), D(0)),
        ledger.penalty,
        "protective fees",
    )
    equal(
        F(snapshot.balances[0].available) + F(p.isolated_collateral) - F(p.debt),
        ledger.initial
        + ledger.realized
        - ledger.fees
        - ledger.penalty
        - ledger.funding,
        "conservation",
    )
    if frozen:
        assert p.mark_price is None and p.equity is None and p.shortfall is None
        assert p.unrealized_pnl is None and p.maintenance_margin is None
        assert "observation_gap" in p.reasons
    else:
        profit = ledger.profit(ledger.quantity, price) if ledger.quantity else F(0)
        equity = ledger.collateral + profit
        equal(p.unrealized_pnl, profit, "unrealized_pnl")
        equal(p.equity, equity, "equity")
        equal(
            p.maintenance_margin,
            ledger.value(ledger.quantity, price) / 200,
            "maintenance_margin",
        )
        equal(p.shortfall, max(F(0), -equity) + ledger.debt, "shortfall")
        assert p.mark_price == (D(price) if ledger.quantity else None)


def start(path, kind, scale, sign, *, shared=False):
    i = instrument(kind)
    events = (
        (PaperFundingEvent(150, D(".4")),)
        if shared
        else (
            PaperFundingEvent(110, D(sign) / 100),
            PaperFundingEvent(250, D(sign) / 100),
        )
    )
    model = PaperFundingModel(
        i.instrument_id, "events", "authored solvency rates", 1, events=events
    )
    stream, book, batch = observation(
        i, bids=(("80", str(6 * scale)),), asks=(("100", str(16 * scale)),)
    )
    store = PaperStore(path)
    engine = PaperEngine((stream,), store, "synthetic:solvency", archive_enabled=False)
    at = deliver(engine, book, batch)
    engine.configure(
        config(i, cash="10000", leverage="2", fee=".01", funding=model),
        now=at,
        delivery_index=1,
    )
    ledger = Ledger(kind)
    order = submit(engine, i, at, str(8 * scale))
    assert order.filled_quantity == 8 * scale
    ledger.open(8 * scale)
    compare(engine.snapshot(at), ledger, 80)
    return store, engine, stream, at, ledger


def book_step(engine, i, mono, delivery, price, size):
    _, book, batch = observation(
        i,
        mono=mono,
        delivery=delivery,
        bids=((str(price), str(size)),),
        asks=(("100", "128"),),
    )
    return deliver(engine, book, batch)


def restart(store, engine, stream, at, path, mode):
    saved = engine.checkpoint()
    run_id = engine.snapshot(at).run.run_id
    if mode == "reload":
        store.close()
        store = PaperStore(path)
    resumed = PaperEngine(
        (stream,), store, engine.source_id, run_id=run_id, archive_enabled=False
    )
    resumed.restore(saved)
    return store, resumed


def history(path, kind, sign, scale, ending, mode, *, replenish=False):
    store, engine, stream, at, ledger = start(path, kind, scale, sign)
    i = stream.instrument
    try:
        at = ClockReading(at.clock_id, 110, 110)
        engine.advance_time(at)
        payment = ledger.fund(80, F(sign, 100))
        compare(engine.snapshot(at), ledger, 80)
        equal(engine.snapshot(at).funding_payments[-1].amount, payment, "first payment")
        order = submit(engine, i, at, str(4 * scale), "sell", reduce_only=True)
        assert order.filled_quantity == 4 * scale
        ledger.close(4 * scale, 80)
        compare(engine.snapshot(at), ledger, 80)
        # Both funding signs change the share released by this ordinary close.
        assert ledger.collateral != ledger.margin
        at = book_step(engine, i, 200, 2, 40, 2 * scale)
        ledger.close(2 * scale, 40, protective=True)
        compare(engine.snapshot(at), ledger, 40)
        assert ledger.quantity == 2 * scale and ledger.liquidating
        assert ledger.profit(4 * scale, 40) < 0
        first = engine.snapshot(at).liquidations[-1]
        assert first.requested_quantity == 4 * scale
        assert first.filled_quantity == first.remaining_quantity == 2 * scale
        assert first.fill_id in {f.fill_id for f in engine.snapshot(at).fills}
        store, engine = restart(store, engine, stream, at, path, mode)
        compare(engine.snapshot(at), ledger, 40)
        if ending == "gap":
            _, book, batch = observation(
                i, mono=300, delivery=3, bids=(("40", "128"),), asks=(("100", "128"),)
            )
            gap = replace(
                batch.events[0],
                payload=Gap(
                    "scoped_solvency_loss", affected_streams=(stream.stream_id,)
                ),
            )
            later = deliver(engine, book, RecordedBatch(3, (gap,)))
            frozen = engine.snapshot(later)
            compare(frozen, ledger, 40, frozen=True)
            assert frozen.at == at and frozen.delivery_index == 2
            assert (
                len(frozen.funding_payments) == 1
            )  # Missing boundary 250 is NOT paid.
            store, engine = restart(store, engine, stream, later, path, mode)
            compare(engine.snapshot(later), ledger, 40, frozen=True)
            later = book_step(engine, i, 400, 4, 40, 128)
            compare(engine.snapshot(later), ledger, 40, frozen=True)
            with pytest.raises(PaperError, match="observation_gap"):
                engine.advance_time(later)
            with pytest.raises(PaperError, match="observation_gap"):
                submit(engine, i, later, "1")
            after = engine.snapshot(later)
            compare(after, ledger, 40, frozen=True)
            assert after.at == at and after.delivery_index == 2
            return
        if replenish:
            observe = engine._observe

            def forget_consumption(book, clock):
                # Behavioral fault: a fresh timestamp wrongly grants all old depth.
                engine._reservations.clear()
                observe(book, clock)

            engine._observe = forget_consumption
        at = book_step(engine, i, 210, 3, 40, 2 * scale)
        compare(engine.snapshot(at), ledger, 40)  # Minimal bad suffix: unchanged U.
        assert len(engine.snapshot(at).liquidations) == 1
        at = ClockReading(at.clock_id, 250, 250)
        engine.advance_time(at)
        payment = ledger.fund(40, F(sign, 100))
        compare(engine.snapshot(at), ledger, 40)
        snap = engine.snapshot(at)
        equal(snap.funding_payments[-1].amount, payment, "residual payment")
        assert snap.funding_payments[-1].quantity == 2 * scale
        assert snap.liquidations[-1].reasons == ("no_unreserved_depth",)
        engine.advance_time(at)
        compare(engine.snapshot(at), ledger, 40)
        # Clip consumed depth on decline, do not refill on unchanged observations.
        for delivery, size, taken in (
            (4, scale, 0),
            (5, scale, 0),
            (6, 2 * scale, scale),
            (7, 3 * scale, scale),
        ):
            at = book_step(engine, i, 300 + delivery, delivery, 40, size)
            if taken:
                ledger.close(taken, 40, protective=True)
                assert engine.snapshot(at).liquidations[-1].filled_quantity == taken
            compare(engine.snapshot(at), ledger, 40)
        assert ledger.quantity == 0 and ledger.debt > 0
        assert engine.snapshot(at).liquidations[-1].debt == ledger.debt
        order = submit(engine, i, at, "1")
        assert order.filled_quantity == 0 and "isolated_risk_frozen" in order.reasons
        compare(engine.snapshot(at), ledger, 40)
        store, engine = restart(store, engine, stream, at, path, mode)
        compare(engine.snapshot(at), ledger, 40)
        at = book_step(engine, i, 500, 8, 80, 128)
        compare(engine.snapshot(at), ledger, 80)
        order = submit(engine, i, at, "1")
        assert order.filled_quantity == 0 and "isolated_risk_frozen" in order.reasons
        compare(engine.snapshot(at), ledger, 80)
    finally:
        store.close()


@pytest.mark.parametrize("kind,sign,scale,ending,mode", PROFILES)
def test_generated_solvency_prefixes(tmp_path, kind, sign, scale, ending, mode):
    history(tmp_path / "ledger.sqlite", kind, sign, scale, ending, mode)


@pytest.mark.parametrize("kind", ("linear", "inverse"))
def test_unchanged_depth_mutation_and_nonzero_recovery_control(tmp_path, kind):
    # This control really closes additional exposure on increases, not a no-op.
    history(tmp_path / "control.sqlite", kind, 1, 1, "finish", "checkpoint")
    with pytest.raises(AssertionError, match="^quantity$"):
        history(
            tmp_path / "mutant.sqlite",
            kind,
            1,
            1,
            "finish",
            "checkpoint",
            replenish=True,
        )


@pytest.mark.parametrize("kind", ("linear", "inverse"))
def test_user_and_protective_fills_compete_for_same_native_depth(tmp_path, kind):
    path = tmp_path / "competing.sqlite"
    store, engine, stream, at, ledger = start(path, kind, 1, 1, shared=True)
    i = stream.instrument
    try:
        order = submit(engine, i, at, "4", "sell", reduce_only=True)
        assert order.filled_quantity == 4
        ledger.close(4, 80)
        compare(engine.snapshot(at), ledger, 80)
        at = ClockReading(at.clock_id, 150, 150)
        engine.advance_time(at)
        ledger.fund(80, F(2, 5))
        ledger.close(2, 80, protective=True)  # Six displayed minus user's four.
        compare(engine.snapshot(at), ledger, 80)
        assert engine.snapshot(at).liquidations[-1].filled_quantity == 2
        store, engine = restart(store, engine, stream, at, path, "reload")
        compare(engine.snapshot(at), ledger, 80)
        at = book_step(engine, i, 200, 2, 80, 6)
        compare(engine.snapshot(at), ledger, 80)
        at = book_step(engine, i, 300, 3, 80, 8)
        ledger.close(2, 80, protective=True)
        compare(engine.snapshot(at), ledger, 80)
        assert ledger.debt > 0 and ledger.quantity == 0
        # A retained-debt corruption must fail specifically, even with flat exposure.
        snap = engine.snapshot(at)
        corrupt = replace(
            snap, perpetual_positions=(replace(snap.perpetual_positions[0], debt=D(0)),)
        )
        with pytest.raises(AssertionError, match="^debt$"):
            compare(corrupt, ledger, 80)
        compare(snap, ledger, 80)
    finally:
        store.close()
