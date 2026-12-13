"""Finite, exact settlement ledgers; no venue, crash-recovery or p80 claims."""

from dataclasses import dataclass, field, replace
from decimal import Decimal
from fractions import Fraction as Q
from itertools import product
import os

import pytest

from src.workstation.paper import PaperEngine, PaperError, PaperOrderRequest, PaperStore
from src.workstation.perpetual import PaperFundingEvent, PaperFundingModel
from test_workstation_paper import deliver, observation
from test_workstation_paper_perpetual import config, instrument

D = Decimal


@dataclass
class Ledger:
    inverse: bool
    direction: int
    schedule: tuple
    through: int = 100
    mark: int = 0
    quantity: int = 0
    entry: int | None = None
    free: Q = Q(10000)
    margin: Q = Q(0)
    isolated: Q = Q(0)
    realized: Q = Q(0)
    fees: Q = Q(0)
    funding: Q = Q(0)
    payments: list = field(default_factory=list)
    fills: list = field(default_factory=list)

    def value(self, quantity, price):
        return Q(quantity * 100, price) if self.inverse else Q(quantity * price)

    def profit(self, quantity, price):
        assert self.entry is not None
        assert 0 < quantity <= self.quantity and price > 0
        if self.inverse:
            return self.direction * quantity * 100 * (Q(1, self.entry) - Q(1, price))
        return Q(self.direction * quantity * (price - self.entry))

    def advance(self, now, mark):
        # A strictly earlier boundary sees the held book; a book tied with the
        # boundary publishes first. Commands at that boundary execute afterwards.
        for wall, rate in self.schedule:
            if self.through < wall <= now and self.quantity:
                price = mark if wall == now else self.mark
                amount = self.direction * self.value(self.quantity, price) * rate
                self.isolated -= amount
                self.funding += amount
                self.payments.append(
                    (wall, rate, self.direction * self.quantity, price, amount)
                )
        self.through, self.mark = now, mark

    def trade(self, quantity, price, closing, delivery):
        fee = self.value(quantity, price) / 100
        if closing:
            share = Q(quantity, self.quantity)
            profit = self.profit(quantity, price)
            self.free += self.isolated * share + profit - fee
            self.isolated *= 1 - share
            self.margin *= 1 - share
            self.realized += profit
            self.quantity -= quantity
            if not self.quantity:
                self.entry = None
        else:
            # Leverage one; every open is flat -> two equal native portions.
            margin = self.value(quantity, price)
            self.free -= margin + fee
            self.isolated += margin
            self.margin += margin
            self.entry, self.quantity = price, quantity
        self.fees += fee
        side = self.direction * (-1 if closing else 1)
        quote = Q(quantity * 100 if self.inverse else quantity * price)
        self.fills.append((delivery, side, quantity, quote, fee))

    def obligation(self):
        unrealized = self.profit(self.quantity, self.mark) if self.quantity else Q(0)
        return {
            "quantity": self.direction * self.quantity,
            "entry_price": self.entry,
            "initial_margin": self.margin,
            "isolated_collateral": self.isolated,
            "realized_pnl": self.realized,
            "fees_paid": self.fees,
            "funding_paid": self.funding,
            "liquidation_fees_paid": Q(0),
            "debt": Q(0),
            "mark_price": self.mark if self.quantity else None,
            "unrealized_pnl": unrealized,
            "equity": self.isolated + unrealized,
            "maintenance_margin": self.value(self.quantity, self.mark) / 200,
            "shortfall": Q(0),
            "free": self.free,
            "payments": tuple(self.payments),
            "fills": tuple(self.fills),
        }


