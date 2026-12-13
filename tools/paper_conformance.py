"""Synthetic spot IOC accounting against an independent finite integer machine."""

from collections import Counter
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from src.workstation.book import BookReducer
from src.workstation.costs import FeeSchedule, InventoryBalance
from src.workstation.events import (
    BookUpdate,
    Control,
    Gap,
    LevelChange,
    StreamId,
    SubscriptionKey,
    synthetic_envelope,
)
from src.workstation.instruments import synthetic_instrument
from src.workstation.paper import (
    PaperConfig,
    PaperEngine,
    PaperFee,
    PaperOrderRequest,
    PaperStore,
)
from src.workstation.quality import ClockReading, EligibilityPolicy
from src.workstation.recording import RecordedBatch, StreamSpec
from src.workstation.replay import ReplayClock
from tools.paper_model import ALPHABET, DELAYS, MODES, Expected, expectations

D = Decimal
_ASKS = {"1": ((100, 1),), "2": ((100, 2),), "x": ((101, 2),)}


class Mismatch(AssertionError):
    """A stable observable failure signature, independent of generated identifiers."""

    def __init__(self, phase, field, prefix, expected, actual):
        self.phase, self.field, self.prefix = phase, field, prefix
        self.expected, self.actual = expected, actual
        super().__init__(
            f"{phase} {field} at {prefix!r}: expected {expected!r}, got {actual!r}"
        )


def _at(delivery):
    return ClockReading("synthetic-clock", delivery, delivery)


def _cents(value: int) -> Decimal:
    whole, fraction = divmod(abs(value), 100)
    return D(f"{'-' if value < 0 else ''}{whole}.{fraction:02d}")


class _Tape:
    """Construct transport evidence from tokens, never from oracle predictions."""

    def __init__(self, word, delay):
        self.instrument = instrument = synthetic_instrument(tick_size="1", lot_size="1")
        self.key = key = SubscriptionKey.for_instrument(instrument, depth=1)
        book_stream = StreamSpec(
            StreamId("paper-book"), instrument, key, "synthetic-v1", "paper"
        )
        trade_stream = replace(
            book_stream,
            stream_id=StreamId("paper-trades"),
            key=replace(key, channel="trades"),
        )
        self.streams = (book_stream, trade_stream)
        quote, base = instrument.quote.asset_id, instrument.base.asset_id
        self.fee = FeeSchedule(
            D("0.01"), quote, "synthetic known quote fee", 1, assumed=False
        )
        self.config = PaperConfig(
            (
                InventoryBalance(instrument.venue, quote, D("406.02")),
                InventoryBalance(instrument.venue, base, D(0)),
            ),
            (PaperFee(instrument.instrument_id, self.fee),),
            feed_latency_ns=delay,
            # One fixed no-expiry horizon, independent of trace length or shrinking.
            policy=EligibilityPolicy(max_age_ns=2**63 - 1),
        )
        reducer = BookReducer(instrument, key, segment_id="synthetic-segment")
        self.steps, self.asofs = [], {}
        book = None
        for delivery, token in enumerate(
            "2g" + "".join(c for c in word if c in "12xgt"), 1
        ):
            native = token in "12x"
            stream = book_stream if native else trade_stream
            payload = (
                BookUpdate(
                    "snapshot",
                    (
                        LevelChange("bid", D(99), D(2)),
                        LevelChange(
                            "ask",
                            D(101 if token == "x" else 100),
                            D(1 if token == "1" else 2),
                        ),
                    ),
                    1,
                )
                if native
                else Gap("history_loss", affected_streams=(book_stream.stream_id,))
                if token == "g"
                else Control("heartbeat")
            )
            event = synthetic_envelope(
                instrument,
                payload,
                ordinal=delivery,
                mono_ns=delivery,
                receive_wall_ns=delivery,
                key=stream.key,
                stream_id=stream.stream_id,
            )
            if native:
                book = reducer.apply((event,)).book
                assert book is not None
                self.asofs[delivery] = event.ref()
            # Trade controls retain the entire healthy projection callback.
            self.steps.append((RecordedBatch(delivery, (event,)), (book,)))
        self.clocks = tuple(_at(delivery) for delivery in range(len(self.steps) + 1))
        self.requests = tuple(
            PaperOrderRequest(instrument.instrument_id, "buy", D(quantity))
            for quantity in (1, 2)
        )

    def feed(self, engine, clock, delivery):
        batch, books = self.steps[delivery - 1]
        clock.advance(batch.events[0])
        engine.on_batch(batch, books, clock)


