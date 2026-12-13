"""Synthetic real-Paper cash boundaries; no execution or live-market evidence."""

from dataclasses import replace
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from pathlib import Path

import pytest

from src.workstation import paper
from src.workstation.costs import walk_book
from src.workstation.instruments import synthetic_instrument
from src.workstation.paper import PaperCheckpoint, PaperEngine, PaperStore
from test_workstation_paper import FEE, FREE, config, deliver, observation, request

D = Decimal
LOT = D("1e-38")
CHEAP = D("2e-38")
P80 = Context(prec=80, rounding=ROUND_HALF_EVEN)


def _reported(value: Fraction) -> Decimal:
    with localcontext(P80):
        return D(value.numerator) / D(value.denominator)


def _assert_accounting(snapshot, instrument, initial_cash, fee):
    """Certify consumed economics independently, then apply declared p80 reporting."""
    cash, inventory = initial_cash, D("0")
    for fill in snapshot.fills:
        gross = Fraction(0)
        quantity = Fraction(0)
        for level in fill.consumed_levels:
            size = Fraction(level.native_quantity)
            assert size > 0 and (size / Fraction(LOT)).denominator == 1
            assert level.base_quantity == level.native_quantity
            cost = Fraction(level.price) * size
            assert level.notional_quote == _reported(cost)
            gross += cost
            quantity += size
        # Feasibility uses exact consumption against this execution's opening
        # reported balance, not rounded notional or a rounded VWAP proxy.
        assert gross * (1 + Fraction(fee.rate)) <= Fraction(cash)
        assert fill.quantity == _reported(quantity)
        assert fill.notional_quote == _reported(gross)
        assert fill.fee_asset_id == instrument.quote.asset_id
        assert fill.fees == fee
        with localcontext(P80):
            charge = fill.notional_quote * fee.rate
            assert fill.fee_amount == charge
            cash += -fill.notional_quote - charge
            inventory += fill.quantity
        assert cash >= 0
    assert {item.asset_id: item.available for item in snapshot.balances} == {
        instrument.base.asset_id: inventory,
        instrument.quote.asset_id: cash,
    }
    position = next(
        item for item in snapshot.positions if item.asset_id == instrument.base.asset_id
    )
    assert position.quantity == inventory


