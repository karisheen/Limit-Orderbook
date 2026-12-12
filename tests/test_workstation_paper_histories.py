"""Finite synthetic histories checked against a separate one-level spot ledger."""

from dataclasses import dataclass, replace
from decimal import Decimal

import pytest

from src.workstation.book import Book, BookReducer, contiguous_sequence
from src.workstation.costs import InventoryBalance
from src.workstation.events import BookUpdate, Control, Gap, LevelChange, SequenceInfo
from src.workstation.instruments import synthetic_instrument
from src.workstation.paper import PaperEngine, PaperFee, PaperStore
from src.workstation.quality import ClockReading
from src.workstation.recording import RecordedBatch
from src.workstation.replay import ReplayClock
from test_workstation_paper import FREE, config, observation, request

D = Decimal


@dataclass(frozen=True)
class ExpectedOrder:
    asset: str
    side: str
    delivery: int
    submitted: int
    arrival: int
    fill_delivery: int
    book: Book | None
    refusal: str | None = None


@dataclass(frozen=True)
class Step:
    name: str
    mono: int
    batch: RecordedBatch
    books: tuple[Book, ...]


def at(mono):
    return ClockReading("synthetic-clock", mono, mono)


def assert_ledger(engine, streams, orders, delivery, mono, *, missing_marks=()):
    """Account only declared unit trades, never derive an oracle from engine state."""
    snapshot = engine.snapshot(None)
    expected = [order for order in orders if order.delivery <= delivery]
    assert snapshot.run is not None
    assert snapshot.run.created_at == at(orders[0].submitted)
    assert snapshot.run.delivery_index == orders[0].delivery
    assert snapshot.delivery_index == delivery
    assert snapshot.at == at(mono)
    assert engine.frozen_reason is None
    assert "run_not_active_at_cursor" not in snapshot.reasons
    assert len(snapshot.orders) == len(expected)
    cash = D("1000")
    quantities = {"BTC": D(0), "ETH": D(0)}
    bases = dict(quantities)
    realized = dict(quantities)
    touched = set()
    fills = []
    prices = {
        "BTC": (D("100"), D("99")),
        "ETH": (D("50"), D("49")),
    }
    by_asset = {stream.instrument.base.asset_id: stream for stream in streams}
    for actual, planned in zip(snapshot.orders, expected, strict=True):
        pending = planned.arrival > mono
        filled = not pending and planned.book is not None
        assert (
            actual.request.instrument_id
            == by_asset[planned.asset].instrument.instrument_id
        )
        assert actual.request.side == planned.side
        assert actual.request.quantity == 1
        assert actual.submitted_at == at(planned.submitted)
        assert actual.arrival_at == at(planned.arrival)
        assert actual.delivery_index == planned.delivery
        assert actual.status == (
            "pending" if pending else "filled" if filled else "cancelled"
        )
        assert actual.filled_quantity == (1 if filled else 0)
        assert actual.remaining_quantity == (0 if filled else 1)
        assert actual.reasons == (
            () if pending or filled else (planned.refusal, "ioc_remainder_cancelled")
        )
        if not filled:
            continue
        asset = planned.asset
        ask, bid = prices[asset]
        price = ask if planned.side == "buy" else bid
        touched.add(asset)
        if planned.side == "buy":
            cash -= price
            quantities[asset] += 1
            bases[asset] += price
        else:
            removed_basis = bases[asset] / quantities[asset]
            cash += price
            quantities[asset] -= 1
            bases[asset] -= removed_basis
            realized[asset] += price - removed_basis
        fills.append((actual.order_id, planned, price))
    assert {balance.asset_id: balance.available for balance in snapshot.balances} == {
        "USD": cash,
        **quantities,
    }
    assert len(snapshot.fills) == len(fills)
    for actual, (order_id, planned, price) in zip(snapshot.fills, fills, strict=True):
        stream = by_asset[planned.asset]
        assert actual.order_id == order_id
        assert actual.run_id == snapshot.run.run_id
        assert actual.instrument_id == stream.instrument.instrument_id
        assert actual.side == planned.side
        assert actual.at == at(planned.arrival)
        assert actual.delivery_index == planned.fill_delivery
        assert actual.quantity == 1
        assert actual.notional_quote == price
        assert actual.fee_amount == 0
        assert actual.fee_asset_id == actual.quote_asset_id == "USD"
        assert actual.book_key == stream.key
        assert planned.book is not None
        assert actual.book_asof == planned.book.asof
        assert actual.book_revision == 1
        assert [
            (
                level.price,
                level.native_quantity,
                level.base_quantity,
                level.notional_quote,
            )
            for level in actual.consumed_levels
        ] == [(price, D(1), D(1), price)]
    positions = {position.asset_id: position for position in snapshot.positions}
    assert positions.keys() == touched
    for asset, position in positions.items():
        assert position.instrument_id == by_asset[asset].instrument.instrument_id
        assert position.quantity == quantities[asset]
        assert position.cost_basis_quote == bases[asset]
        assert position.realized_pnl_quote == realized[asset]
        if asset in missing_marks:
            assert position.mark_price is None
            assert position.unrealized_pnl_quote is None
            assert position.reasons == ("instrument_not_observed",)
        else:
            mark = prices[asset][1]
            assert position.mark_price == mark
            assert (
                position.unrealized_pnl_quote == quantities[asset] * mark - bases[asset]
            )
            assert not position.reasons


