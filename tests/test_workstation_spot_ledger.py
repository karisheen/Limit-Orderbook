"""Synthetic bounded Paper conformance, not replay parity or execution evidence.

The oracle enumerates feasible price-priority prefixes in Fraction arithmetic;
no production sizing, fee, precision or accounting helper supplies expectations.
Fast: 72 adjacent-boundary + 12 fee-authority + 4 zero-fee histories, each
with four IOCs and one unchanged refresh (352 orders, 88 refreshes).
PHASE3_DEEP=1 extends boundary prefixes/rates: 144 + 12 + 4 histories
(640 orders, 160 refreshes), retaining every fast case. Separate hand witnesses
and fault reductions are not included in these generated-profile counts.

Domain: two three-level books, native lots 1/0.25, integer prices, immediate
market IOC buys/sells, dated quote fees, unchanged refreshes and reservations.
Words: b/s request one lot; B/S request total displayed lots plus one;
r delivers the unchanged book one nanosecond later on the synthetic clock.
Adjacent means one 0.00001 cash quantum or 0.01 native-lot inventory quantum.
Base-asset fees are supported by Paper, NOT wrong assets; they are excluded here.
Also excluded: p80 extremes/rounding, non-native orders, limits/minima, delays,
loss, reconstruction, derivatives, multiple instruments and persistence.
"""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal
from fractions import Fraction
from itertools import accumulate, product
import os
from pathlib import Path
from typing import Literal, ParamSpec

import pytest

from src.workstation import paper
from src.workstation.book import BookReducer
from src.workstation.costs import ExecutionEstimate, FeeSchedule, InventoryBalance
from src.workstation.events import (
    BookUpdate,
    LevelChange,
    SubscriptionKey,
    synthetic_envelope,
)
from src.workstation.instruments import AssetId, synthetic_instrument
from src.workstation.paper import (
    PaperConfig,
    PaperEngine,
    PaperFee,
    PaperOrder,
    PaperOrderRequest,
    PaperSnapshot,
    PaperStore,
)
from src.workstation.quality import ClockReading, EligibilityPolicy
from src.workstation.recording import RecordedBatch, StreamSpec
from src.workstation.replay import ReplayClock

D = Decimal
F = Fraction
Side = Literal["buy", "sell"]
FeeKind = Literal["quote", "implicit", "unknown", "future", "other"]
Levels = tuple[tuple[int, int], ...]
# Deliberately not in price order: the oracle sorts prices independently.
BOOKS: tuple[tuple[Levels, Levels, Fraction], ...] = (
    (((7, 1), (9, 2), (5, 1)), ((15, 1), (10, 1), (12, 2)), F(1)),
    (((6, 2), (10, 1), (8, 2)), ((13, 1), (16, 2), (11, 2)), F(1, 4)),
)
RESOURCE_REASONS = frozenset(
    (
        "unknown_fees",
        "fee_date_in_future",
        "unsupported_fee_asset",
        "insufficient_cash",
        "insufficient_inventory",
        "no_unreserved_depth",
    )
)


@dataclass(frozen=True)
class Case:
    book: int
    rate: Fraction
    cash: Fraction
    inventory: Fraction
    word: str
    fee_kind: FeeKind = "quote"


@dataclass(frozen=True)
class Outcome:
    side: Side
    requested: Fraction
    quantity: Fraction
    notional: Fraction
    fee: Fraction
    levels: tuple[tuple[int, Fraction, Fraction, Fraction], ...]
    refusal: tuple[str, ...]


@dataclass
class Ledger:
    cash: Fraction
    inventory: Fraction
    consumed: dict[tuple[Side, int], int] = field(default_factory=dict)
    orders: list[Outcome] = field(default_factory=list)


