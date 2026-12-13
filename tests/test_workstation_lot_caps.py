"""Synthetic native spot caps: exact feasibility is not rounded money output.

Fast/deep profiles have 12 directed cap, 18 equality/boundary, 48/384 seeded
cap, 6 single-level product, 4 prefunded pair, 2 rounded-output, 3 sensitivity,
4 linear minimum/budget and 2 control cases: 99/435 pytest cases.
PHASE3_DEEP=1 extends the fixed seed from 8 to 64 books.
Each seeded book has two levels; quantities are never expanded into lots.
Excluded: inverse valuation, FX, non-quote fees, Paper execution, stale evidence
and arbitrary native precision. No live inputs.
"""

from dataclasses import dataclass
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
import os
from random import Random

import pytest

from src.workstation.book import Book
from src.workstation.costs import (
    ExecutionEstimate,
    FeeSchedule,
    InventoryBalance,
    compare_pair,
    walk_book,
)
from src.workstation.instruments import AssetId, Instrument, OrderConstraints
from src.workstation.precision import DERIVED_DECIMAL_POLICY, decimal
from src.workstation.quality import ClockReading
from test_workstation_costs import FREE, POLICY, fixture

D = Decimal
Levels = tuple[tuple[Decimal, Decimal], ...]
P80 = Context(prec=80, rounding=ROUND_HALF_EVEN)
NATIVE38 = Context(prec=38, rounding=ROUND_HALF_EVEN)
LOT = D("1e-38")
WITNESS: Levels = ((D("2e-38"), LOT), (D("100"), D("100")))


@dataclass(frozen=True)
class NativeCase:
    lot: Decimal
    levels: Levels
    bulk_cost: Decimal


def _adjacent(value: Decimal, direction: int, context: Context) -> Decimal:
    if direction < 0:
        return context.next_minus(value)
    if direction > 0:
        return context.next_plus(value)
    return value


def _native_book(
    levels: Levels,
    lot: Decimal,
    side: str,
    *,
    constraints: OrderConstraints = OrderConstraints(),
) -> tuple[Instrument, Book, ClockReading]:
    ordered = tuple(sorted(levels, reverse=side == "sell"))
    with localcontext(P80):
        opposite = (
            ((D("1e-38"), lot),) if side == "buy" else ((ordered[0][0] * 2, lot),)
        )
    bids, asks = (opposite, ordered) if side == "buy" else (ordered, opposite)
    instrument, book, now = fixture(
        bids=tuple((str(price), str(quantity)) for price, quantity in bids),
        asks=tuple((str(price), str(quantity)) for price, quantity in asks),
        tick_size="1e-38",
        lot_size=str(lot),
        constraints=constraints,
        execution_access="available",
    )
    # Admission is part of the witness: neither a crossed/empty rejected snapshot
    # nor a standalone 2e-76 native price would establish the cap counterexample.
    for price, quantity in bids + asks:
        instrument.validate_price(price)
        instrument.validate_quantity(quantity)
    assert tuple((level.price, level.quantity) for level in book.bids) == bids
    assert tuple((level.price, level.quantity) for level in book.asks) == asks
    return instrument, book, now


def _prefix_certificate(
    levels: Levels,
    lot: Decimal,
    consumed: Levels,
    cap: Fraction,
    *,
    base_cap: Fraction | None = None,
) -> Fraction:
    """Check a certificate, not a second sizing/walking implementation.

    Positive prices make a legal prefix uniquely maximal iff its exact cost
    fits and its very next lot does not. Fraction arithmetic never rounds a cap.
    """
    assert len(consumed) <= len(levels), "prefix contains nonexistent depth"
    cash = Fraction(0)
    quantity = Fraction(0)
    next_price: Decimal | None = None
    for index, (price, take) in enumerate(consumed):
        native_price, available = levels[index]
        assert price == native_price, "prefix skipped price priority"
        units = Fraction(take) / Fraction(lot)
        assert units.denominator == 1 and units > 0, "nonpositive or fractional lot"
        assert take <= available, "consumed beyond displayed depth"
        assert take == available or index == len(consumed) - 1, "prefix skipped depth"
        cash += Fraction(price) * Fraction(take)
        quantity += Fraction(take)
        if take < available:
            next_price = price
    if next_price is None and len(consumed) < len(levels):
        next_price = levels[len(consumed)][0]
    witness = (levels, lot, consumed, cap, cash, next_price, base_cap)
    assert cash <= cap, ("unaffordable prefix", witness)
    assert base_cap is None or quantity <= base_cap, ("base cap exceeded", witness)
    if next_price is not None:
        next_cost = cash + Fraction(next_price) * Fraction(lot)
        next_quantity = quantity + Fraction(lot)
        assert next_cost > cap or (base_cap is not None and next_quantity > base_cap), (
            "nonmaximal prefix",
            witness,
            next_cost,
        )
    return cash