def assert_inactive(engine, mono=None):
    snapshot = engine.snapshot(None)
    assert snapshot.at == (None if mono is None else at(mono))
    assert not snapshot.balances
    assert not snapshot.orders
    assert not snapshot.fills
    assert not snapshot.positions
    assert "run_not_active_at_cursor" in snapshot.reasons


def test_rejected_native_update_preserves_baseline_then_propagates_quality(tmp_path):
    stream, _, first = observation(asks=(("100", "3.00"),))
    instrument = stream.instrument
    trade = replace(
        stream, stream_id="history-trades", key=replace(stream.key, channel="trades")
    )
    reducer = BookReducer(
        instrument, stream.key, epoch=1, segment_id="synthetic-segment"
    )

    def update(delivery, mono, ask, *, bid="99", epoch=1):
        return replace(
            first.events[0],
            connection_epoch=epoch,
            ingest_ordinal=delivery,
            receive_mono_ns=mono,
            receive_wall_ns=mono,
            payload=BookUpdate(
                "snapshot",
                (
                    LevelChange("bid", D(bid), D("2")),
                    LevelChange("ask", D(ask), D("3.00")),
                ),
                stream.key.depth,
            ),
        )

    initial_event = update(1, 100, "100")
    initial = reducer.apply((initial_event,)).book
    assert initial is not None
    gap = replace(
        initial_event,
        stream_id=trade.stream_id,
        key=trade.key,
        ingest_ordinal=2,
        receive_mono_ns=180,
        receive_wall_ns=180,
        payload=Gap("history_loss", affected_streams=(stream.stream_id,)),
    )
    # The trade-channel loss clears Paper's book, not this native book reducer.
    # An explicit fresh baseline then supersedes that retained projection.
    baseline_reducer = BookReducer(
        instrument, stream.key, epoch=1, segment_id="synthetic-segment"
    )
    baseline = baseline_reducer.apply((update(2, 190, "110.00"),)).book
    assert baseline is not None
    clock = ReplayClock()
    store = PaperStore(tmp_path / "rejected-update.sqlite")
    try:
        engine = PaperEngine((stream, trade), store, "synthetic:rejected-update")

        def feed(delivery, event, book):
            clock.advance(event)
            engine.on_batch(RecordedBatch(delivery, (event,)), (book,), clock)

        def fill(delivery, mono, book, price):
            order = engine.submit(
                request(stream), now=at(mono), delivery_index=delivery
            )
            assert order.status == "filled"
            emitted = engine.snapshot(None).fills[-1]
            assert emitted.order_id == order.order_id
            assert str(emitted.consumed_levels[0].price) == price
            assert emitted.notional_quote == D(price)
            assert emitted.book_key == book.key
            assert emitted.book_revision == book.revision
            assert emitted.book_asof == book.asof
            assert emitted.delivery_index == delivery
            assert emitted.at == at(mono)

        feed(1, initial_event, initial)
        feed(2, gap, initial)
        engine.configure(
            config(instrument), now=at(190), delivery_index=2, books=(baseline,)
        )
        clock.observe_frontier(at(190))
        obsolete = update(3, 200, "90", epoch=0)
        rejected = reducer.apply((obsolete,))
        assert rejected.recovery is not None
        assert rejected.recovery.reason == "obsolete_epoch"
        assert reducer.book is initial
        assert initial.quality.integrity == "valid"
        feed(3, obsolete, reducer.book)
        fill(3, 200, baseline, "110.00")

        # A genuine accepted update can replace the baseline even when delivered
        # behind the clock frontier; its original native asof remains authoritative.
        late_event = update(4, 195, "120.00")
        late = reducer.apply((late_event,)).book
        assert late is not None
        feed(4, late_event, late)
        fill(4, 200, late, "120.00")

        # Rejection can instead invalidate the exact prior native observation.
        # Its unchanged asof fails the transaction proof, but quality must propagate.
        crossed = update(5, 210, "120.00", bid="121")
        invalidated = reducer.apply((crossed,))
        assert invalidated.recovery is not None
        assert invalidated.recovery.reason == "crossed_or_locked"
        invalid = invalidated.book
        assert invalid is not None
        assert invalid.asof == late.asof
        assert invalid.asks is late.asks
        feed(5, crossed, invalid)
        refused = engine.submit(request(stream), now=at(210), delivery_index=5)
        assert refused.filled_quantity == 0
        assert "integrity_invalid" in refused.reasons
        assert len(engine.snapshot(None).fills) == 2

        recovered_event = update(6, 220, "130.00")
        recovered = reducer.apply((recovered_event,)).book
        assert recovered is not None
        feed(6, recovered_event, recovered)
        fill(6, 220, recovered, "130.00")

        # A matching quality-only projection may reconstruct equal Decimals.
        # It must retain the accepted lexical depth rather than install the copy.
        heartbeat = replace(
            recovered_event,
            ingest_ordinal=7,
            receive_mono_ns=230,
            receive_wall_ns=230,
            payload=Control("heartbeat"),
        )
        refreshed = reducer.apply((heartbeat,)).book
        assert refreshed is not None
        assert refreshed.quality != recovered.quality
        reconstructed = replace(
            refreshed,
            asks=(replace(refreshed.asks[0], price=D("130.000"), quantity=D("3.000")),),
        )
        feed(7, heartbeat, reconstructed)
        fill(7, 230, recovered, "130.00")
        assert engine.frozen_reason is None
    finally:
        store.close()