@pytest.mark.parametrize("fee", (FREE, FEE), ids=("zero-fee", "quote-fee-1pct"))
@pytest.mark.parametrize(
    "price,displayed,funding",
    (
        ("10000", "1", "boundary"),
        ("20000", "1", "boundary"),
        ("20000", "2", "boundary"),
        ("10000", "1", "funded"),
        ("20000", "1", "funded"),
    ),
    ids=(
        "minimal-10000",
        "minimal-20000",
        "large-partial",
        "funded-10000",
        "funded-20000",
    ),
)
def test_paper_exact_cash_cap_and_reserved_depth_rebuild(
    price, displayed, funding, fee
):
    instrument = synthetic_instrument(tick_size="1e-38", lot_size="1e-38")
    asks = ((str(CHEAP), str(LOT)), (price, displayed))
    bids = ((str(LOT), "1"),)
    stream, book, first = observation(instrument, asks=asks, bids=bids)
    gross_funding = Fraction(D(price)) * Fraction(D(displayed))
    if funding == "funded":
        gross_funding += 1
    cash = _reported(gross_funding * (1 + Fraction(fee.rate)))
    requested = str(int(displayed) + 1)
    store = PaperStore(Path(":memory:"))
    try:
        engine = PaperEngine((stream,), store, "synthetic:funded-cap")
        now = deliver(engine, book, first)
        engine.configure(
            config(instrument, cash=str(cash), fee=fee), now=now, delivery_index=1
        )
        order = engine.submit(request(stream, requested), now=now, delivery_index=1)
        snapshot = engine.snapshot(now)
        assert len(snapshot.fills) == 1
        fill = snapshot.fills[0]
        lot = Fraction(LOT)
        second_size = Fraction(D(displayed)) - (lot if funding == "boundary" else 0)
        assert tuple(
            (Fraction(level.price), Fraction(level.native_quantity))
            for level in fill.consumed_levels
        ) == ((Fraction(CHEAP), lot), (Fraction(D(price)), second_size))
        exact_quantity = lot + second_size
        assert Fraction(order.filled_quantity) == exact_quantity
        assert Fraction(order.remaining_quantity) == (
            Fraction(D(requested)) - exact_quantity
        )
        assert order.status == "partial"
        assert "ioc_remainder_cancelled" in order.reasons
        assert "known_depth_exhausted" in order.reasons
        assert ("insufficient_cash" in order.reasons) == (funding == "boundary")
        exact_spend = (Fraction(CHEAP) * lot + Fraction(D(price)) * second_size) * (
            1 + Fraction(fee.rate)
        )
        assert exact_spend <= Fraction(cash)
        if funding == "boundary":
            # The very next available native lot exceeds cash, even when its
            # excess would disappear from a p80 reported total.
            next_lot_cost = Fraction(D(price)) * lot * (1 + Fraction(fee.rate))
            assert exact_spend + next_lot_cost > Fraction(cash)
        else:
            assert second_size == Fraction(D(displayed))
        if displayed == "2":
            assert len(fill.consumed_levels[1].native_quantity.as_tuple().digits) > 38
        _assert_accounting(snapshot, instrument, cash, fee)

        reserved = paper._decode(engine.checkpoint(), PaperCheckpoint).reservations
        assert {(item.price, item.displayed, item.consumed) for item in reserved} == {
            (CHEAP, LOT, LOT),
            (D(price), D(displayed), _reported(second_size)),
        }
        engine.reset()
        deliver(engine, book, first)
        assert engine.snapshot(now) == snapshot
        assert (
            paper._decode(engine.checkpoint(), PaperCheckpoint).reservations == reserved
        )

        # A native limit isolates cheap-price reservations from the expensive
        # remainder. Each subsequent trade is funded by the reported p80 ledger;
        # this test does not invent a persistent exact-money accumulator.
        _, unchanged, second = observation(
            instrument, mono=110, delivery=2, asks=asks, bids=bids
        )
        later = deliver(engine, unchanged, second)
        retry = engine.submit(
            request(stream, str(LOT), order_type="limit", limit_price=CHEAP),
            now=later,
            delivery_index=2,
        )
        assert retry.status == "cancelled" and retry.filled_quantity == 0
        assert "limit_price_reached" in retry.reasons
        assert "ioc_remainder_cancelled" in retry.reasons
        assert engine.snapshot(later).fills == snapshot.fills
        assert engine.snapshot(later).balances == snapshot.balances
        assert (
            paper._decode(engine.checkpoint(), PaperCheckpoint).reservations == reserved
        )

        _, replenished, third = observation(
            instrument,
            mono=120,
            delivery=3,
            asks=((str(CHEAP), "2e-38"), (price, displayed)),
            bids=bids,
        )
        latest = deliver(engine, replenished, third)
        continued = engine.submit(
            request(stream, str(LOT), order_type="limit", limit_price=CHEAP),
            now=latest,
            delivery_index=3,
        )
        assert continued.status == "filled" and continued.filled_quantity == LOT
        assert continued.remaining_quantity == 0 and not continued.reasons
        final = engine.snapshot(latest)
        assert len(final.fills) == 2
        assert tuple(
            (level.price, level.native_quantity)
            for level in final.fills[-1].consumed_levels
        ) == ((CHEAP, LOT),)
        _assert_accounting(final, instrument, cash, fee)
        final_reserved = paper._decode(
            engine.checkpoint(), PaperCheckpoint
        ).reservations
        assert {
            (item.price, item.displayed, item.consumed) for item in final_reserved
        } == {
            (CHEAP, D("2e-38"), D("2e-38")),
            (D(price), D(displayed), _reported(second_size)),
        }
        engine.reset()
        for replay_book, batch in (
            (book, first),
            (unchanged, second),
            (replenished, third),
        ):
            deliver(engine, replay_book, batch)
        assert engine.snapshot(latest) == final
        assert (
            paper._decode(engine.checkpoint(), PaperCheckpoint).reservations
            == final_reserved
        )
    finally:
        store.close()