def _actual_certificate(
    estimate: ExecutionEstimate,
    levels: Levels,
    lot: Decimal,
    cap: Fraction,
    *,
    base_cap: Fraction | None = None,
) -> Fraction:
    assert estimate.eligibility.eligible, estimate.reasons
    assert "invalid_native_level" not in estimate.reasons
    consumed = tuple(
        (item.price, item.native_quantity) for item in estimate.consumed_levels
    )
    quantity = sum((Fraction(take) for _, take in consumed), Fraction(0))
    assert Fraction(estimate.filled_native_quantity) == quantity
    assert Fraction(estimate.filled_base_quantity) == quantity
    return _prefix_certificate(levels, lot, consumed, cap, base_cap=base_cap)


def _check_cap(case: NativeCase, side: str, direction: int, kind: str) -> None:
    cap = _adjacent(case.bulk_cost, direction, P80 if kind == "budget" else NATIVE38)
    constraints = (
        OrderConstraints(max_notional=cap, min_notional_currency=AssetId("USD"))
        if kind == "max_notional"
        else OrderConstraints()
    )
    instrument, book, now = _native_book(
        case.levels, case.lot, side, constraints=constraints
    )
    levels = tuple(sorted(case.levels, reverse=side == "sell"))
    with localcontext(P80):
        full_quantity = sum((quantity for _, quantity in levels), D(0))
    estimate = walk_book(
        book,
        instrument,
        side,
        quote_budget=cap if kind == "budget" else None,
        base_quantity=full_quantity if kind == "max_notional" else None,
        fees=FREE,
        policy=POLICY,
        now=now,
    )
    _actual_certificate(estimate, levels, case.lot, Fraction(cap))


@pytest.mark.parametrize("kind", ("budget", "max_notional"))
@pytest.mark.parametrize("side", ("buy", "sell"))
@pytest.mark.parametrize("direction", (-1, 0, 1))
def test_two_e_minus_76_plus_10000_native_cap(
    kind: str, side: str, direction: int
) -> None:
    # At cap 10000: buy takes (tiny lot, 100 - lot); sell takes only 100.
    # The extra tiny cost must not be erased by a rounded feasibility guard.
    _check_cap(NativeCase(LOT, WITNESS, D("10000")), side, direction, kind)


_EQUALITY_CASES = (
    NativeCase(LOT, ((D("2e-38"), LOT),), D("2e-76")),
    NativeCase(LOT, ((D("100"), D("100")),), D("10000")),
    # Unlike 10000 + 2e-76, this exact two-level total fits p80.
    NativeCase(
        LOT, ((D("5e-37"), LOT), (D("100"), D("100"))), D("10000." + "0" * 74 + "5")
    ),
)


@pytest.mark.parametrize("case", _EQUALITY_CASES, ids=("tiny", "bulk", "exact-sum"))
@pytest.mark.parametrize("side", ("buy", "sell"))
@pytest.mark.parametrize("direction", (-1, 0, 1))
def test_representable_equality_and_adjacent_caps(
    case: NativeCase, side: str, direction: int
) -> None:
    _check_cap(case, side, direction, "budget")