def assert_invalid_baseline_history(
    tmp_path,
    stream,
    trade,
    prefix,
    baseline,
    created,
    suffix,
    orders,
    recovered,
    *,
    feed_delay=0,
):
    """Only the final declared order may spend cash, using the recovery at 120."""
    source = "synthetic:invalid-baseline"
    path = tmp_path / "invalid-baseline.sqlite"
    creation_delivery = prefix[-1].batch.delivery_index if prefix else 0

    def feed(engine, clock, step):
        for event in step.batch.events:
            clock.advance(event)
        engine.on_batch(step.batch, step.books, clock)

    def check(engine, delivery, mono):
        snapshot = engine.snapshot(None)
        assert snapshot.run is not None
        assert snapshot.run.source_id == source
        assert snapshot.run.created_at == at(created)
        assert snapshot.run.delivery_index == creation_delivery
        assert snapshot.delivery_index == delivery
        assert snapshot.at == at(mono)
        assert engine.frozen_reason is None
        assert "run_not_active_at_cursor" not in snapshot.reasons
        expected = [order for order in orders if order[0] <= delivery]
        assert len(snapshot.orders) == len(expected)
        for actual, (submitted_delivery, submitted, fills) in zip(
            snapshot.orders, expected, strict=True
        ):
            assert actual.run_id == snapshot.run.run_id
            assert actual.request == request(stream)
            assert actual.delivery_index == submitted_delivery
            assert actual.submitted_at == actual.arrival_at == at(submitted)
            assert actual.status == ("filled" if fills else "cancelled")
            assert actual.filled_quantity == (D(1) if fills else D(0))
            assert actual.remaining_quantity == (D(0) if fills else D(1))
            if fills:
                assert actual.reasons == ()
            else:
                assert "ioc_remainder_cancelled" in actual.reasons
                assert (
                    "integrity_invalid" in actual.reasons
                    or "instrument_not_observed" in actual.reasons
                )
        filled = bool(expected and expected[-1][2])
        assert {item.asset_id: item.available for item in snapshot.balances} == {
            "USD": D("880") if filled else D("1000"),
            "BTC": D(1) if filled else D(0),
        }
        if not filled:
            assert snapshot.fills == ()
            assert snapshot.positions == ()
            return
        assert len(snapshot.fills) == 1
        fill = snapshot.fills[0]
        assert fill.order_id == snapshot.orders[-1].order_id
        assert fill.run_id == snapshot.run.run_id
        assert fill.instrument_id == stream.instrument.instrument_id
        assert fill.venue == stream.instrument.venue
        assert fill.side == "buy"
        assert fill.at == at(orders[-1][1])
        assert fill.delivery_index == orders[-1][0]
        assert fill.quantity == D(1)
        assert fill.notional_quote == D("120")
        assert fill.fee_amount == D(0)
        assert fill.fee_asset_id == fill.quote_asset_id == "USD"
        assert fill.book_key == recovered.key
        assert fill.book_asof == recovered.asof
        assert fill.book_revision == recovered.revision
        assert [
            (
                str(level.price),
                level.native_quantity,
                level.base_quantity,
                level.notional_quote,
            )
            for level in fill.consumed_levels
        ] == [("120.00", D(1), D(1), D("120"))]
        assert len(snapshot.positions) == 1
        position = snapshot.positions[0]
        assert position.instrument_id == stream.instrument.instrument_id
        assert position.asset_id == "BTC"
        assert position.quantity == D(1)
        assert position.cost_basis_quote == D("120")
        assert position.realized_pnl_quote == D(0)
        assert position.mark_price == D("99")
        assert position.unrealized_pnl_quote == D("-21")
        assert position.reasons == ()

    def replay(engine, *, checkpoint=False):
        clock = ReplayClock()
        if prefix:
            assert_inactive(engine)
            for step in prefix[:-1]:
                feed(engine, clock, step)
                assert_inactive(engine, step.mono)
            feed(engine, clock, prefix[-1])
        else:
            clock.observe_frontier(at(created))
        check(engine, creation_delivery, created)
        for index, step in enumerate(suffix):
            feed(engine, clock, step)
            check(engine, step.batch.delivery_index, step.mono)
            if checkpoint and step.batch.delivery_index == orders[-2][0]:
                saved = engine.checkpoint()
                saved_step = step
                remaining = suffix[index + 1 :]
        if checkpoint:
            engine.restore(saved)
            check(engine, saved_step.batch.delivery_index, saved_step.mono)
            clock.reset()
            clock.observe_frontier(at(saved_step.mono))
            for step in remaining:
                feed(engine, clock, step)
                check(engine, step.batch.delivery_index, step.mono)

    store = PaperStore(path)
    try:
        engine = PaperEngine((stream, trade), store, source)
        clock = ReplayClock()
        for step in prefix:
            feed(engine, clock, step)
        run_id = engine.configure(
            config(stream.instrument, feed_latency_ns=feed_delay),
            now=at(created),
            delivery_index=creation_delivery,
            books=(baseline,),
        )
        clock.observe_frontier(at(created))
        check(engine, creation_delivery, created)
        for step in suffix:
            feed(engine, clock, step)
            for delivery, mono, _ in orders:
                if delivery == step.batch.delivery_index:
                    engine.submit(
                        request(stream), now=at(mono), delivery_index=delivery
                    )
            check(engine, step.batch.delivery_index, step.mono)
        engine.reset()
        replay(engine, checkpoint=True)
    finally:
        store.close()

    reopened = PaperStore(path)
    try:
        replay(PaperEngine((stream, trade), reopened, source, run_id=run_id))
    finally:
        reopened.close()