@pytest.mark.parametrize(
    "extra_cash,native_cap",
    (("0", False), ("1", False), ("1", True)),
    ids=("cash-boundary", "funded", "native-notional-boundary"),
)
def test_paper_caps_sequential_p80_debit_and_rebuilds(extra_cash, native_cap):
    instrument = synthetic_instrument(tick_size="1e-30", lot_size="1e-30")
    u, p = D("1e-30"), D("1e20")
    with localcontext(P80):
        levels = (
            (D("1"), p),
            (2 - 4 * u, u),
            (3 - 4 * u, u),
            (5 + 8 * u, u),
            (D("10"), 1 - u),
            (2 * p, D("1")),
        )
        boundary = 3 * p + 10
        cash = boundary + D(extra_cash)
        requested = p + 3
        full_posted = sum((price * size for price, size in levels), D("0"))
        assert full_posted - boundary == D("1e-59")
        withheld = u if extra_cash == "0" or native_cap else D("0")
        expected_levels = (*levels[:-1], (2 * p, 1 - withheld))
        posted = sum((price * size for price, size in expected_levels), D("0"))
        balance = cash - posted
        assert balance == D(extra_cash) + 2 * p * withheld - D("1e-59")
        gross_levels = (*levels[:-1], (2 * p, 1 - u))
        gross_posted = sum((price * size for price, size in gross_levels), D("0"))
        gross_remaining = boundary - gross_posted
    if native_cap:
        instrument = replace(
            instrument,
            constraints=replace(
                instrument.constraints,
                max_notional=boundary,
                min_notional_currency=instrument.quote.asset_id,
            ),
        )
    exact_full = sum(
        (Fraction(price) * Fraction(size) for price, size in levels), Fraction(0)
    )
    assert exact_full == Fraction(boundary)
    expected_quantity = sum(
        (Fraction(size) for _, size in expected_levels), Fraction(0)
    )
    stream, book, batch = observation(
        instrument,
        bids=(("0.99", "1"),),
        asks=tuple((str(price), str(size)) for price, size in levels),
    )
    store = PaperStore(Path(":memory:"))
    try:
        engine = PaperEngine((stream,), store, "synthetic:p80-posted-debit")
        now = deliver(engine, book, batch)
        cfg = config(instrument, cash=str(cash))
        engine.configure(cfg, now=now, delivery_index=1)
        order = engine.submit(
            request(stream, str(requested)), now=now, delivery_index=1
        )
        assert order.status == "partial"
        assert Fraction(order.filled_quantity) == expected_quantity
        assert Fraction(order.remaining_quantity) == (
            Fraction(requested) - expected_quantity
        )
        assert "ioc_remainder_cancelled" in order.reasons
        assert ("insufficient_cash" in order.reasons) == (extra_cash == "0")
        assert ("notional_order_maximum" in order.reasons) == native_cap
        if withheld == 0:
            assert "known_depth_exhausted" in order.reasons
        snapshot = engine.snapshot(now)
        assert len(snapshot.fills) == 1
        fill = snapshot.fills[0]
        assert (
            tuple(
                (level.price, level.native_quantity) for level in fill.consumed_levels
            )
            == expected_levels
        )
        exact_filled = sum(
            (Fraction(price) * Fraction(size) for price, size in expected_levels),
            Fraction(0),
        )
        assert exact_filled <= Fraction(cash)
        assert fill.notional_quote == posted
        assert fill.fee_amount == 0 and fill.fees == FREE
        assert fill.quantity == order.filled_quantity
        assert {item.asset_id: item.available for item in snapshot.balances} == {
            instrument.base.asset_id: _reported(expected_quantity),
            instrument.quote.asset_id: balance,
        }
        position = next(
            item
            for item in snapshot.positions
            if item.asset_id == instrument.base.asset_id
        )
        assert position.quantity == fill.quantity
        assert position.cost_basis_quote == posted

        # Public gross budgets also constrain the reported p80 notional, without
        # mislabelling a gross/native cap as a Paper cash shortage.
        gross = walk_book(
            book,
            instrument,
            "buy",
            quote_budget=boundary,
            fees=FREE,
            policy=cfg.policy,
            now=now,
        )
        assert gross.notional_quote == gross_posted <= boundary
        assert gross.unfilled_quote_budget == gross_remaining > 0
        assert Fraction(gross.filled_base_quantity) == sum(
            (Fraction(size) for _, size in gross_levels), Fraction(0)
        )
        assert (
            tuple(
                (level.price, level.native_quantity) for level in gross.consumed_levels
            )
            == gross_levels
        )
        assert gross.partial
        assert "insufficient_cash" not in gross.reasons
        assert ("notional_order_maximum" in gross.reasons) == native_cap

        checkpoint = engine.checkpoint()
        reserved = paper._decode(checkpoint, PaperCheckpoint).reservations
        assert {(item.price, item.displayed, item.consumed) for item in reserved} == {
            (price, displayed, consumed)
            for (price, displayed), (_, consumed) in zip(levels, expected_levels)
        }
        engine.reset()
        deliver(engine, book, batch)
        assert engine.snapshot(now) == snapshot
        assert (
            paper._decode(engine.checkpoint(), PaperCheckpoint).reservations == reserved
        )
        engine.restore(checkpoint)
        assert engine.snapshot(now) == snapshot
    finally:
        store.close()