def _prices(case: Case, side: Side, ledger: Ledger) -> tuple[int, ...]:
    levels = BOOKS[case.book][0] if side == "sell" else BOOKS[case.book][1]
    return tuple(
        price
        for price, count in sorted(levels, reverse=side == "sell")
        for _ in range(count - ledger.consumed.get((side, price), 0))
    )


def _step(case: Case, ledger: Ledger, token: str, wall: int) -> None:
    side: Side = "buy" if token.lower() == "b" else "sell"
    lot = BOOKS[case.book][2]
    requested = 1 if token.islower() else sum(n for _, n in BOOKS[case.book][1]) + 1
    prices = _prices(case, side, ledger)[:requested]
    # Enumerating all cumulative prefixes is deliberately unlike Paper's
    # Decimal sizing and execution walk.
    gross = (F(0), *accumulate((F(p) * lot for p in prices)))
    refusal: tuple[str, ...] = ()
    if case.fee_kind == "unknown":
        refusal = ("unknown_fees",)
    elif case.fee_kind == "future" and wall < 2:
        refusal = ("fee_date_in_future",)
    elif case.fee_kind == "other":
        refusal = ("unsupported_fee_asset",)
    if refusal:
        count = 0
    else:
        count = max(
            n
            for n, notional in enumerate(gross)
            if (
                notional * (1 + case.rate) <= ledger.cash
                if side == "buy"
                else n * lot <= ledger.inventory
            )
        )
        if side == "buy" and gross[-1] * (1 + case.rate) > ledger.cash:
            refusal = ("insufficient_cash",)
        elif side == "sell" and requested * lot > ledger.inventory:
            refusal = ("insufficient_inventory",)
        elif not count:
            refusal = ("no_unreserved_depth",)
    taken = Counter(prices[:count])
    levels = tuple((p, n * lot, n * lot, p * n * lot) for p, n in taken.items())
    notional = gross[count]
    fee = notional * case.rate
    quantity = count * lot
    ledger.orders.append(
        Outcome(side, requested * lot, quantity, notional, fee, levels, refusal)
    )
    if side == "buy":
        ledger.cash -= notional + fee
        ledger.inventory += quantity
    else:
        ledger.cash += notional - fee
        ledger.inventory -= quantity
    for price, n in taken.items():
        key = side, price
        ledger.consumed[key] = ledger.consumed.get(key, 0) + n


def _decimal(value: Fraction) -> Decimal:
    # Fixture encoding only. Every value in this domain terminates well below
    # the ordinary Decimal context; expected arithmetic remains Fraction-only.
    return D(value.numerator) / D(value.denominator)


class LedgerMismatch(AssertionError):
    def __init__(
        self, prefix: str, differences: dict[str, tuple[object, object]]
    ) -> None:
        self.prefix = prefix
        self.differences = differences
        super().__init__(f"original {prefix!r}: {differences!r}")