@pytest.mark.parametrize("feed_delay", (0, 30), ids=("immediate", "delayed"))
def test_first_rejected_native_snapshot_invalidates_d0_explicit_baseline(
    tmp_path, feed_delay
):
    stream, baseline, first = observation(asks=(("100", "3.00"),))
    trade = replace(
        stream, stream_id="history-trades", key=replace(stream.key, channel="trades")
    )
    reducer = BookReducer(stream.instrument, stream.key, segment_id="synthetic-segment")
    crossed = replace(
        first.events[0],
        ingest_ordinal=2,
        receive_mono_ns=110,
        receive_wall_ns=110,
        payload=BookUpdate(
            "snapshot",
            (
                LevelChange("bid", D("101"), D(2)),
                LevelChange("ask", D("100"), D(3)),
            ),
            stream.key.depth,
        ),
    )
    rejected = reducer.apply((crossed,))
    assert rejected.recovery is not None
    assert rejected.recovery.reason == "crossed_or_locked"
    assert rejected.book is reducer.book is None
    heartbeat = replace(
        crossed,
        stream_id=trade.stream_id,
        key=trade.key,
        ingest_ordinal=3,
        receive_mono_ns=140,
        receive_wall_ns=140,
        payload=Control("heartbeat"),
    )
    _, _, recovery = observation(
        stream.instrument,
        mono=150,
        delivery=3,
        bids=(("99", "2"),),
        asks=(("120.00", "3.00"),),
    )
    recovery_event = replace(recovery.events[0], ingest_ordinal=4)
    recovered = reducer.apply((recovery_event,)).book
    assert recovered is not None
    assert recovered.quality.integrity == "valid"
    matured = replace(
        heartbeat, ingest_ordinal=5, receive_mono_ns=190, receive_wall_ns=190
    )
    assert_invalid_baseline_history(
        tmp_path,
        stream,
        trade,
        (),
        baseline,
        100,
        (
            Step("", 110, RecordedBatch(1, (crossed,)), ()),
            Step("", 140, RecordedBatch(2, (heartbeat,)), ()),
            Step("", 150, RecordedBatch(3, (recovery_event,)), (recovered,)),
            Step("", 190, RecordedBatch(4, (matured,)), (recovered,)),
        ),
        ((1, 110, False), (2, 140, False), (4, 190, True)),
        recovered,
        feed_delay=feed_delay,
    )