def check(engine, expected, label, settlement, *, fenced=False):
    snap = engine.snapshot(None)
    reasons = ("future_commands_fork_required",) if fenced else ()
    assert snap.reasons == reasons, f"{label}/reasons"
    assert not snap.liquidations, f"{label}/liquidations"
    assert not snap.positions, f"{label}/spot_inventory"
    assert len(snap.balances) == 1, f"{label}/settlement_balances"
    assert snap.balances[0].asset_id == settlement, f"{label}/settlement_asset"
    free = Q(snap.balances[0].available)
    # Funding is first deliberately: the injected double debit must fail here,
    # not merely at a redundant count/hash comparison.
    if expected["fills"]:
        assert len(snap.perpetual_positions) == 1, f"{label}/position"
        p = snap.perpetual_positions[0]
        assert Q(p.funding_paid) == expected["funding_paid"], f"{label}/funding_paid"
        valuation_fields = (
            "mark_price",
            "unrealized_pnl",
            "equity",
            "maintenance_margin",
            "shortfall",
        )
        economic = p
        if fenced:
            # The public projection masks valuations, not the actual cut's
            # economics. Mark this owner's held exposure/book without global
            # reasons, and compare it to the independently authored ledger.
            assert snap.at is not None, f"{label}/cut_clock"
            unmasked = engine._perpetual_snapshot(snap.at, ())
            assert len(unmasked) == 1, f"{label}/unmasked_position"
            economic = unmasked[0]
        for name, value in expected.items():
            if name in ("free", "payments", "fills"):
                continue
            actual = getattr(p, name)
            if fenced and name in valuation_fields:
                assert actual is None, f"{label}/{name}/masked"
            else:
                assert (None if actual is None else Q(actual)) == value, (
                    f"{label}/{name}"
                )
            if fenced:
                actual = getattr(economic, name)
                assert (None if actual is None else Q(actual)) == value, (
                    f"{label}/{name}/unmasked"
                )
        assert not p.liquidating and p.reasons == reasons, f"{label}/risk"
        assert not economic.liquidating and not economic.reasons, (
            f"{label}/economic_risk"
        )
        assert p.settlement_asset_id == settlement, f"{label}/position_asset"
        assert economic.settlement_asset_id == settlement, (
            f"{label}/economic_position_asset"
        )
        assert free + Q(p.isolated_collateral) - Q(p.debt) == (
            10000
            + Q(p.realized_pnl)
            - Q(p.fees_paid)
            - Q(p.liquidation_fees_paid)
            - Q(p.funding_paid)
        ), f"{label}/conservation"
        if economic.quantity:
            assert economic.equity > economic.maintenance_margin, f"{label}/safe_margin"
    else:
        assert not snap.perpetual_positions, f"{label}/no_exposure"
    assert free == expected["free"], f"{label}/free"
    payments = []
    for payment in snap.funding_payments:
        assert payment.mark_price is not None, f"{label}/funding_mark_known"
        assert payment.amount is not None, f"{label}/funding_amount_known"
        assert payment.mark_price > 0 and payment.quantity != 0, (
            f"{label}/funding_exposure"
        )
        payments.append(
            (
                payment.at.wall_ns,
                Q(payment.rate),
                Q(payment.quantity),
                Q(payment.mark_price),
                Q(payment.amount),
            )
        )
    assert tuple(payments) == expected["payments"], f"{label}/payments"
    for p in snap.funding_payments:
        assert p.at.mono_ns == p.at.wall_ns, f"{label}/anchor"
        assert p.settlement_asset_id == settlement and not p.reasons, (
            f"{label}/payment_asset"
        )
    fills = tuple(
        (
            f.delivery_index,
            1 if f.side == "buy" else -1,
            Q(f.quantity),
            Q(f.notional_quote),
            Q(f.fee_amount),
        )
        for f in snap.fills
    )
    assert fills == expected["fills"], f"{label}/fills"
    assert len(snap.orders) == len(fills), f"{label}/orders"
    for order, fill in zip(snap.orders, fills):
        assert order.status == "filled" and not order.remaining_quantity, (
            f"{label}/status"
        )
        assert Q(order.filled_quantity) == fill[2], f"{label}/filled_quantity"
    assert all(f.fee_asset_id == settlement for f in snap.fills), f"{label}/fee_asset"