@pytest.mark.parametrize(
    "limit,quantity,new_lot,valid",
    (
        ("100.05", "1", "0.01", False),
        ("100.10", "1.10", "0.10", True),
        ("100.10", "1.05", "0.10", False),
    ),
    ids=("invalid-price", "valid-price-and-quantity", "invalid-quantity"),
)
def test_pending_spot_limit_revalidates_replaced_native_metadata(
    limit, quantity, new_lot, valid
):
    instrument = synthetic_instrument(tick_size="0.01", lot_size="0.01")
    stream, book, batch = observation(
        instrument, asks=(("100", "2"),), bids=(("99", "2"),)
    )
    store = PaperStore(Path(":memory:"))
    try:
        engine = PaperEngine((stream,), store, "synthetic:arrival-native-order")
        now = deliver(engine, book, batch)
        engine.configure(
            config(instrument, order_latency_ns=20), now=now, delivery_index=1
        )
        pending = engine.submit(
            request(stream, quantity, order_type="limit", limit_price=D(limit)),
            now=now,
            delivery_index=1,
        )
        assert pending.status == "pending"
        assert pending.arrival_at.mono_ns == now.mono_ns + 20
        before = engine.snapshot(now)
        reserved = paper._decode(engine.checkpoint(), PaperCheckpoint).reservations
        updated = replace(
            instrument,
            metadata_version="synthetic-v2",
            tick_size=D("0.10"),
            lot_size=D(new_lot),
        )
        engine.replace_streams(
            (replace(stream, instrument=updated),),
            books=(replace(book, metadata_version=updated.metadata_version),),
            now=now,
        )
        engine.advance_time(pending.arrival_at)
        snapshot = engine.snapshot(pending.arrival_at)
        order = snapshot.orders[0]
        if valid:
            assert order.status == "filled"
            assert order.filled_quantity == D(quantity)
            assert order.remaining_quantity == 0
            assert not order.reasons
            assert len(snapshot.fills) == 1
            fill = snapshot.fills[0]
            assert tuple(
                (level.price, level.native_quantity) for level in fill.consumed_levels
            ) == ((D("100"), D(quantity)),)
            assert fill.notional_quote == D("110") and fill.fee_amount == 0
            assert {item.asset_id: item.available for item in snapshot.balances} == {
                instrument.base.asset_id: D(quantity),
                instrument.quote.asset_id: D("890"),
            }
        else:
            assert order.status == "cancelled"
            assert order.filled_quantity == 0
            assert order.remaining_quantity == D(quantity)
            assert "invalid_native_order" in order.reasons
            assert not snapshot.fills
            assert snapshot.balances == before.balances
            assert snapshot.positions == before.positions
            assert (
                paper._decode(engine.checkpoint(), PaperCheckpoint).reservations
                == reserved
            )
    finally:
        store.close()