def _seeded_cases() -> tuple[NativeCase, ...]:
    rng = Random(420076)
    cases: list[NativeCase] = []
    for _ in range(64 if os.environ.get("PHASE3_DEEP") == "1" else 8):
        lot = D(f"1e-{rng.randrange(35, 39)}")
        cheap = D(f"{rng.randrange(2, 10)}e-{rng.randrange(35, 39)}")
        bulk = D(f"1e{rng.randrange(2, 13)}")
        quantity = D(rng.randrange(1, 101))
        with localcontext(P80):
            cost = bulk * quantity
        cases.append(NativeCase(lot, ((cheap, lot), (bulk, quantity)), cost))
    return tuple(cases)


@pytest.mark.parametrize("case", _seeded_cases(), ids=lambda case: str(case))
@pytest.mark.parametrize("side", ("buy", "sell"))
@pytest.mark.parametrize("direction", (-1, 0, 1))
def test_seeded_finite_extreme_lots(
    case: NativeCase, side: str, direction: int
) -> None:
    _check_cap(case, side, direction, "budget")


@pytest.mark.parametrize("side", ("buy", "sell"))
@pytest.mark.parametrize("direction", (-1, 0, 1))
def test_single_level_product_rounding_cannot_admit_an_extra_lot(
    side: str, direction: int
) -> None:
    # A separate one-level fault: multiplication, not accumulation, hides
    # 1e-76. Exact maximum at cap is 100000; 100000 + lot is unaffordable.
    # Native source depth is valid even though a partial fill has >38 digits.
    price = D("0.1" + "0" * 36 + "1")
    with localcontext(P80):
        cap = D("10000") + D("1e-33") + D("1e-39")
    _check_cap(NativeCase(LOT, ((price, D("100001")),), cap), side, direction, "budget")


def test_declared_p80_control_is_not_an_exact_affordability_oracle() -> None:
    exact = Fraction(D("2e-38")) * Fraction(LOT) + Fraction(10000)
    with localcontext(P80):
        rounded = D("2e-38") * LOT + D("10000")
    assert rounded == D("10000")
    assert exact > Fraction(rounded)
    assert exact - Fraction(rounded) == Fraction(D("2e-76"))


@pytest.mark.parametrize("side", ("buy", "sell"))
def test_unconstrained_notional_output_obeys_declared_p80_not_exact_sum(
    side: str,
) -> None:
    instrument, book, now = _native_book(WITNESS, LOT, side)
    levels = tuple(sorted(WITNESS, reverse=side == "sell"))
    with localcontext(P80):
        quantity = D(100) + LOT
        reported = sum((price * take for price, take in levels), D(0))
    estimate = walk_book(
        book,
        instrument,
        side,
        base_quantity=quantity,
        fees=FREE,
        policy=POLICY,
        now=now,
    )
    exact = sum(
        (Fraction(price) * Fraction(take) for price, take in levels), Fraction(0)
    )
    _actual_certificate(estimate, levels, LOT, exact, base_cap=Fraction(quantity))
    assert estimate.notional_quote == reported == D("10000")
    assert Fraction(estimate.notional_quote) < exact


@pytest.mark.parametrize("rounded_shortfall", (False, True))
def test_linear_minimum_uses_exact_native_triple(rounded_shortfall: bool) -> None:
    with localcontext(P80):
        price = D(1) - D("1e-22") if rounded_shortfall else D(1)
        multiplier = D(1) + D("1e-22") if rounded_shortfall else D(1)
        native = D(1000000) + LOT if rounded_shortfall else D(1000000)
        base = native * multiplier
        reported = base * price
    exact = Fraction(price) * Fraction(native) * Fraction(multiplier)
    assert exact == Fraction(1000000) - (
        Fraction(D("1e-82")) if rounded_shortfall else 0
    )
    assert reported == D(1000000)
    instrument, book, now = fixture(
        bids=((str(price), "1000001"),),
        asks=(("2", "1000001"),),
        tick_size="1e-38",
        lot_size=str(LOT),
        market_type="perpetual",
        quantity_unit="contracts",
        contract_multiplier=multiplier,
        contract_value_currency="BTC",
        execution_access="available",
        constraints=OrderConstraints(
            min_notional=D(1000000), min_notional_currency=AssetId("USD")
        ),
    )
    for level in book.bids + book.asks:
        instrument.validate_price(level.price)
        instrument.validate_quantity(level.quantity)
    estimate = walk_book(
        book, instrument, "sell", base_quantity=base, fees=FREE, policy=POLICY, now=now
    )
    assert estimate.eligibility.eligible, estimate.reasons
    assert ("below_order_minimum" in estimate.reasons) == rounded_shortfall
    if rounded_shortfall:
        assert not estimate.consumed_levels
        assert estimate.filled_native_quantity == estimate.notional_quote == 0
    else:
        assert estimate.filled_native_quantity == native
        assert estimate.notional_quote == reported