@pytest.mark.parametrize("authority", ("obsolete-epoch", "other-key"))
def test_missing_native_projection_from_other_authority_preserves_d0_baseline(
    tmp_path, authority
):
    stream, _, first = observation(asks=(("100", "3"),))
    initial = replace(first.events[0], connection_epoch=1)
    baseline = (
        BookReducer(
            stream.instrument, stream.key, epoch=1, segment_id="synthetic-segment"
        )
        .apply((initial,))
        .book
    )
    assert baseline is not None
    other, _, other_first = observation(synthetic_instrument(base="ETH"))
    other = replace(other, stream_id="other-books")
    event = replace(
        initial if authority == "obsolete-epoch" else other_first.events[0],
        stream_id=stream.stream_id
        if authority == "obsolete-epoch"
        else other.stream_id,
        connection_epoch=0,
        ingest_ordinal=2,
        receive_mono_ns=110,
        receive_wall_ns=110,
        payload=BookUpdate(
            "snapshot",
            (
                LevelChange("bid", D("101"), D(2)),
                LevelChange("ask", D("100"), D(3)),
            ),
            stream.key.depth,
        ),
    )
    native = stream if authority == "obsolete-epoch" else other
    reducer = BookReducer(
        native.instrument,
        native.key,
        epoch=1 if authority == "obsolete-epoch" else 0,
        segment_id="synthetic-segment",
    )
    rejected = reducer.apply((event,))
    assert rejected.book is reducer.book is None
    assert rejected.recovery is not None
    assert rejected.recovery.reason == (
        "obsolete_epoch" if authority == "obsolete-epoch" else "crossed_or_locked"
    )
    store = PaperStore(tmp_path / "missing-other-authority.sqlite")
    try:
        engine = PaperEngine((stream, other), store, "synthetic:missing-authority")
        engine.configure(
            config(stream.instrument), now=at(100), delivery_index=0, books=(baseline,)
        )
        clock = ReplayClock()
        clock.observe_frontier(at(100))
        clock.advance(event)
        engine.on_batch(RecordedBatch(1, (event,)), (), clock)
        order = engine.submit(request(stream), now=at(110), delivery_index=1)
        assert order.status == "filled"
        (fill,) = engine.snapshot(None).fills
        assert fill.notional_quote == D("100")
        assert fill.book_key == baseline.key
        assert fill.book_asof == baseline.asof
        assert fill.book_revision == baseline.revision
        assert engine.frozen_reason is None
    finally:
        store.close()


@pytest.mark.parametrize("feed_delay", (0, 30), ids=("immediate", "delayed"))
@pytest.mark.parametrize("reason", ("crossed_or_locked", "sequence_gap"))
def test_rejected_retained_depth_invalidates_different_explicit_baseline(
    tmp_path, feed_delay, reason
):
    stream, _, first = observation(asks=(("100", "3.00"),))
    trade = replace(
        stream, stream_id="history-trades", key=replace(stream.key, channel="trades")
    )
    initial_event = replace(
        first.events[0], sequence=SequenceInfo("connection", last="1")
    )
    reducer = BookReducer(
        stream.instrument,
        stream.key,
        epoch=initial_event.connection_epoch,
        segment_id="synthetic-segment",
        sequence_validator=contiguous_sequence,
    )
    initial = reducer.apply((initial_event,)).book
    assert initial is not None
    assert initial.quality.integrity == "valid"

    def event(delivery, mono, payload, *, native=True):
        return replace(
            initial_event,
            ingest_ordinal=delivery,
            receive_mono_ns=mono,
            receive_wall_ns=mono,
            payload=payload,
            stream_id=stream.stream_id if native else trade.stream_id,
            key=stream.key if native else trade.key,
        )

    _, baseline, _ = observation(
        stream.instrument,
        mono=190,
        delivery=2,
        bids=(("99", "2"),),
        asks=(("110.00", "3.00"),),
    )
    gap = event(
        2,
        180,
        Gap(
            "history_loss",
            affected_streams=(stream.stream_id,),
        ),
        native=False,
    )
    rejected_event = event(
        3,
        210,
        BookUpdate(
            "snapshot",
            (
                LevelChange("bid", D("101"), D(2)),
                LevelChange("ask", D("100"), D("3.00")),
            ),
            stream.key.depth,
        ),
    )
    if reason == "sequence_gap":
        rejected_event = replace(
            rejected_event, payload=Control("heartbeat"), sequence=None
        )
    rejection = reducer.apply((rejected_event,))
    assert rejection.recovery is not None
    assert rejection.recovery.reason == reason
    invalid = rejection.book
    assert invalid is not None
    assert invalid.asof == initial.asof
    assert invalid.asks is initial.asks
    assert invalid.quality.integrity == "invalid"
    assert invalid.quality.lifecycle == "resynchronizing"
    _, _, recovery = observation(
        stream.instrument,
        mono=250,
        delivery=5,
        bids=(("99", "2"),),
        asks=(("120.00", "3.00"),),
    )
    recovery_event = replace(
        recovery.events[0], sequence=SequenceInfo("connection", last="2")
    )
    recovered = reducer.apply((recovery_event,)).book
    assert recovered is not None
    assert recovered.quality.integrity == "valid"

    def step(delivery, mono, envelope, book):
        return Step("", mono, RecordedBatch(delivery, (envelope,)), (book,))

    assert_invalid_baseline_history(
        tmp_path,
        stream,
        trade,
        (step(1, 100, initial_event, initial), step(2, 180, gap, initial)),
        baseline,
        200,
        (
            step(3, 210, rejected_event, invalid),
            # The fresh 110 baseline has matured by 240, without a recovery.
            step(4, 240, event(4, 240, Control("heartbeat"), native=False), invalid),
            step(5, 250, recovery_event, recovered),
            step(6, 290, event(6, 290, Control("heartbeat"), native=False), recovered),
        ),
        ((3, 210, False), (4, 240, False), (6, 290, True)),
        recovered,
        feed_delay=feed_delay,
    )