def _compare(
    case: Case,
    ledger: Ledger,
    engine: PaperEngine,
    snapshot: PaperSnapshot,
    schedule: FeeSchedule,
    prefix: str,
) -> None:
    orders = ledger.orders
    fills = [order for order in orders if order.quantity]
    balances = {str(item.asset_id): F(item.available) for item in snapshot.balances}
    expected: dict[str, object] = {
        "orders.requested": tuple(o.requested for o in orders),
        "orders.side": tuple(o.side for o in orders),
        "orders.filled": tuple(o.quantity for o in orders),
        "orders.remaining": tuple(o.requested - o.quantity for o in orders),
        "orders.status": tuple(
            "filled"
            if o.quantity == o.requested
            else "partial"
            if o.quantity
            else "cancelled"
            for o in orders
        ),
        "orders.refusal": tuple(o.refusal for o in orders),
        "fills.quantity": tuple(o.quantity for o in fills),
        "fills.notional": tuple(o.notional for o in fills),
        "fills.fee": tuple(o.fee for o in fills),
        "fills.levels": tuple(o.levels for o in fills),
        "fills.schedule": (schedule,) * len(fills),
        "fills.fee_asset": ("USD",) * len(fills),
        "balances.cash": ledger.cash,
        "balances.inventory": ledger.inventory,
        "consumption": {
            key: n * BOOKS[case.book][2] for key, n in ledger.consumed.items()
        },
    }
    actual: dict[str, object] = {
        "orders.requested": tuple(F(o.request.quantity) for o in snapshot.orders),
        "orders.side": tuple(o.request.side for o in snapshot.orders),
        "orders.filled": tuple(F(o.filled_quantity) for o in snapshot.orders),
        "orders.remaining": tuple(F(o.remaining_quantity) for o in snapshot.orders),
        "orders.status": tuple(o.status for o in snapshot.orders),
        "orders.refusal": tuple(
            tuple(r for r in o.reasons if r in RESOURCE_REASONS)
            for o in snapshot.orders
        ),
        "fills.quantity": tuple(F(f.quantity) for f in snapshot.fills),
        "fills.notional": tuple(F(f.notional_quote) for f in snapshot.fills),
        "fills.fee": tuple(F(f.fee_amount) for f in snapshot.fills),
        "fills.levels": tuple(
            tuple(
                (
                    F(level.price),
                    F(level.native_quantity),
                    F(level.base_quantity),
                    F(level.notional_quote),
                )
                for level in fill.consumed_levels
            )
            for fill in snapshot.fills
        ),
        "fills.schedule": tuple(f.fees for f in snapshot.fills),
        "fills.fee_asset": tuple(str(f.fee_asset_id) for f in snapshot.fills),
        "balances.cash": balances["USD"],
        "balances.inventory": balances["BTC"],
        "consumption": {
            (r.side, F(r.price)): F(r.consumed) for r in engine._reservations.values()
        },
    }
    differences = {
        key: (value, actual[key])
        for key, value in expected.items()
        if value != actual[key]
    }
    if differences:
        raise LedgerMismatch(prefix, differences)


def _run(case: Case, engine_type: type[PaperEngine] = PaperEngine) -> PaperSnapshot:
    bids, asks, lot = BOOKS[case.book]
    instrument = synthetic_instrument(tick_size="1", lot_size=str(_decimal(lot)))
    key = SubscriptionKey.for_instrument(instrument, depth=3)
    reducer = BookReducer(instrument, key, segment_id="synthetic-segment")
    changes = tuple(
        LevelChange(side, D(price), _decimal(n * lot))
        for side, levels in (("bid", bids), ("ask", asks))
        for price, n in levels
    )
    first = synthetic_envelope(
        instrument,
        BookUpdate("snapshot", changes, 3),
        key=key,
        mono_ns=1,
        receive_wall_ns=1,
        ordinal=1,
    )
    stream = StreamSpec(first.stream_id, instrument, key, "synthetic-v1", "spot-ledger")
    asset = None if case.fee_kind == "implicit" else instrument.quote.asset_id
    if case.fee_kind == "other":
        asset = AssetId("OTHER")
    schedule = (
        FeeSchedule()
        if case.fee_kind == "unknown"
        else FeeSchedule(
            _decimal(case.rate),
            asset,
            "synthetic dated quote-fee assumption",
            2 if case.fee_kind == "future" else 1,
        )
    )
    config = PaperConfig(
        (
            InventoryBalance(
                instrument.venue, instrument.quote.asset_id, _decimal(case.cash)
            ),
            InventoryBalance(
                instrument.venue, instrument.base.asset_id, _decimal(case.inventory)
            ),
        ),
        (PaperFee(instrument.instrument_id, schedule),),
        policy=EligibilityPolicy(max_age_ns=1000),
    )
    store = PaperStore(Path(":memory:"))
    try:
        engine = engine_type(
            (stream,), store, "synthetic:spot-ledger", archive_enabled=False
        )
        clock = ReplayClock()
        clock.advance(first)
        book = reducer.apply((first,)).book
        assert book is not None
        engine.on_batch(RecordedBatch(1, (first,)), (book,), clock)
        now = ClockReading(first.clock_id, 1, 1)
        engine.configure(config, now=now, delivery_index=1, books=(book,))
        ledger = Ledger(case.cash, case.inventory)
        snapshot = engine.snapshot(None)
        _compare(case, ledger, engine, snapshot, schedule, "")
        delivery = 1
        for index, token in enumerate(case.word, 1):
            if token == "r":
                delivery += 1
                event = synthetic_envelope(
                    instrument,
                    BookUpdate("snapshot", changes, 3),
                    key=key,
                    mono_ns=delivery,
                    receive_wall_ns=delivery,
                    ordinal=delivery,
                )
                book = reducer.apply((event,)).book
                assert book is not None
                clock.advance(event)
                engine.on_batch(RecordedBatch(delivery, (event,)), (book,), clock)
                now = ClockReading(event.clock_id, delivery, delivery)
            else:
                # Commands derive from the input word, not predicted fills or
                # predicted balances. Only observations enter the comparison.
                side = "buy" if token.lower() == "b" else "sell"
                count = 1 if token.islower() else sum(n for _, n in asks) + 1
                engine.submit(
                    PaperOrderRequest(
                        instrument.instrument_id, side, _decimal(count * lot)
                    ),
                    now=now,
                    delivery_index=delivery,
                )
                _step(case, ledger, token, delivery)
            snapshot = engine.snapshot(None)
            _compare(case, ledger, engine, snapshot, schedule, case.word[:index])
        return snapshot
    finally:
        store.close()