@pytest.mark.parametrize("side", ("buy", "sell"))
def test_paper_continues_after_tiny_reservation_without_native_revalidation(side):
    instrument = synthetic_instrument(tick_size="1e-38", lot_size="1e-38")
    stream, book, batch = observation(
        instrument,
        bids=(("99", "2"), ("98", "1")),
        asks=(("100", "2"), ("101", "1")),
    )
    prices = (D("100"), D("101")) if side == "buy" else (D("99"), D("98"))
    store = PaperStore(Path(":memory:"))
    try:
        engine = PaperEngine((stream,), store, "synthetic:reserved-cap")
        now = deliver(engine, book, batch)
        engine.configure(
            config(instrument, cash="1000", inventory="4"),
            now=now,
            delivery_index=1,
        )
        first = engine.submit(
            request(stream, str(LOT), side), now=now, delivery_index=1
        )
        assert first.status == "filled" and first.filled_quantity == LOT
        second = engine.submit(request(stream, "3", side), now=now, delivery_index=1)
        expected_second = Fraction(3) - Fraction(LOT)
        assert Fraction(second.filled_quantity) == expected_second
        assert second.status == "partial" and second.remaining_quantity == LOT
        assert "known_depth_exhausted" in second.reasons
        assert "ioc_remainder_cancelled" in second.reasons
        assert "insufficient_cash" not in second.reasons
        assert "insufficient_inventory" not in second.reasons
        snapshot = engine.snapshot(now)
        assert len(snapshot.fills) == 2
        assert tuple(
            (level.price, Fraction(level.native_quantity))
            for level in snapshot.fills[0].consumed_levels
        ) == ((prices[0], Fraction(LOT)),)
        assert tuple(
            (level.price, Fraction(level.native_quantity))
            for level in snapshot.fills[1].consumed_levels
        ) == (
            (prices[0], Fraction(2) - Fraction(LOT)),
            (prices[1], Fraction(1)),
        )
        for fill in snapshot.fills:
            exact_gross = sum(
                (
                    Fraction(level.price) * Fraction(level.native_quantity)
                    for level in fill.consumed_levels
                ),
                Fraction(0),
            )
            assert fill.notional_quote == _reported(exact_gross)
            assert fill.fee_amount == 0
        assert {item.asset_id: item.available for item in snapshot.balances} == {
            instrument.base.asset_id: D("7" if side == "buy" else "1"),
            instrument.quote.asset_id: D("699" if side == "buy" else "1296"),
        }
        reserved = paper._decode(engine.checkpoint(), PaperCheckpoint).reservations
        assert {
            (item.side, item.price, item.displayed, item.consumed) for item in reserved
        } == {
            (side, prices[0], D("2"), D("2")),
            (side, prices[1], D("1"), D("1")),
        }
        engine.reset()
        deliver(engine, book, batch)
        assert engine.snapshot(now) == snapshot
        assert (
            paper._decode(engine.checkpoint(), PaperCheckpoint).reservations == reserved
        )
    finally:
        store.close()