def test_healthy_same_asof_heartbeat_cannot_repair_explicit_invalid_baseline(tmp_path):
    stream, _, first = observation(asks=(("100", "3.00"),))
    trade = replace(
        stream, stream_id="history-trades", key=replace(stream.key, channel="trades")
    )
    initial_event = first.events[0]
    reducer = BookReducer(
        stream.instrument,
        stream.key,
        epoch=initial_event.connection_epoch,
        segment_id="synthetic-segment",
    )
    healthy = reducer.apply((initial_event,)).book
    assert healthy is not None
    baseline = replace(
        healthy,
        quality=replace(
            healthy.quality, integrity="invalid", lifecycle="resynchronizing"
        ),
    )
    heartbeat = replace(
        initial_event,
        ingest_ordinal=2,
        receive_mono_ns=110,
        receive_wall_ns=110,
        payload=Control("heartbeat"),
    )
    retained = reducer.apply((heartbeat,)).book
    assert retained is not None
    assert retained.asof == baseline.asof
    assert retained.quality.integrity == "valid"
    gap = replace(
        heartbeat,
        ingest_ordinal=3,
        receive_mono_ns=120,
        receive_wall_ns=120,
        stream_id=trade.stream_id,
        key=trade.key,
        payload=Gap("history_loss", affected_streams=(stream.stream_id,)),
    )
    _, _, recovery = observation(
        stream.instrument,
        mono=130,
        delivery=4,
        bids=(("99", "2"),),
        asks=(("120.00", "3.00"),),
    )
    recovery_event = recovery.events[0]
    recovered = reducer.apply((recovery_event,)).book
    assert recovered is not None
    assert recovered.quality.integrity == "valid"
    assert_invalid_baseline_history(
        tmp_path,
        stream,
        trade,
        (Step("", 100, first, (healthy,)),),
        baseline,
        100,
        (
            Step("", 110, RecordedBatch(2, (heartbeat,)), (retained,)),
            Step("", 120, RecordedBatch(3, (gap,)), (retained,)),
            Step("", 130, RecordedBatch(4, (recovery_event,)), (recovered,)),
        ),
        ((2, 110, False), (3, 120, False), (4, 130, True)),
        recovered,
    )