def _cases() -> tuple[Case, ...]:
    deep = os.environ.get("PHASE3_DEEP") == "1"
    rates = (F(1, 100), F(1, 40), F(1, 200)) if deep else (F(1, 100), F(1, 40))
    cases: list[Case] = []
    for book, rate, side, count, offset in product(
        range(2),
        rates,
        ("buy", "sell"),
        range(1, 5 if deep else 4),
        (-1, 0, 1),
    ):
        lot = BOOKS[book][2]
        template = Case(book, rate, F(0), F(0), "")
        if side == "buy":
            cost = (
                sum(_prices(template, "buy", Ledger(F(0), F(0)))[:count])
                * lot
                * (1 + rate)
            )
            cash, inventory, word = cost + F(offset, 100000), F(0), "BBrSB"
        else:
            cash, inventory, word = F(0), count * lot + offset * lot / 100, "SSrBS"
        cases.append(Case(book, rate, cash, inventory, word))
    fee_kinds: tuple[FeeKind, ...] = ("unknown", "future", "other")
    for book, reverse, fee_kind in product(range(2), (False, True), fee_kinds):
        cases.append(
            Case(
                book,
                F(1, 100),
                F(100),
                F(4),
                "SBrSB" if reverse else "BSrBS",
                fee_kind,
            )
        )
    for book, reverse in product(range(2), (False, True)):
        cases.append(
            Case(book, F(0), F(100), F(4), "SSrBS" if reverse else "BBrSB", "implicit")
        )
    return tuple(cases)


@pytest.mark.parametrize("case", _cases())
def test_generated_spot_histories(case: Case) -> None:
    _run(case)


def test_hand_computed_multilevel_fee_and_consumption_witness() -> None:
    # B consumes 10x1 + 12x2 + 15x1; unchanged r cannot replenish it.
    snapshot = _run(Case(0, F(1, 100), F(101, 2), F(0), "BrBS", "implicit"))
    assert tuple(o.filled_quantity for o in snapshot.orders) == (D(4), D(0), D(4))
    assert tuple(f.notional_quote for f in snapshot.fills) == (D(49), D(30))
    assert tuple(f.fee_amount for f in snapshot.fills) == (D("0.49"), D("0.30"))
    assert {str(b.asset_id): b.available for b in snapshot.balances} == {
        "USD": D("30.71"),
        "BTC": D(0),
    }