def scenario(profile, *, opening=True):
    kind, direction, offset, mode, skew, polarity = profile
    i = instrument(kind)
    times = (100, 110 + offset, 120, 130, 140, 150, 170, 180)
    if mode == "periodic":
        schedule = tuple((t, Q(polarity, 100)) for t in range(110, 181, 10))
        model = PaperFundingModel(
            i.instrument_id,
            mode,
            "authored fixed interval",
            1,
            D(polarity) / 100,
            10,
            110,
        )
    else:
        schedule = tuple(
            (t, polarity * rate)
            for t, rate in (
                (110, Q(1, 100)),
                (120, Q(-1, 50)),
                (130, Q(1, 200)),
                (150, Q(-1, 100)),
                (170, Q(1, 50)),
                (180, Q(-1, 200)),
            )
        )
        model = PaperFundingModel(
            i.instrument_id,
            mode,
            "authored signed dated cash flows",
            1,
            events=tuple(
                PaperFundingEvent(t, D(r.numerator) / D(r.denominator))
                for t, r in schedule
            ),
        )
    ledger = Ledger(kind == "inverse", direction, schedule)
    steps = []
    for delivery, now in enumerate(times, 1):
        bid, ask = (
            ((80, 100) if direction > 0 else (100, 125))
            if delivery == 1
            else ((125, 200) if direction > 0 else (50, 80))
        )
        stream, book, batch = observation(
            i,
            mono=now,
            delivery=delivery,
            bids=((str(bid), "20"),),
            asks=((str(ask), "20"),),
        )
        wall = now if delivery == 1 else now + skew
        event = replace(batch.events[0], receive_wall_ns=wall)
        batch = replace(batch, events=(event,))
        book = replace(book, asof=replace(book.asof, receive_wall_ns=wall))
        ledger.advance(now, bid if direction > 0 else ask)
        before = ledger.obligation()
        command = None
        if opening and delivery in (1, 3, 5, 6, 8):
            closing = delivery in (3, 5, 8)
            quantity = 1 if delivery in (3, 5) else 2
            side = direction * (-1 if closing else 1)
            price = ask if side > 0 else bid
            command = PaperOrderRequest(
                i.instrument_id,
                "buy" if side > 0 else "sell",
                D(quantity),
                reduce_only=closing,
            )
            ledger.trade(quantity, price, closing, delivery)
        steps.append((book, batch, command, before, ledger.obligation()))
    return (
        stream,
        config(i, cash="10000", leverage="1", fee=".01", funding=model),
        steps,
    )