@pytest.mark.parametrize("creation_delivery", (0, 3), ids=("D0", "D3"))
@pytest.mark.parametrize("baseline", ("implicit", "empty", "current"))
@pytest.mark.parametrize(
    ("feed_delay", "order_delay"),
    ((0, 0), (20, 10), (20, 30)),
    ids=("immediate", "arrival-before-feed", "feed-before-arrival"),
)
def test_generated_creation_gap_and_recovery_histories(
    tmp_path, creation_delivery, baseline, feed_delay, order_delay
):
    instruments = (synthetic_instrument(), synthetic_instrument(base="ETH"))

    def observed(
        mono, delivery, quantity="1", *, name="valid", previous=(), frontier=None
    ):
        streams, books, steps = [], [], []
        projection = {book.key: book for book in previous}
        for index, (instrument, ask, bid) in enumerate(
            zip(instruments, ("100", "50"), ("99", "49"), strict=True)
        ):
            stream, book, batch = observation(
                instrument,
                mono=mono,
                delivery=delivery + index,
                asks=((ask, quantity),),
                bids=((bid, "2"),),
            )
            stream = replace(stream, stream_id=f"history-{instrument.base.asset_id}")
            streams.append(stream)
            books.append(book)
            event = replace(batch.events[0], stream_id=stream.stream_id)
            projection[book.key] = book
            steps.append(
                Step(
                    name,
                    mono if frontier is None else frontier,
                    RecordedBatch(delivery + index, (event,)),
                    tuple(projection.values()),
                )
            )
        return tuple(streams), tuple(books), tuple(steps)

    streams, initial_books, initial_steps = observed(100, 1)
    first = initial_steps[0].batch
    trade = replace(
        streams[0],
        stream_id="history-trades",
        key=replace(streams[0].key, channel="trades"),
    )
    cohort = (*streams, trade)
    created = 100 if creation_delivery == 0 else 200

    def control(name, mono, delivery, books, *, gap=False):
        event = replace(
            first.events[0],
            stream_id=trade.stream_id,
            key=trade.key,
            ingest_ordinal=delivery,
            receive_mono_ns=mono,
            receive_wall_ns=mono,
            payload=(
                Gap("history_loss", affected_streams=(streams[0].stream_id,))
                if gap
                else Control("heartbeat")
            ),
        )
        return Step(name, mono, RecordedBatch(delivery, (event,)), books)

    prefix = (
        *initial_steps,
        control("creation-gap", 200, 3, initial_books, gap=True),
    )
    suffix = [
        control("settled", created + 40, creation_delivery + 1, initial_books),
        control("gap", created + 50, creation_delivery + 2, initial_books, gap=True),
        control("frontier", created + 100, creation_delivery + 3, initial_books),
    ]
    # The update was received before the frontier but delivered after it. Its
    # original asof survives; feed delay starts at delivery, not at receive time.
    _, recovered, recovered_steps = observed(
        created + 90,
        creation_delivery + 4,
        name="late",
        previous=initial_books,
        frontier=created + 100,
    )
    suffix.extend(recovered_steps)
    suffix.append(control("recovered", created + 140, creation_delivery + 6, recovered))
    _, unchanged, unchanged_steps = observed(
        created + 180, creation_delivery + 7, name="retry", previous=recovered
    )
    suffix.extend(unchanged_steps)
    _, grown, grown_steps = observed(
        created + 220, creation_delivery + 9, "2", name="increase", previous=unchanged
    )
    suffix.extend(grown_steps)
    suffix.extend(
        (
            control("growth", created + 260, creation_delivery + 11, grown),
            control("sell", created + 300, creation_delivery + 12, grown),
            control("complete", created + 340, creation_delivery + 13, grown),
        )
    )

    initially_filled = {
        "BTC": baseline == "current" and order_delay >= feed_delay,
        "ETH": baseline != "empty" and order_delay >= feed_delay,
    }
    orders = []
    for name, mono, delivery, side, books in (
        ("creation", created, creation_delivery, "buy", initial_books),
        ("recovered", created + 140, creation_delivery + 6, "buy", recovered),
        ("retry", created + 180, creation_delivery + 8, "buy", unchanged),
        ("growth", created + 260, creation_delivery + 11, "buy", grown),
        ("sell", created + 300, creation_delivery + 12, "sell", grown),
    ):
        arrival = mono + order_delay
        fill_delivery = delivery
        # A callback drains earlier arrivals under the preceding delivery;
        # arrivals exactly at its frontier belong to that callback instead.
        for step in suffix:
            if step.batch.delivery_index <= delivery:
                continue
            if step.mono > arrival:
                break
            fill_delivery = step.batch.delivery_index
            if step.mono == arrival:
                break
        for stream, book in zip(streams, books, strict=True):
            asset = stream.instrument.base.asset_id
            succeeds = (
                initially_filled[asset]
                if name == "creation"
                else not initially_filled[asset]
                if name == "recovered"
                else name != "retry"
            )
            refusal = (
                "instrument_not_observed"
                if name == "creation"
                else "no_unreserved_depth"
            )
            orders.append(
                ExpectedOrder(
                    asset,
                    side,
                    delivery,
                    mono,
                    arrival,
                    fill_delivery,
                    book if succeeds else None,
                    None if succeeds else refusal,
                )
            )

    cfg = config(
        instruments[0], feed_latency_ns=feed_delay, order_latency_ns=order_delay
    )
    cfg = replace(
        cfg,
        balances=(*cfg.balances, InventoryBalance(instruments[1].venue, "ETH", D(0))),
        fees=(*cfg.fees, PaperFee(instruments[1].instrument_id, FREE)),
    )

    def feed(target, clock, step):
        for event in step.batch.events:
            clock.advance(event)
        target.on_batch(step.batch, step.books, clock)

    def check(target, step):
        missing = (
            ("BTC",)
            if step.name in ("gap", "frontier") or (step.name == "late" and feed_delay)
            else ()
        )
        assert_ledger(
            target,
            streams,
            orders,
            step.batch.delivery_index,
            step.mono,
            missing_marks=missing,
        )

    def submit_at(target, delivery):
        for planned in orders:
            if planned.delivery != delivery:
                continue
            stream = next(
                stream
                for stream in streams
                if stream.instrument.base.asset_id == planned.asset
            )
            target.submit(
                request(stream, side=planned.side),
                now=at(planned.submitted),
                delivery_index=delivery,
            )

    path = tmp_path / "histories.sqlite"
    store = PaperStore(path)
    try:
        engine = PaperEngine(cohort, store, "synthetic:history-ledger")
        clock = ReplayClock()
        if creation_delivery:
            for step in prefix:
                feed(engine, clock, step)
        else:
            engine.initialize_books(initial_books, at(created))
            assert not engine.observation_gap(
                "creation_loss",
                affected_keys=frozenset((streams[0].key,)),
                at=at(created),
            )
            clock.observe_frontier(at(created))
        unconfigured = engine.snapshot(at(created))
        assert unconfigured.run is None
        assert not unconfigured.balances
        assert not unconfigured.orders
        assert not unconfigured.fills
        kwargs = (
            {}
            if baseline == "implicit"
            else {"books": () if baseline == "empty" else initial_books}
        )
        run_id = engine.configure(
            cfg, now=at(created), delivery_index=creation_delivery, **kwargs
        )
        submit_at(engine, creation_delivery)
        assert_ledger(engine, streams, orders, creation_delivery, created)
        for step in suffix:
            feed(engine, clock, step)
            submit_at(engine, step.batch.delivery_index)
            check(engine, step)

        # Checkpoints are taken at the final durable command revision. Rewinding
        # must neither activate a positive-delivery run early nor lose D0 commands.
        engine.reset()
        clock.reset()
        if creation_delivery:
            assert_inactive(engine)
            for step in prefix[:-1]:
                feed(engine, clock, step)
                assert_inactive(engine, 100)
            before_creation = engine.checkpoint()
            feed(engine, clock, prefix[-1])
        else:
            clock.observe_frontier(at(created))
        assert_ledger(engine, streams, orders, creation_delivery, created)
        for index, step in enumerate(suffix):
            feed(engine, clock, step)
            check(engine, step)
            if step is recovered_steps[-1]:
                delayed_checkpoint = engine.checkpoint()
                continued_suffix = suffix[index + 1 :]
        engine.restore(delayed_checkpoint)
        clock.reset()
        clock.observe_frontier(at(created + 100))
        check(engine, recovered_steps[-1])
        for step in continued_suffix:
            feed(engine, clock, step)
            check(engine, step)
        if creation_delivery:
            engine.restore(before_creation)
            assert_inactive(engine, 100)
            clock.reset()
            clock.observe_frontier(at(100))
            feed(engine, clock, prefix[-1])
            assert_ledger(engine, streams, orders, creation_delivery, created)
            for step in suffix:
                feed(engine, clock, step)
                check(engine, step)
    finally:
        store.close()

    reopened = PaperStore(path)
    try:
        resumed = PaperEngine(
            cohort, reopened, "synthetic:history-ledger", run_id=run_id
        )
        clock = ReplayClock()
        if creation_delivery:
            assert_inactive(resumed)
            for step in prefix[:-1]:
                feed(resumed, clock, step)
                assert_inactive(resumed, 100)
            feed(resumed, clock, prefix[-1])
        else:
            clock.observe_frontier(at(created))
        assert_ledger(resumed, streams, orders, creation_delivery, created)
        for step in suffix:
            feed(resumed, clock, step)
            check(resumed, step)
        final = resumed.snapshot(at(created + 340))
        assert {balance.asset_id: balance.available for balance in final.balances} == {
            "USD": D("848"),
            "BTC": D(1),
            "ETH": D(1),
        }
        assert sum(fill.quantity for fill in final.fills) == 6
    finally:
        reopened.close()