def test_future_fee_becomes_usable_at_its_exact_date() -> None:
    snapshot = _run(Case(0, F(1, 100), F(100), F(0), "brb", "future"))
    assert tuple(o.filled_quantity for o in snapshot.orders) == (D(0), D(1))
    assert snapshot.fills[0].at.wall_ns == 2
    assert snapshot.fills[0].fee_amount == D("0.10")


P = ParamSpec("P")


def _omit_fee(
    function: Callable[P, ExecutionEstimate],
) -> Callable[P, ExecutionEstimate]:
    def changed(*args: P.args, **kwargs: P.kwargs) -> ExecutionEstimate:
        return replace(function(*args, **kwargs), fee_amount=D(0))

    return changed


class AdmitUnaffordableLot(PaperEngine):
    """Test-only admission credit, withdrawn after the real execution posts.

    A 0.00001 shortfall wrongly becomes one affordable lot. Withdrawing the
    credit exposes the negative actual ledger rather than gifting real capital.
    """

    def _execute(self, order: PaperOrder) -> None:
        if order.request.side != "buy":
            super()._execute(order)
            return
        instrument = self._metadata[order.request.instrument_id]
        key = instrument.venue, instrument.quote.asset_id
        credit = D("0.00001")
        self._balances[key] += credit
        try:
            super()._execute(order)
        finally:
            self._balances[key] -= credit


def _reduce(
    case: Case, field_name: str, engine_type: type[PaperEngine] = PaperEngine
) -> str:
    word = case.word
    while True:
        for index in range(len(word)):
            candidate = word[:index] + word[index + 1 :]
            try:
                _run(replace(case, word=candidate), engine_type)
            except LedgerMismatch as failure:
                if field_name in failure.differences:
                    word = candidate
                    break
        else:
            return word


@pytest.mark.parametrize(
    "word,inventory,minimal", [("rbb", F(0), "b"), ("rss", F(2), "s")]
)
def test_omitted_quote_fee_fails_fee_and_cash_fields(
    monkeypatch: pytest.MonkeyPatch,
    word: str,
    inventory: Fraction,
    minimal: str,
) -> None:
    case = Case(0, F(1, 100), F(100), inventory, word)
    _run(case)
    monkeypatch.setattr(paper, "_walk", _omit_fee(paper._walk))
    assert _reduce(case, "fills.fee") == minimal
    _run(replace(case, word=""))  # Empty word passes: one-token witness is minimal.
    with pytest.raises(LedgerMismatch) as caught:
        _run(replace(case, word=minimal))
    failure = caught.value
    fee = F(1, 10) if minimal == "b" else F(9, 100)
    assert failure.prefix == minimal
    assert failure.differences["fills.fee"] == ((fee,), (F(0),))
    expected, actual = failure.differences["balances.cash"]
    assert isinstance(expected, Fraction) and isinstance(actual, Fraction)
    assert actual - expected == fee
    assert "orders.filled" not in failure.differences
    assert "consumption" not in failure.differences


def test_extra_unaffordable_lot_fails_quantity_cash_and_consumption_fields() -> None:
    case = Case(0, F(1, 100), F(101, 10) - F(1, 100000), F(0), "rbsb")
    _run(case)
    assert _reduce(case, "orders.filled", AdmitUnaffordableLot) == "b"
    _run(replace(case, word=""), AdmitUnaffordableLot)
    with pytest.raises(LedgerMismatch) as caught:
        _run(replace(case, word="b"), AdmitUnaffordableLot)
    failure = caught.value
    assert failure.prefix == "b"
    assert failure.differences["orders.filled"] == ((F(0),), (F(1),))
    assert failure.differences["balances.cash"] == (case.cash, -F(1, 100000))
    assert failure.differences["consumption"] == ({}, {("buy", F(10)): F(1)})