@pytest.mark.parametrize("tiny_prefix", (False, True))
def test_linear_quote_budget_uses_native_contract_value(tiny_prefix: bool) -> None:
    levels = WITNESS if tiny_prefix else WITNESS[1:]
    multiplier, cap = D(2), D(20000)
    instrument, book, now = fixture(
        bids=(("1e-38", str(LOT)),),
        asks=tuple((str(price), str(quantity)) for price, quantity in levels),
        tick_size="1e-38",
        lot_size=str(LOT),
        market_type="perpetual",
        quantity_unit="contracts",
        contract_multiplier=multiplier,
        contract_value_currency="BTC",
        execution_access="available",
    )
    for level in book.bids + book.asks:
        instrument.validate_price(level.price)
        instrument.validate_quantity(level.quantity)
    full = sum((Fraction(p) * Fraction(q) * 2 for p, q in levels), Fraction(0))
    assert full == Fraction(cap) + (Fraction(D("4e-76")) if tiny_prefix else 0)
    with localcontext(P80):
        assert sum((p * q * multiplier for p, q in levels), D(0)) == cap
        expected = (
            ((D("2e-38"), LOT), (D(100), D(100) - LOT)) if tiny_prefix else levels
        )
    estimate = walk_book(
        book, instrument, "buy", quote_budget=cap, fees=FREE, policy=POLICY, now=now
    )
    assert estimate.eligibility.eligible, estimate.reasons
    consumed = tuple(
        (item.price, item.native_quantity) for item in estimate.consumed_levels
    )
    assert consumed == expected
    _prefix_certificate(levels, LOT, consumed, Fraction(cap) / 2)
    assert estimate.filled_native_quantity == D(100)
    assert estimate.filled_base_quantity == D(200)
    with localcontext(P80):
        assert estimate.notional_quote == sum(
            (q * multiplier * p for p, q in expected), D(0)
        )


@pytest.mark.parametrize("fault", ("overspend", "underfill", "skip-priority"))
def test_exact_certificate_rejects_behavioral_faults(fault: str) -> None:
    consumed: Levels
    if fault == "overspend":
        consumed, message = WITNESS, "unaffordable prefix"
    elif fault == "underfill":
        consumed, message = WITNESS[:1], "nonmaximal prefix"
    else:
        consumed, message = WITNESS[1:], "prefix skipped price priority"
    with pytest.raises(AssertionError, match=message):
        _prefix_certificate(WITNESS, LOT, consumed, Fraction(10000))


def test_direct_tiny_native_input_and_unrepresentable_exact_cap_are_invalid() -> None:
    # The lot COST is admissible; using it as a native price is not (exponent -76).
    with pytest.raises(ValueError, match="precision/exponent"):
        decimal(D("2e-76"), positive=True)
    # An exact equality cap here needs 81 significant digits, beyond derived p80.
    exact_cap = D("10000." + "0" * 75 + "2")
    with pytest.raises(ValueError, match="precision/exponent"):
        decimal(exact_cap, policy=DERIVED_DECIMAL_POLICY)