def exercise(path, profile, *, rebuild=True, limit=8, opening=True):
    stream, cfg, steps = scenario(profile, opening=opening)
    steps = steps[:limit]
    # Only authored command cuts determine the replay fence; do not infer it
    # from the engine's command cursor, revision or snapshot reasons.
    command_cuts = tuple(
        n for n, (_, _, command, _, _) in enumerate(steps, 1) if command is not None
    )
    settlement = stream.instrument.settlement.asset_id
    store = PaperStore(path)
    try:
        engine = PaperEngine(
            (stream,), store, "synthetic:funding-ledger", archive_enabled=False
        )
        for n, (book, batch, command, before, after) in enumerate(steps, 1):
            at = deliver(engine, book, batch)
            if n == 1:
                engine.configure(cfg, now=at, delivery_index=1)
            check(engine, before, f"original/D{n}/before", settlement)
            if command is not None:
                engine.submit(command, now=at, delivery_index=n)
            check(engine, after, f"original/D{n}", settlement)
            engine.advance_time(at)  # Same instant cannot settle the boundary twice.
            check(engine, after, f"repeat/D{n}", settlement)
        if not rebuild:
            return
        run = engine.snapshot(None).run
        assert run is not None
        run_id = run.run_id

        def replay(owner, start, phase):
            checkpoint = None
            for index in range(start, len(steps)):
                book, batch, _, _, expected = steps[index]
                at = deliver(owner, book, batch)
                fenced = any(cut > index + 1 for cut in command_cuts)
                check(
                    owner,
                    expected,
                    f"{phase}/D{index + 1}",
                    settlement,
                    fenced=fenced,
                )
                if fenced:
                    before_repeat = owner.snapshot(None)
                    with pytest.raises(
                        PaperError, match=r"^future_commands_fork_required$"
                    ):
                        owner.advance_time(at)
                    assert owner.snapshot(None) == before_repeat, (
                        f"{phase}-repeat/D{index + 1}/rejected_advance_unchanged"
                    )
                else:
                    owner.advance_time(at)
                check(
                    owner,
                    expected,
                    f"{phase}-repeat/D{index + 1}",
                    settlement,
                    fenced=fenced,
                )
                if index == 2:
                    # Rebuilt at the FINAL command revision, not patched bytes
                    # from an obsolete command history. Future commands stay unapplied.
                    checkpoint = owner.checkpoint()
            return checkpoint

        engine.reset()
        middle = replay(engine, 0, "reset")
        fresh = PaperEngine(
            (stream,), store, engine.source_id, run_id=run_id, archive_enabled=False
        )
        replay(fresh, 0, "reload")
        resumed = PaperEngine(
            (stream,), store, engine.source_id, run_id=run_id, archive_enabled=False
        )
        assert middle is not None
        resumed.restore(middle)
        check(
            resumed,
            steps[2][4],
            "restore/D3",
            settlement,
            fenced=any(cut > 3 for cut in command_cuts),
        )
        replay(resumed, 3, "continuation")
        # D6 reopens after a flat funding boundary at a skewed receive wall;
        # D7 distinguishes a skipped future boundary from a duplicate old one.
        check(engine, steps[-1][4], "original_owner_isolated", settlement)
    finally:
        store.close()


# Fast: 2 economics x 2 directions x 3 boundary offsets x 2 schedules = 24.
# Deep: the same Cartesian core x 3 wall skews x 2 rate polarities = 144.
CORE = tuple(
    product(("linear", "inverse"), (1, -1), (-1, 0, 1), ("events", "periodic"))
)
PROFILES = tuple(
    (*core, skew, polarity)
    for core in CORE
    for skew, polarity in (
        product((-80, 0, 900), (1, -1))
        if os.getenv("PHASE3_DEEP") == "1"
        else (((900, -80, 0)[core[2] + 1], 1),)
    )
)


@pytest.mark.parametrize("profile", PROFILES)
def test_interval_cash_flow_ledger(tmp_path, profile):
    exercise(tmp_path / "funding.sqlite", profile)


def test_double_funding_has_minimal_field_specific_witness(tmp_path, monkeypatch):
    profile = ("linear", 1, 0, "periodic", 900, 1)
    exercise(tmp_path / "positive.sqlite", profile, rebuild=False, limit=2)
    original = PaperEngine._apply_funding

    def double_funding(self, at, model, rate):
        original(self, at, model, rate)
        original(self, at, model, rate)

    monkeypatch.setattr(PaperEngine, "_apply_funding", double_funding)
    # Delete the boundary, or delete the opening exposure: neither can double-pay.
    exercise(tmp_path / "no-boundary.sqlite", profile, rebuild=False, limit=1)
    exercise(
        tmp_path / "no-open.sqlite", profile, rebuild=False, limit=2, opening=False
    )
    # Minimal open-two -> tied book/funding boundary: 2.50, not 5.00.
    with pytest.raises(AssertionError, match=r"original/D2/before/funding_paid"):
        exercise(tmp_path / "mutant.sqlite", profile, rebuild=False, limit=2)