def _liquidity(engine):
    """Read concrete observations and consumption without advancing the engine."""

    def book(value):
        return (
            value.key,
            value.instrument_id,
            tuple((level.price, level.quantity) for level in value.asks),
            value.asof,
            value.revision,
        )

    return (
        {key: book(value) for key, value in engine._books.items()},
        {key: book(value) for key, value in engine._source_books.items()},
        tuple((item.available_at, book(item.book)) for item in engine._delayed),
        {
            key: (value.key, value.side, value.price, value.consumed)
            for key, value in engine._reservations.items()
        },
    )


def check(mode, delay, word, *, rebuild=False, engine_type=PaperEngine) -> Counter[str]:
    """Compare every original prefix and optionally each rebuilt delivery cut."""
    if mode not in MODES or delay not in DELAYS or any(c not in ALPHABET for c in word):
        raise ValueError("invalid synthetic paper trace")
    tape = _Tape(word, delay)
    expected = tuple(expectations(mode, delay, word))
    counts = Counter(
        {
            key: 0
            for key in ("filled", "partial", "cancelled", "reset", "reload", "restore")
        }
    )
    instrument = tape.instrument
    clocks, requests = tape.clocks, tape.requests
    store = PaperStore(Path(":memory:"))
    run_id = None
    identities = ()
    fill_identities = ()

    def equal(phase, field, prefix, want, actual):
        if want != actual:
            raise Mismatch(phase, field, prefix, want, actual)

    def quote(token, origin, revision):
        return (
            tape.key,
            instrument.instrument_id,
            _ASKS[token],
            tape.asofs[origin],
            revision,
        )

    def compare(engine, planned: Expected, prefix, phase):
        snapshot = engine.snapshot(None)

        def eq(field, want, actual):
            equal(phase, field, prefix, want, actual)

        # Execution comes first: a ledger mutation must not mask a wrong IOC result.
        eq("orders", len(planned.orders), len(snapshot.orders))
        for actual, order in zip(snapshot.orders, planned.orders, strict=True):
            status = (
                "filled"
                if order.filled == order.requested
                else "partial"
                if order.filled
                else "cancelled"
            )
            eq(
                "orders",
                (status, order.filled, order.requested - order.filled),
                (actual.status, actual.filled_quantity, actual.remaining_quantity),
            )
            eq("orders", requests[order.requested - 1], actual.request)
            eq(
                "orders",
                (
                    clocks[order.delivery],
                    clocks[order.delivery],
                    order.delivery,
                    run_id,
                ),
                (
                    actual.submitted_at,
                    actual.arrival_at,
                    actual.delivery_index,
                    actual.run_id,
                ),
            )
            eq("orders", order.reasons, actual.reasons)
        order_ids = tuple(order.order_id for order in snapshot.orders)
        eq("orders", len(order_ids), len(set(order_ids)))
        if phase != "original":
            eq("orders", identities[: len(planned.orders)], order_ids)
        filled = [
            (actual, order)
            for actual, order in zip(snapshot.orders, planned.orders, strict=True)
            if order.filled
        ]
        eq("fills", len(filled), len(snapshot.fills))
        for actual, (linked, order) in zip(snapshot.fills, filled, strict=True):
            notional = order.price * order.filled
            eq(
                "fills",
                (
                    linked.order_id,
                    run_id,
                    instrument.instrument_id,
                    instrument.venue,
                    "buy",
                ),
                (
                    actual.order_id,
                    actual.run_id,
                    actual.instrument_id,
                    actual.venue,
                    actual.side,
                ),
            )
            eq(
                "fills",
                (
                    clocks[order.delivery],
                    order.delivery,
                    order.filled,
                    notional,
                    _cents(notional),
                ),
                (
                    actual.at,
                    actual.delivery_index,
                    actual.quantity,
                    actual.notional_quote,
                    actual.fee_amount,
                ),
            )
            eq(
                "fills",
                (
                    "USD",
                    "USD",
                    tape.fee,
                    tape.key,
                    tape.asofs[order.origin],
                    order.revision,
                ),
                (
                    actual.quote_asset_id,
                    actual.fee_asset_id,
                    actual.fees,
                    actual.book_key,
                    actual.book_asof,
                    actual.book_revision,
                ),
            )
            eq(
                "fills",
                ((order.price, order.filled, order.filled, notional),),
                tuple(
                    (
                        level.price,
                        level.native_quantity,
                        level.base_quantity,
                        level.notional_quote,
                    )
                    for level in actual.consumed_levels
                ),
            )
        fill_ids = tuple(fill.fill_id for fill in snapshot.fills)
        eq("fills", len(fill_ids), len(set(fill_ids)))
        if phase != "original":
            eq("fills", fill_identities[: len(filled)], fill_ids)
        state = planned.state
        visible = (
            {tape.key: quote(state.visible, planned.origin, planned.revision)}
            if state.visible
            else {}
        )
        pending = {due: (origin, revision) for due, origin, revision in planned.pending}
        queued = tuple(
            (
                _at(planned.delivery + left),
                quote(token, *pending[planned.delivery + left]),
            )
            for left, token in state.queued
        )
        source = {tape.key: queued[-1][1]} if queued else visible
        reserved = {
            (instrument.instrument_id, "buy", price): (tape.key, "buy", price, consumed)
            for price, consumed in (
                (100, state.reserved_100),
                (101, state.reserved_101),
            )
            if consumed
        }
        # Keep absence distinct from consumption, including hidden reservations.
        eq("liquidity", (visible, source, queued, reserved), _liquidity(engine))
        eq(
            "balances",
            (
                (instrument.venue, "BTC", planned.state.units),
                (instrument.venue, "USD", _cents(planned.state.cash)),
            ),
            tuple((b.venue, b.asset_id, b.available) for b in snapshot.balances),
        )
        cost = 40602 - planned.state.cash
        mark = D(99) if planned.state.visible else None
        positions = (
            ()
            if not planned.state.units
            else (
                (
                    instrument.venue,
                    "BTC",
                    "USD",
                    instrument.instrument_id,
                    planned.state.units,
                    _cents(cost),
                    D(0),
                    mark,
                    _cents(planned.state.units * 9900 - cost)
                    if mark is not None
                    else None,
                    () if mark is not None else ("instrument_not_observed",),
                ),
            )
        )
        eq(
            "positions",
            positions,
            tuple(
                (
                    p.venue,
                    p.asset_id,
                    p.quote_asset_id,
                    p.instrument_id,
                    p.quantity,
                    p.cost_basis_quote,
                    p.realized_pnl_quote,
                    p.mark_price,
                    p.unrealized_pnl_quote,
                    p.reasons,
                )
                for p in snapshot.positions
            ),
        )
        eq("clock", clocks[planned.delivery], snapshot.at)
        eq("delivery", planned.delivery, snapshot.delivery_index)
        eq("run", True, snapshot.run is not None)
        eq(
            "run",
            (run_id, "synthetic:paper-conformance", tape.config, clocks[2], 2),
            (
                snapshot.run.run_id,
                snapshot.run.source_id,
                snapshot.run.config,
                snapshot.run.created_at,
                snapshot.run.delivery_index,
            ),
        )
        eq(
            "run",
            len(planned.orders) if phase == "original" else len(identities),
            snapshot.run.revision,
        )
        outstanding = phase != "original" and len(planned.orders) < len(identities)
        eq(
            "reasons",
            ("future_commands_fork_required",) if outstanding else (),
            snapshot.reasons,
        )
        eq("frozen", None, engine.frozen_reason)
        eq(
            "perpetual",
            ((), (), ()),
            (
                snapshot.perpetual_positions,
                snapshot.funding_payments,
                snapshot.liquidations,
            ),
        )
        if phase != "original":
            counts[phase] += 1
        return snapshot

    def inactive(engine, delivery, phase):
        snapshot = engine.snapshot(None)
        equal(
            phase,
            "precreation",
            "",
            ((), (), (), ()),
            (snapshot.balances, snapshot.orders, snapshot.fills, snapshot.positions),
        )
        equal(phase, "clock", "", clocks[delivery] if delivery else None, snapshot.at)
        equal(phase, "delivery", "", delivery, snapshot.delivery_index)
        if phase == "original":
            equal(phase, "precreation", "", None, snapshot.run)
        else:
            equal(
                phase,
                "precreation",
                "",
                True,
                "run_not_active_at_cursor" in snapshot.reasons,
            )

    def fresh():
        return engine_type(
            tape.streams,
            store,
            "synthetic:paper-conformance",
            run_id=run_id,
            archive_enabled=False,
        )

    try:
        engine, clock = fresh(), ReplayClock()
        inactive(engine, 0, "original")
        for delivery in (1, 2):
            tape.feed(engine, clock, delivery)
            inactive(engine, delivery, "original")
        kwargs = (
            {}
            if mode == "implicit"
            else {"books": () if mode == "empty" else tape.steps[0][1]}
        )
        run_id = engine.configure(
            tape.config, now=clocks[2], delivery_index=2, **kwargs
        )
        final = compare(engine, expected[0], "", "original")
        delivery = 2
        cuts = {}
        for index, token in enumerate(word, 1):
            if token in "bB":
                engine.submit(
                    requests[0 if token == "b" else 1],
                    now=clocks[delivery],
                    delivery_index=delivery,
                )
            else:
                cuts[delivery] = index - 1
                delivery += 1
                tape.feed(engine, clock, delivery)
            final = compare(engine, expected[index], word[:index], "original")
        cuts[delivery] = len(word)
        counts.update(order.status for order in final.orders)
        if not rebuild:
            return counts
        identities = tuple(order.order_id for order in final.orders)
        fill_identities = tuple(fill.fill_id for fill in final.fills)
        midpoint = 2 + (delivery - 2) // 2
        checkpoint = None
        for phase in ("reset", "reload"):
            if phase == "reset":
                engine.reset()
            else:
                engine = fresh()
            clock = ReplayClock()
            inactive(engine, 0, phase)
            tape.feed(engine, clock, 1)
            inactive(engine, 1, phase)
            for cut in range(2, delivery + 1):
                tape.feed(engine, clock, cut)
                index = cuts[cut]
                compare(engine, expected[index], word[:index], phase)
                if phase == "reset" and cut == midpoint:
                    checkpoint = engine.checkpoint()
            if phase == "reset":
                assert checkpoint is not None
                engine.restore(checkpoint)
                clock = ReplayClock()
                clock.observe_frontier(clocks[midpoint])
                index = cuts[midpoint]
                compare(engine, expected[index], word[:index], "restore")
                for cut in range(midpoint + 1, delivery + 1):
                    tape.feed(engine, clock, cut)
                    index = cuts[cut]
                    compare(engine, expected[index], word[:index], "restore")
        return counts
    finally:
        store.close()