@pytest.mark.parametrize("direction", (-1, 0, 1))
def test_prefunded_spot_pair_includes_quote_fee_in_exact_cash_cap(
    direction: int,
) -> None:
    bi, bb, now = _native_book(WITNESS, LOT, "buy")
    si, sb, _ = fixture(
        "b",
        bids=(("101", "101"),),
        asks=(("102", "101"),),
        tick_size="1e-38",
        lot_size="1e-38",
        execution_access="available",
    )
    for level in sb.bids + sb.asks:
        si.validate_price(level.price)
        si.validate_quantity(level.quantity)
    cash = _adjacent(D("10100"), direction, NATIVE38)
    fees = FeeSchedule(
        D("0.01"), provenance="synthetic dated quote fee", asof_wall_ns=1
    )
    inventory = (
        InventoryBalance(bi.venue, bi.quote.asset_id, cash, asof=now),
        InventoryBalance(si.venue, si.base.asset_id, D("101"), asof=now),
    )
    estimate = compare_pair(
        bb,
        bi,
        sb,
        si,
        base_quantity=D("101"),
        buy_fees=fees,
        sell_fees=fees,
        policy=POLICY,
        now=now,
        inventory=inventory,
    )
    factor = Fraction(101, 100)
    buy_cost = _actual_certificate(
        estimate.buy, WITNESS, LOT, Fraction(cash) / factor, base_cap=Fraction(101)
    )
    common = Fraction(estimate.feasible_base_quantity)
    assert common == Fraction(estimate.buy.filled_base_quantity)
    assert common == Fraction(estimate.sell.filled_base_quantity)
    assert common <= Fraction(101)
    sell_cost = _actual_certificate(
        estimate.sell, ((D("101"), D("101")),), LOT, Fraction(10201), base_cap=common
    )
    # Independent prefunded ledger: fee omission changes the buy debit and can
    # admit a lot that the fee-inclusive cash cap forbids. Sell fees reduce cash,
    # never the prefunded base balance for a quote-denominated schedule.
    assert Fraction(cash) - buy_cost * factor >= 0
    assert Fraction(101) - common >= 0
    assert estimate.sell.fee_amount is not None
    assert Fraction(estimate.sell.fee_amount) == sell_cost / 100
    with localcontext(P80):
        assert estimate.buy.fee_amount == estimate.buy.notional_quote * D("0.01")
        assert estimate.sell.fee_amount == estimate.sell.notional_quote * D("0.01")
    assert estimate.eligible and estimate.execution_eligible, estimate.reasons


def test_prefunded_fee_division_rounding_cannot_admit_next_lot() -> None:
    price = D("0." + "6" * 36 + "7")
    levels = ((price, LOT), (D(1), D(10007)))
    cash, factor = D(10507), Fraction(21, 20)
    candidate = ((price, LOT), (D(1), D("10006." + "6" * 38)))
    candidate_cost = sum((Fraction(p) * Fraction(q) for p, q in candidate), Fraction(0))
    assert candidate_cost * factor - Fraction(cash) == Fraction(D("3.5e-76"))
    with localcontext(P80):
        rounded_gross = cash / D("1.05")
        funded = ((price, LOT), (D(1), candidate[1][1] - LOT))
    assert Fraction(rounded_gross) == candidate_cost
    _prefix_certificate(levels, LOT, candidate, Fraction(rounded_gross))
    with pytest.raises(AssertionError, match="unaffordable prefix"):
        _prefix_certificate(levels, LOT, candidate, Fraction(cash) / factor)
    bi, bb, now = _native_book(levels, LOT, "buy")
    si, sb, _ = fixture(
        "b",
        bids=(("2", "10007"),),
        asks=(("3", "10007"),),
        tick_size="1e-38",
        lot_size=str(LOT),
        execution_access="available",
    )
    fees = FeeSchedule(
        D("0.05"), provenance="synthetic dated quote fee", asof_wall_ns=1
    )
    estimate = compare_pair(
        bb,
        bi,
        sb,
        si,
        base_quantity=D(10007),
        buy_fees=fees,
        sell_fees=fees,
        policy=POLICY,
        now=now,
        inventory=(
            InventoryBalance(bi.venue, bi.quote.asset_id, cash, asof=now),
            InventoryBalance(si.venue, si.base.asset_id, D(10007), asof=now),
        ),
    )
    assert (
        tuple(
            (item.price, item.native_quantity) for item in estimate.buy.consumed_levels
        )
        == funded
    )
    cost = _actual_certificate(estimate.buy, levels, LOT, Fraction(cash) / factor)
    assert cost * factor <= Fraction(cash)
    assert estimate.feasible_base_quantity == estimate.buy.filled_base_quantity
    assert estimate.feasible_base_quantity == estimate.sell.filled_base_quantity
    assert estimate.eligible and estimate.execution_eligible, estimate.reasons
