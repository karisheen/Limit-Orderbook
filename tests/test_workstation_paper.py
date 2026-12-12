"""Synthetic, deterministic accounting and cursor boundaries; no execution claims."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from decimal import Decimal
from threading import Barrier

import pytest

from src.workstation import paper
from src.workstation.book import BookReducer
from src.workstation.costs import FeeSchedule, InventoryBalance, _validate_price
from src.workstation.events import (
    BookUpdate,
    Control,
    Gap,
    LevelChange,
    SubscriptionKey,
    synthetic_envelope,
)
from src.workstation.instruments import OrderConstraints, synthetic_instrument
from src.workstation.paper import (
    MAX_DELAYED_BOOK_BYTES,
    PaperCheckpoint,
    PaperConfig,
    PaperEngine,
    PaperError,
    PaperFee,
    PaperOrderRequest,
    PaperStore,
)
from src.workstation.quality import ClockReading, EligibilityPolicy
from src.workstation.recording import RecordedBatch, StreamSpec
from src.workstation.replay import ReplayClock

D = Decimal
FREE = FeeSchedule(
    D("0"), provenance="explicit synthetic fee assumption", asof_wall_ns=1
)
FEE = replace(FREE, rate=D("0.01"))


def streaming_instrument(instrument=None):
    return replace(
        instrument or synthetic_instrument(),
        metadata_version="synthetic-streaming-v1",
        metadata_status="streaming_only",
        status="unknown",
        tick_size=None,
        lot_size=None,
        constraints=OrderConstraints(
            price_rule="unconstrained", size_rule="unconstrained"
        ),
    )


def observation(
    instrument=None,
    *,
    mono=100,
    asks=(("100", "1"), ("102", "2")),
    bids=(("99", "2"), ("98", "3")),
    delivery=1,
):
    instrument = instrument or synthetic_instrument()
    depth = max(10, len(asks), len(bids))
    key = SubscriptionKey.for_instrument(instrument, depth=depth)
    event = synthetic_envelope(
        instrument,
        BookUpdate(
            "snapshot",
            tuple(
                LevelChange(side, D(price), D(size))
                for side, levels in (("bid", bids), ("ask", asks))
                for price, size in levels
            ),
            depth,
        ),
        key=key,
        mono_ns=mono,
        ordinal=delivery,
    )
    reducer = BookReducer(
        instrument, key, segment_id="synthetic-segment", price_validator=_validate_price
    )
    book = reducer.apply((event,)).book
    assert book is not None
    stream = StreamSpec(
        event.stream_id, instrument, key, "fixture-v1", "fixture-config"
    )
    return stream, book, RecordedBatch(delivery, (event,))


def deliver(engine, book, batch):
    clock = ReplayClock()
    clock.advance(batch.events[0])
    engine.on_batch(batch, (book,), clock)
    return ClockReading(
        batch.events[0].clock_id,
        batch.events[0].receive_mono_ns,
        batch.events[0].receive_wall_ns,
    )


def config(instrument, *, cash="1000", inventory="0", fee=FREE, **kwargs):
    return PaperConfig(
        (
            InventoryBalance(instrument.venue, instrument.quote.asset_id, D(cash)),
            InventoryBalance(instrument.venue, instrument.base.asset_id, D(inventory)),
        ),
        (PaperFee(instrument.instrument_id, fee),),
        policy=EligibilityPolicy(max_age_ns=10_000),
        **kwargs,
    )


def setup(tmp_path, *, cfg=None, instrument=None):
    stream, book, batch = observation(instrument)
    store = PaperStore(tmp_path / "paper.sqlite")
    engine = PaperEngine((stream,), store, "synthetic:fixture-v1")
    now = deliver(engine, book, batch)
    engine.configure(cfg or config(stream.instrument), now=now, delivery_index=1)
    return store, engine, stream, book, now


def request(stream, quantity="1", side="buy", **kwargs):
    return PaperOrderRequest(
        stream.instrument.instrument_id, side, D(quantity), **kwargs
    )


def balances(engine, now):
    return {item.asset_id: item.available for item in engine.snapshot(now).balances}


def test_exact_notional_fees_and_average_cost_conserve_assets(tmp_path):
    instrument = synthetic_instrument()
    store, engine, stream, _, now = setup(tmp_path, cfg=config(instrument, fee=FEE))
    bought = engine.submit(request(stream, "3"), now=now, delivery_index=1)
    assert bought.status == "filled"
    snapshot = engine.snapshot(now)
    assert snapshot.fills[0].notional_quote == D("304")
    assert snapshot.fills[0].fee_amount == D("3.04")
    assert balances(engine, now) == {"BTC": D("3"), "USD": D("692.96")}
    position = snapshot.positions[0]
    assert position.cost_basis_quote == D("307.04")
    assert position.unrealized_pnl_quote == D("-10.04")
    sold = engine.submit(request(stream, "3", "sell"), now=now, delivery_index=1)
    assert sold.status == "filled"
    assert balances(engine, now) == {"BTC": D("0"), "USD": D("986.00")}
    position = engine.snapshot(now).positions[0]
    assert position.quantity == 0 and position.cost_basis_quote == 0
    assert position.realized_pnl_quote == D("-14.00")
    store.close()


def test_partial_fill_remainder_and_no_repeat_consumption(tmp_path):
    store, engine, stream, book, now = setup(tmp_path)
    order = engine.submit(request(stream, "4"), now=now, delivery_index=1)
    assert order.status == "partial" and order.filled_quantity == 3
    assert order.remaining_quantity == 1 and "ioc_remainder_cancelled" in order.reasons
    retry = engine.submit(request(stream), now=now, delivery_index=1)
    assert retry.filled_quantity == 0 and "no_unreserved_depth" in retry.reasons
    # Neither an unchanged resubscription nor a newer snapshot restores depth.
    engine.replace_streams((stream,), books=(book,), now=now)
    _, newer, batch = observation(stream.instrument, mono=110, delivery=2)
    now = deliver(engine, newer, batch)
    retry = engine.submit(request(stream), now=now, delivery_index=2)
    assert retry.filled_quantity == 0
    # Only the observed +1 at this price is newly available.
    _, larger, batch = observation(
        stream.instrument, mono=120, delivery=3, asks=(("100", "2"), ("102", "2"))
    )
    now = deliver(engine, larger, batch)
    replenished = engine.submit(request(stream, "2"), now=now, delivery_index=3)
    assert replenished.filled_quantity == 1
    assert sum(fill.quantity for fill in engine.snapshot(now).fills) == 4
    store.close()


def test_cash_and_inventory_include_fee_asset_and_never_go_negative(tmp_path):
    instrument = synthetic_instrument()
    store, engine, stream, _, now = setup(
        tmp_path, cfg=config(instrument, cash="101", fee=FEE)
    )
    order = engine.submit(request(stream, "2"), now=now, delivery_index=1)
    assert order.filled_quantity == 1 and "insufficient_cash" in order.reasons
    assert balances(engine, now) == {"BTC": D("1"), "USD": D("0")}
    sell = engine.submit(request(stream, "2", "sell"), now=now, delivery_index=1)
    assert sell.filled_quantity == 1 and "insufficient_inventory" in sell.reasons
    assert balances(engine, now)["USD"] == D("98.01")
    store.close()


def test_base_asset_fee_charges_received_or_additional_inventory(tmp_path):
    instrument = synthetic_instrument()
    fee = replace(FEE, asset_id=instrument.base.asset_id)
    store, engine, stream, _, now = setup(tmp_path, cfg=config(instrument, fee=fee))
    engine.submit(request(stream), now=now, delivery_index=1)
    assert balances(engine, now)["BTC"] == D("0.99")
    sell = engine.submit(request(stream, "1", "sell"), now=now, delivery_index=1)
    assert sell.filled_quantity == D("0.980")
    assert balances(engine, now)["BTC"] == D("0.00020")
    assert all(item.available >= 0 for item in engine.snapshot(now).balances)
    store.close()


def test_unmarketable_limit_is_cancelled_not_passive_and_native_lot_rejected(tmp_path):
    store, engine, stream, _, now = setup(tmp_path)
    order = engine.submit(
        request(stream, order_type="limit", limit_price=D("99")),
        now=now,
        delivery_index=1,
    )
    assert order.status == "cancelled" and order.filled_quantity == 0
    _, cheaper, batch = observation(
        stream.instrument,
        mono=110,
        asks=(("98", "1"),),
        bids=(("97", "1"),),
        delivery=2,
    )
    now = deliver(engine, cheaper, batch)
    assert not engine.snapshot(now).fills
    with pytest.raises(ValueError, match="increment"):
        engine.submit(request(stream, "0.0001"), now=now, delivery_index=2)
    store.close()


def test_minimum_notional_suppresses_small_partial_and_market_limit_caps(tmp_path):
    instrument = synthetic_instrument(
        constraints=OrderConstraints(
            min_notional=D("200"), min_notional_currency="USD", max_market_base=D("2")
        )
    )
    store, engine, stream, _, now = setup(
        tmp_path, instrument=instrument, cfg=config(instrument, cash="100")
    )
    with pytest.raises(PaperError, match="native_order_quantity_constraint"):
        engine.submit(request(stream, "3"), now=now, delivery_index=1)
    order = engine.submit(request(stream, "2"), now=now, delivery_index=1)
    assert order.filled_quantity == 0 and "below_order_minimum" in order.reasons
    assert balances(engine, now)["USD"] == 100
    store.close()


def test_unknown_future_and_third_asset_fees_never_fill(tmp_path):
    instrument = synthetic_instrument()
    store, engine, stream, _, now = setup(tmp_path)
    for fee, reason in (
        (FeeSchedule(), "unknown_fees"),
        (replace(FREE, asof_wall_ns=now.wall_ns + 1), "fee_date_in_future"),
        (replace(FREE, asset_id="OTHER"), "unsupported_fee_asset"),
    ):
        engine.configure(config(instrument, fee=fee), now=now, delivery_index=1)
        result = engine.submit(request(stream), now=now, delivery_index=1)
        assert result.filled_quantity == 0 and reason in result.reasons
    store.close()


def test_perpetual_contract_economics_are_explicitly_rejected(tmp_path):
    instrument = synthetic_instrument(market_type="perpetual")
    store, engine, stream, _, now = setup(tmp_path, instrument=instrument)
    with pytest.raises(PaperError, match="unsupported_perpetual"):
        engine.submit(request(stream), now=now, delivery_index=1)
    assert not engine.snapshot(now).orders
    store.close()


@pytest.mark.parametrize("market_type", ("spot", "perpetual"))
@pytest.mark.parametrize("order_type", ("market", "limit"))
@pytest.mark.parametrize("side", ("buy", "sell"))
def test_streaming_only_orders_reject_before_recording_or_accounting(
    tmp_path, market_type, order_type, side
):
    instrument = streaming_instrument(synthetic_instrument(market_type=market_type))
    store, engine, stream, _, now = setup(
        tmp_path, instrument=instrument, cfg=config(instrument, inventory="2")
    )
    before = engine.snapshot(now)
    options = {"order_type": order_type}
    if order_type == "limit":
        options["limit_price"] = D("100.123456789")
    with pytest.raises(PaperError, match="^instrument_metadata_unverified$"):
        engine.submit(
            request(stream, quantity="0.123456789", side=side, **options),
            now=now,
            delivery_index=1,
        )
    assert engine.snapshot(now) == before
    assert not before.orders and not before.fills
    store.close()


def test_streaming_only_inventory_has_no_mark_or_pnl_after_checkpoint_restore(
    tmp_path,
):
    instrument = streaming_instrument()
    store, engine, _, _, now = setup(
        tmp_path, instrument=instrument, cfg=config(instrument, inventory="2")
    )
    snapshot = engine.snapshot(now)
    assert len(snapshot.positions) == 1
    position = snapshot.positions[0]
    assert position.quantity == 2
    assert position.mark_price is None and position.unrealized_pnl_quote is None
    assert "instrument_metadata_unverified" in position.reasons
    checkpoint = engine.checkpoint()
    engine.restore(checkpoint)
    assert engine.snapshot(now) == snapshot
    archived = store.archived_snapshot(snapshot.run.run_id)
    assert archived is not None
    assert archived.run.instruments[0].metadata_status == "streaming_only"
    assert archived.run.instruments[0].lot_size is None
    store.close()


def test_pending_paper_order_cannot_fill_against_streaming_only_metadata(tmp_path):
    instrument = synthetic_instrument()
    store, engine, stream, book, now = setup(
        tmp_path, cfg=config(instrument, order_latency_ns=20)
    )
    pending = engine.submit(request(stream), now=now, delivery_index=1)
    assert pending.status == "pending"
    before = balances(engine, now)
    unverified = streaming_instrument(stream.instrument)
    engine.replace_streams(
        (replace(stream, instrument=unverified),),
        books=(replace(book, metadata_version=unverified.metadata_version),),
        now=now,
    )
    engine.advance_time(pending.arrival_at)
    snapshot = engine.snapshot(pending.arrival_at)
    order = snapshot.orders[0]
    assert order.status == "cancelled"
    assert order.filled_quantity == 0 and order.remaining_quantity == 1
    assert "instrument_metadata_unverified" in order.reasons
    assert not snapshot.fills
    assert balances(engine, pending.arrival_at) == before
    store.close()


def test_pending_cancel_and_skipped_arrival_use_only_previous_book(tmp_path):
    instrument = synthetic_instrument()
    cfg = config(instrument, decision_latency_ns=10, order_latency_ns=10)
    store, engine, stream, _, now = setup(tmp_path, cfg=cfg)
    pending = engine.submit(request(stream), now=now, delivery_index=1)
    cancelled = engine.submit(request(stream), now=now, delivery_index=1)
    at_cancel = replace(now, mono_ns=110, wall_ns=now.wall_ns + 10)
    assert (
        engine.cancel(cancelled.order_id, now=at_cancel, delivery_index=1).status
        == "cancelled"
    )
    _, later, batch = observation(
        instrument, mono=200, asks=(("200", "20"),), delivery=2
    )
    now = deliver(engine, later, batch)
    snapshot = engine.snapshot(now)
    assert len(snapshot.fills) == 1
    fill = snapshot.fills[0]
    assert fill.order_id == pending.order_id and fill.at.mono_ns == 120
    assert fill.notional_quote == 100 and fill.book_asof.receive_mono_ns == 100
    assert snapshot.orders[1].status == "cancelled"
    store.close()


def test_feed_latency_does_not_let_later_delivery_backfill_arrival(tmp_path):
    instrument = synthetic_instrument()
    cfg = config(instrument, feed_latency_ns=30, order_latency_ns=10)
    store, engine, stream, _, now = setup(tmp_path, cfg=cfg)
    pending = engine.submit(request(stream), now=now, delivery_index=1)
    _, later, batch = observation(instrument, mono=200, delivery=2)
    now = deliver(engine, later, batch)
    order = engine.snapshot(now).orders[0]
    assert order.order_id == pending.order_id and order.filled_quantity == 0
    assert "instrument_not_observed" in order.reasons
    store.close()


def test_rewind_resume_reopened_store_and_explicit_fork_preserve_original(tmp_path):
    store, engine, stream, _, now = setup(tmp_path)
    engine.submit(request(stream), now=now, delivery_index=1)
    _, second_book, second = observation(stream.instrument, mono=200, delivery=2)
    second_now = deliver(engine, second_book, second)
    engine.submit(request(stream), now=second_now, delivery_index=2)
    original = engine.snapshot(second_now)
    run_id = original.run.run_id
    engine.reset()
    assert not engine.snapshot(None).orders and not engine.snapshot(None).balances
    _, first_book, first = observation(stream.instrument)
    first_now = deliver(engine, first_book, first)
    prefix = engine.snapshot(first_now)
    assert len(prefix.orders) == len(prefix.fills) == 1
    assert balances(engine, first_now)["BTC"] == 1
    with pytest.raises(PaperError, match="future_commands_fork_required"):
        engine.submit(request(stream), now=first_now, delivery_index=1)
    checkpoint = engine.checkpoint()
    deliver(engine, second_book, second)
    assert engine.snapshot(second_now) == original
    engine.restore(checkpoint)
    assert engine.snapshot(first_now) == prefix
    fork_id = engine.configure(
        config(stream.instrument, cash="500"), now=first_now, delivery_index=1
    )
    assert fork_id != run_id and engine.snapshot(first_now).run.parent_run_id == run_id
    assert not engine.snapshot(first_now).orders
    store.close()
    reopened = PaperStore(tmp_path / "paper.sqlite")
    resumed = PaperEngine((stream,), reopened, "synthetic:fixture-v1", run_id=run_id)
    assert not resumed.snapshot(None).orders and not resumed.snapshot(None).balances
    deliver(resumed, first_book, first)
    deliver(resumed, second_book, second)
    assert resumed.snapshot(second_now) == original
    assert {run.run_id for run in reopened.list_run_summaries()} == {run_id, fork_id}
    reopened.close()


@pytest.mark.parametrize("corrupt_part", ("config", "instruments"))
def test_run_summaries_follow_revisions_and_revalidate_changed_payload(
    tmp_path, corrupt_part
):
    import json

    import src.workstation.paper as paper

    store, engine, stream, book, now = setup(tmp_path)
    run_id = engine.snapshot(now).run.run_id
    writer = PaperStore(tmp_path / "paper.sqlite")
    other = PaperEngine((stream,), writer, "synthetic:fixture-v1", run_id=run_id)
    _, _, initial = observation(stream.instrument)
    deliver(other, book, initial)
    try:
        summary = store.list_run_summaries()[0]
        assert summary.run_id == run_id
        assert summary.revision == 0
        assert not hasattr(summary, "config")
        assert not hasattr(summary, "instruments")
        assert store.list_run_summaries(source_id="synthetic:fixture-v1") == (summary,)
        assert store.list_run_summaries(source_id="synthetic:other") == ()
        other.submit(request(stream), now=now, delivery_index=1)
        revised = store.list_run_summaries()[0]
        assert revised == replace(summary, revision=1)
        # Resume still reads and validates full intent and every command.
        full, commands, baseline = store._load(run_id)
        assert full.config == engine.snapshot(now).run.config
        assert full.revision == len(commands) == 1
        assert baseline == ((stream.key,), (book,))

        edited = paper._encode(replace(full, parent_run_id="changed-parent"))
        with writer._db:
            writer._db.execute(
                "UPDATE runs SET payload=? WHERE run_id=?", (edited, run_id)
            )
        refreshed = store.list_run_summaries()[0]
        assert refreshed.parent_run_id == "changed-parent"
        assert refreshed.revision == 1
        # The durable codec accepts both SQLite BLOB and UTF-8 TEXT storage.
        with writer._db:
            writer._db.execute(
                "UPDATE runs SET payload=? WHERE run_id=?",
                (edited.decode("utf-8"), run_id),
            )
        assert store.list_run_summaries()[0] == refreshed

        corrupt = json.loads(edited)
        omitted = (
            corrupt["value"]["config"]
            if corrupt_part == "config"
            else corrupt["value"]["instruments"][0]
        )
        omitted["unexpected_field"] = "must still reject"
        with writer._db:
            writer._db.execute(
                "UPDATE runs SET payload=? WHERE run_id=?",
                (json.dumps(corrupt).encode(), run_id),
            )
        for _ in range(2):
            with pytest.raises(ValueError):
                store.list_run_summaries()
            with pytest.raises(ValueError):
                store._load(run_id)
        for limit in (0, 1001, True):
            with pytest.raises(ValueError, match="query limit"):
                store.list_run_summaries(limit=limit)
    finally:
        writer.close()
        store.close()
    assert not store._run_summaries
    assert store._run_summary_bytes == 0


@pytest.mark.parametrize("bound", ("entries", "bytes", "oversized"))
def test_run_summary_cache_is_bounded_without_omitting_history(
    tmp_path, monkeypatch, bound
):
    import src.workstation.paper as paper

    store, engine, stream, _book, now = setup(tmp_path)
    first_id = engine.snapshot(now).run.run_id
    second_id = engine.configure(config(stream.instrument), now=now, delivery_index=1)
    if bound == "entries":
        monkeypatch.setattr(paper, "MAX_RUN_SUMMARY_CACHE_ENTRIES", 1)
    else:
        monkeypatch.setattr(
            paper, "MAX_RUN_SUMMARY_CACHE_BYTES", 8192 if bound == "bytes" else 1
        )
    try:
        summaries = store.list_run_summaries()
        assert [run.run_id for run in summaries] == [second_id, first_id]
        assert store.list_run_summaries(limit=1) == summaries[:1]
        assert store._run_summary_bytes <= paper.MAX_RUN_SUMMARY_CACHE_BYTES
        assert len(store._run_summaries) <= paper.MAX_RUN_SUMMARY_CACHE_ENTRIES
        assert len(store._run_summaries) == (0 if bound == "oversized" else 1)
    finally:
        store.close()


def test_historical_paper_store_is_read_only_and_never_creates_or_migrates(tmp_path):
    import sqlite3

    missing = tmp_path / "missing.sqlite"
    with pytest.raises(sqlite3.OperationalError):
        PaperStore(missing, read_only=True)
    assert not missing.exists()
    writer, engine, _stream, _book, now = setup(tmp_path)
    path = tmp_path / "paper.sqlite"
    run_id = engine.snapshot(now).run.run_id
    reader = PaperStore(path, read_only=True)
    try:
        assert reader.list_run_summaries()[0].run_id == run_id
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            reader._db.execute("UPDATE runs SET revision=99")
        assert writer.list_run_summaries()[0].revision == 0
    finally:
        reader.close()
        writer.close()
    with sqlite3.connect(path) as legacy:
        legacy.execute("PRAGMA user_version=1")
    with pytest.raises(ValueError, match="unsupported paper schema"):
        PaperStore(path, read_only=True)
    with sqlite3.connect(path) as unchanged:
        assert unchanged.execute("PRAGMA user_version").fetchone()[0] == 1


def test_cohort_removal_disables_pending_fills_and_marks_but_retains_reservations(
    tmp_path,
):
    store, engine, stream, book, now = setup(tmp_path)
    engine.submit(request(stream), now=now, delivery_index=1)
    before = balances(engine, now)
    engine.replace_streams((), books=(), now=now)
    snapshot = engine.snapshot(now)
    assert snapshot.positions[0].mark_price is None
    assert "instrument_not_observed" in snapshot.positions[0].reasons
    removed = engine.submit(request(stream), now=now, delivery_index=1)
    assert not removed.filled_quantity
    engine.replace_streams((stream,), books=(book,), now=now)
    result = engine.submit(request(stream), now=now, delivery_index=1)
    assert result.filled_quantity == 1
    assert engine.snapshot(now).fills[-1].notional_quote == 102
    assert balances(engine, now)["BTC"] == before["BTC"] + 1
    store.close()


def test_initial_inventory_unknown_basis_is_not_fabricated_profit(tmp_path):
    instrument = synthetic_instrument()
    store, engine, stream, _, now = setup(
        tmp_path, cfg=config(instrument, inventory="2")
    )
    engine.submit(request(stream, "1", "sell"), now=now, delivery_index=1)
    position = engine.snapshot(now).positions[0]
    assert position.quantity == 1
    assert (
        position.cost_basis_quote
        is position.realized_pnl_quote
        is position.unrealized_pnl_quote
        is None
    )
    assert "unknown_initial_cost_basis" in position.reasons
    store.close()


def test_stale_selected_run_discloses_reload_and_cannot_mutate(tmp_path):
    store, engine, stream, _, now = setup(tmp_path)
    run_id = engine.snapshot(now).run.run_id
    other_store = PaperStore(tmp_path / "paper.sqlite")
    other = PaperEngine((stream,), other_store, "synthetic:fixture-v1", run_id=run_id)
    _, book, batch = observation(stream.instrument)
    deliver(other, book, batch)
    engine.submit(request(stream), now=now, delivery_index=1)
    assert "stale_run_reload_required" in other.snapshot(now).reasons
    assert not other.snapshot(now).orders
    with pytest.raises(PaperError, match="stale_run_reload_required"):
        other.submit(request(stream), now=now, delivery_index=1)
    other_store.close()
    store.close()


def test_two_simultaneous_connections_cannot_append_from_same_revision(tmp_path):
    store, engine, stream, book, now = setup(tmp_path)
    run_id = engine.snapshot(now).run.run_id
    store.close()
    barrier = Barrier(2)

    def compete():
        connection = PaperStore(tmp_path / "paper.sqlite")
        worker = PaperEngine(
            (stream,), connection, "synthetic:fixture-v1", run_id=run_id
        )
        _, _, batch = observation(stream.instrument)
        deliver(worker, book, batch)
        barrier.wait(timeout=5)
        try:
            worker.submit(request(stream), now=now, delivery_index=1)
            return "accepted"
        except PaperError as error:
            return str(error)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(pool.map(lambda _: compete(), range(2)))
    assert sorted(results) == ["accepted", "stale_run_reload_required"]
    reopened = PaperStore(tmp_path / "paper.sqlite")
    assert reopened.list_run_summaries()[0].revision == 1
    reopened.close()


@pytest.mark.parametrize(
    ("feed_latency", "order_latency", "filled"),
    [(0, 0, True), (30, 10, False), (30, 40, True)],
)
def test_feed_latency_activation_reconstructs_after_prior_observations(
    tmp_path, feed_latency, order_latency, filled
):
    stream, first_book, first = observation()
    store = PaperStore(tmp_path / "paper.sqlite")
    engine = PaperEngine((stream,), store, "synthetic:fixture-v1")
    deliver(engine, first_book, first)
    _, second_book, second = observation(stream.instrument, mono=200, delivery=2)
    now = deliver(engine, second_book, second)
    engine.configure(
        config(
            stream.instrument,
            feed_latency_ns=feed_latency,
            order_latency_ns=order_latency,
        ),
        now=now,
        delivery_index=2,
    )
    engine.submit(request(stream), now=now, delivery_index=2)
    _, third_book, third = observation(stream.instrument, mono=300, delivery=3)
    last = deliver(engine, third_book, third)
    expected = engine.snapshot(last)
    if filled:
        assert expected.orders[0].status == "filled"
        assert balances(engine, last) == {"BTC": D("1"), "USD": D("900")}
        assert expected.fills[0].book_asof == second_book.asof
        assert expected.fills[0].notional_quote == 100
    else:
        assert not expected.fills
        assert "instrument_not_observed" in expected.orders[0].reasons
    engine.reset()
    deliver(engine, first_book, first)
    deliver(engine, second_book, second)
    deliver(engine, third_book, third)
    assert engine.snapshot(last) == expected
    store.close()


def test_invalid_book_and_changed_subscription_depth_do_not_replenish(tmp_path):
    store, engine, stream, book, now = setup(tmp_path)
    engine.submit(request(stream, "3"), now=now, delivery_index=1)
    invalid = replace(
        book,
        asks=(),
        quality=replace(book.quality, integrity="invalid", lifecycle="resynchronizing"),
    )
    engine.replace_streams((stream,), books=(invalid,), now=now)
    engine.replace_streams((stream,), books=(book,), now=now)
    key = replace(stream.key, depth=20)
    engine.replace_streams(
        (replace(stream, key=key),), books=(replace(book, key=key),), now=now
    )
    order = engine.submit(request(stream), now=now, delivery_index=1)
    assert order.filled_quantity == 0 and "no_unreserved_depth" in order.reasons
    assert balances(engine, now)["BTC"] == 3
    store.close()


def test_pending_arrival_at_cohort_removal_cannot_use_removed_book(tmp_path):
    instrument = synthetic_instrument()
    store, engine, stream, book, now = setup(
        tmp_path, cfg=config(instrument, order_latency_ns=20)
    )
    pending = engine.submit(request(stream), now=now, delivery_index=1)
    arrival = replace(now, mono_ns=120, wall_ns=now.wall_ns + 20)
    engine.replace_streams((), books=(), now=arrival)
    frozen = engine.snapshot(arrival)
    order = frozen.orders[0]
    assert order == pending
    assert frozen.at == now and frozen.delivery_index == 1
    assert "observation_gap" in frozen.reasons
    engine.replace_streams((stream,), books=(book,), now=arrival)
    assert engine.snapshot(arrival) == frozen
    store.close()


def test_stale_arrival_and_clock_discontinuity_never_fill(tmp_path):
    instrument = synthetic_instrument()
    store, engine, stream, _, now = setup(
        tmp_path, cfg=config(instrument, order_latency_ns=20_000)
    )
    engine.submit(request(stream), now=now, delivery_index=1)
    _, book, batch = observation(instrument, mono=30_000, delivery=2)
    last = deliver(engine, book, batch)
    assert "stale" in engine.snapshot(last).orders[0].reasons
    engine.submit(request(stream), now=last, delivery_index=2)
    clock = ReplayClock()
    event = replace(batch.events[0], clock_id="new-source-clock", receive_mono_ns=1)
    clock.advance(event)
    engine.on_batch(RecordedBatch(3, (event,)), (), clock)
    frozen = engine.snapshot(clock.reading)
    assert frozen.orders[1].status == "pending"
    assert frozen.at == last and frozen.delivery_index == 2
    assert "observation_gap" in frozen.reasons
    assert not frozen.fills
    store.close()


def test_native_replay_frontier_without_wall_time_uses_known_fee_date_evidence(
    tmp_path,
):
    store, engine, stream, _, now = setup(tmp_path)
    frontier = ClockReading(now.clock_id, now.mono_ns)
    order = engine.submit(request(stream), now=frontier, delivery_index=1)
    assert order.status == "filled"
    assert order.arrival_at.wall_ns == now.wall_ns
    store.close()


def test_out_of_coverage_disappearance_is_not_observed_replenishment(tmp_path):
    store, engine, stream, _, now = setup(tmp_path)
    engine.submit(request(stream, "3"), now=now, delivery_index=1)
    _, truncated, second = observation(
        stream.instrument, mono=110, delivery=2, asks=(("100", "1"),)
    )
    now = deliver(engine, truncated, second)
    _, returned, third = observation(stream.instrument, mono=120, delivery=3)
    now = deliver(engine, returned, third)
    assert (
        engine.submit(request(stream), now=now, delivery_index=3).filled_quantity == 0
    )
    # A missing interior level is inside known coverage and really retires it.
    _, missing_inside, fourth = observation(
        stream.instrument, mono=130, delivery=4, asks=(("100", "1"), ("104", "1"))
    )
    now = deliver(engine, missing_inside, fourth)
    _, reappeared, fifth = observation(stream.instrument, mono=140, delivery=5)
    now = deliver(engine, reappeared, fifth)
    order = engine.submit(request(stream, "2"), now=now, delivery_index=5)
    assert order.filled_quantity == 2
    assert engine.snapshot(now).fills[-1].notional_quote == 204
    store.close()


def test_metadata_versions_are_causal_after_rewind_and_checkpoint_restore(tmp_path):
    store, engine, stream, book, now = setup(tmp_path)
    engine.submit(request(stream), now=now, delivery_index=1)
    original = engine.snapshot(now)
    checkpoint = engine.checkpoint()
    updated = replace(stream.instrument, metadata_version="synthetic-v2")
    updated_stream = replace(stream, instrument=updated)
    engine.replace_streams(
        (updated_stream,),
        books=(replace(book, metadata_version=updated.metadata_version),),
        now=now,
    )
    engine.reset()
    _, first_book, first = observation(stream.instrument)
    deliver(engine, first_book, first)
    assert engine.snapshot(now) == original
    engine.replace_streams(
        (updated_stream,),
        books=(replace(book, metadata_version=updated.metadata_version),),
        now=now,
    )
    engine.restore(checkpoint)
    assert engine.snapshot(now) == original
    store.close()


@pytest.mark.parametrize("authority_source", ("reopening_trade", "later_replacement"))
def test_precreation_restore_excludes_metadata_outside_saved_prefix(
    tmp_path, authority_source
):
    stream, book, first = observation()
    pinned = replace(stream.instrument, metadata_version="synthetic-v2")
    current = replace(stream, instrument=pinned)
    heartbeat = replace(
        first.events[0],
        ingest_ordinal=2,
        receive_mono_ns=200,
        receive_wall_ns=first.events[0].receive_wall_ns + 100,
        payload=Control("heartbeat"),
    )
    second = RecordedBatch(2, (heartbeat,))
    store = PaperStore(tmp_path / "paper.sqlite")
    try:
        engine = PaperEngine((stream,), store, "synthetic:fixture-v1")
        deliver(engine, book, first)
        at = deliver(engine, book, second)
        run_id = engine.configure(
            config(pinned), now=at, delivery_index=2, streams=(current,)
        )
        refused = engine.submit(request(current), now=at, delivery_index=2)
        assert refused.status == "cancelled" and refused.filled_quantity == 0
        assert refused.reasons == (
            "instrument_metadata_unavailable",
            "ioc_remainder_cancelled",
        )
        expected = engine.snapshot(at)
        assert expected.run.instruments == (pinned,)
        assert expected.orders == (refused,) and expected.fills == ()
        assert balances(engine, at) == {"USD": D("1000"), "BTC": D("0")}
        archived = store.archived_snapshot(run_id)
    finally:
        store.close()

    reopened = PaperStore(tmp_path / "paper.sqlite")
    try:
        streams = (current,)
        if authority_source == "reopening_trade":
            trade = replace(
                stream,
                stream_id="trade-stream",
                key=replace(stream.key, channel="trades"),
            )
            streams += (trade,)
        resumed = PaperEngine(streams, reopened, "synthetic:fixture-v1", run_id=run_id)
        before_creation = deliver(resumed, book, first)
        prefix = resumed.snapshot(before_creation)
        checkpoint = resumed.checkpoint()
        saved = paper._decode(checkpoint, PaperCheckpoint)
        assert not saved.activated and saved.applied == 0
        assert saved.instruments[0].metadata_version == pinned.metadata_version
        assert prefix.run.instruments == (pinned,)
        assert prefix.orders == () and prefix.fills == () and prefix.balances == ()

        deliver(resumed, book, second)
        assert resumed.snapshot(at) == expected
        assert balances(resumed, at) == {"USD": D("1000"), "BTC": D("0")}
        if authority_source == "later_replacement":
            resumed.replace_streams((stream,), books=(), now=at)
            assert (
                paper._decode(resumed.checkpoint(), PaperCheckpoint)
                .instruments[0]
                .metadata_version
                == stream.instrument.metadata_version
            )
        resumed.restore(checkpoint)
        assert resumed.snapshot(before_creation) == prefix
        assert resumed.checkpoint() == checkpoint
        deliver(resumed, book, second)
        restored = resumed.snapshot(at)
        assert restored == expected
        assert restored.run.instruments == (pinned,)
        assert restored.orders == (refused,) and restored.fills == ()
        assert balances(resumed, at) == {"USD": D("1000"), "BTC": D("0")}
        assert (
            paper._decode(resumed.checkpoint(), PaperCheckpoint).instruments
            == saved.instruments
        )
        assert reopened.archived_snapshot(run_id) == archived
    finally:
        reopened.close()


@pytest.mark.parametrize(
    "conflict", ("version", "base", "quote", "economics", "verification", "lexical")
)
def test_creation_metadata_rejects_conflicting_reopen_authority(tmp_path, conflict):
    stream, book, first = observation()
    pinned = replace(stream.instrument, metadata_version="synthetic-v2")
    current = replace(stream, instrument=pinned)
    store = PaperStore(tmp_path / "paper.sqlite")
    try:
        engine = PaperEngine((stream,), store, "synthetic:fixture-v1")
        at = deliver(engine, book, first)
        run_id = engine.configure(
            config(pinned), now=at, delivery_index=1, streams=(current,)
        )
        refused = engine.submit(request(current), now=at, delivery_index=1)
        assert refused.status == "cancelled" and refused.filled_quantity == 0
        assert "instrument_metadata_unavailable" in refused.reasons
        expected = engine.snapshot(at)
        assert not expected.fills
        assert balances(engine, at) == {"USD": D("1000"), "BTC": D("0")}
        archived = store.archived_snapshot(run_id)
    finally:
        store.close()

    altered = {
        "version": stream.instrument,
        "base": replace(pinned, base=replace(pinned.base, asset_id="OTHER")),
        "quote": replace(pinned, quote=replace(pinned.quote, asset_id="OTHER")),
        "economics": replace(pinned, contract_multiplier=D("2")),
        "verification": replace(
            streaming_instrument(pinned), metadata_version=pinned.metadata_version
        ),
        "lexical": replace(pinned, tick_size=D("0.010")),
    }[conflict]
    reopened = PaperStore(tmp_path / "paper.sqlite")
    try:
        with pytest.raises(PaperError, match="^paper_run_baseline_invalid$"):
            PaperEngine(
                (replace(current, instrument=altered),),
                reopened,
                "synthetic:fixture-v1",
                run_id=run_id,
            )
        assert reopened.archived_snapshot(run_id) == archived
        peer, _, _ = observation(synthetic_instrument(base="ETH"))
        resumed = PaperEngine(
            (current, peer), reopened, "synthetic:fixture-v1", run_id=run_id
        )
        deliver(resumed, book, first)
        assert resumed.snapshot(at) == expected
        _, fresh, second = observation(pinned, mono=200, delivery=2)
        later = deliver(resumed, fresh, second)
        filled = resumed.submit(request(current), now=later, delivery_index=2)
        assert filled.status == "filled" and filled.filled_quantity == 1
        assert resumed.snapshot(later).orders == (refused, filled)
        assert resumed.snapshot(later).fills[0].book_asof == fresh.asof
        assert balances(resumed, later) == {"USD": D("900"), "BTC": D("1")}
    finally:
        reopened.close()


def test_future_command_metadata_cannot_authorize_creation_book(tmp_path):
    stream, book, first = observation()
    pinned = replace(stream.instrument, metadata_version="synthetic-v2")
    current = replace(stream, instrument=pinned)
    _, fresh, second = observation(stream.instrument, mono=200, delivery=2)
    store = PaperStore(tmp_path / "paper.sqlite")
    try:
        engine = PaperEngine((stream,), store, "synthetic:fixture-v1")
        at = deliver(engine, book, first)
        run_id = engine.configure(
            config(pinned), now=at, delivery_index=1, streams=(current,)
        )
        refused = engine.submit(request(current), now=at, delivery_index=1)
        assert refused.status == "cancelled" and refused.filled_quantity == 0
        assert "instrument_metadata_unavailable" in refused.reasons

        # This same-owner replacement is causal at D2, not permission at D1.
        engine.replace_streams((stream,), books=(), now=at)
        later = deliver(engine, fresh, second)
        filled = engine.submit(request(stream, ".5"), now=later, delivery_index=2)
        assert filled.status == "filled" and filled.filled_quantity == D(".5")
        complete = engine.snapshot(later)
        assert complete.orders == (refused, filled)
        assert balances(engine, later) == {"USD": D("950"), "BTC": D(".5")}
        archived = store.archived_snapshot(run_id)

        engine.reset()
        deliver(engine, book, first)
        prefix = engine.snapshot(at)
        assert prefix.orders == (refused,) and not prefix.fills
        assert balances(engine, at) == {"USD": D("1000"), "BTC": D("0")}
        checkpoint = engine.checkpoint()
        deliver(engine, fresh, second)
        assert engine.snapshot(later) == complete
        engine.reset()
        engine.restore(checkpoint)
        assert engine.snapshot(at) == prefix
        deliver(engine, fresh, second)
        assert engine.snapshot(later) == complete
        assert store.archived_snapshot(run_id) == archived
    finally:
        store.close()

    reopened = PaperStore(tmp_path / "paper.sqlite")
    try:
        with pytest.raises(PaperError, match="^paper_run_baseline_invalid$"):
            PaperEngine((stream,), reopened, "synthetic:fixture-v1", run_id=run_id)
        resumed = PaperEngine(
            (current,), reopened, "synthetic:fixture-v1", run_id=run_id
        )
        deliver(resumed, book, first)
        assert resumed.snapshot(at) == prefix
        assert balances(resumed, at) == {"USD": D("1000"), "BTC": D("0")}
        deliver(resumed, fresh, second)
        assert resumed.snapshot(later) == complete
        _, next_book, third = observation(stream.instrument, mono=300, delivery=3)
        continued_at = deliver(resumed, next_book, third)
        continued = resumed.submit(
            request(stream, ".5"), now=continued_at, delivery_index=3
        )
        assert continued.status == "filled" and continued.filled_quantity == D(".5")
        assert resumed.snapshot(continued_at).orders == (refused, filled, continued)
        assert balances(resumed, continued_at) == {"USD": D("900"), "BTC": D("1")}
        assert resumed.snapshot(continued_at).fills[-1].book_asof == next_book.asof
    finally:
        reopened.close()


def test_source_clock_discontinuity_freezes_run_until_explicit_new_run(tmp_path):
    store, engine, stream, book, now = setup(tmp_path)
    engine.submit(request(stream), now=now, delivery_index=1)
    original_balances = engine.snapshot(now).balances
    original_run = engine.snapshot(now).run.run_id
    _, _, batch = observation(stream.instrument, mono=200, delivery=2)
    event = replace(batch.events[0], clock_id="different-clock")
    changed = replace(
        book,
        asof=replace(book.asof, clock_id="different-clock", receive_mono_ns=200),
        quality=replace(
            book.quality,
            clock_id="different-clock",
            last_healthy_observation_mono_ns=200,
            last_book_observation_mono_ns=200,
        ),
    )
    now = deliver(engine, changed, RecordedBatch(2, (event,)))
    snapshot = engine.snapshot(now)
    assert snapshot.balances == original_balances
    assert "run_source_clock_mismatch" in snapshot.reasons
    assert snapshot.positions[0].mark_price is None
    with pytest.raises(PaperError, match="run_source_clock_mismatch"):
        engine.submit(request(stream), now=now, delivery_index=2)
    # Returning to the original clock does not silently reactivate the old run.
    _, returned, third = observation(stream.instrument, mono=300, delivery=3)
    now = deliver(engine, returned, third)
    with pytest.raises(PaperError, match="run_source_clock_mismatch"):
        engine.submit(request(stream), now=now, delivery_index=3)
    new_run = engine.configure(config(stream.instrument), now=now, delivery_index=3)
    assert new_run != original_run
    assert engine.submit(request(stream), now=now, delivery_index=3).status == "filled"
    assert (
        next(
            run for run in store.list_run_summaries() if run.run_id == original_run
        ).revision
        == 1
    )
    store.close()


def test_hyperliquid_spot_significant_digit_limits_use_native_protocol_rule(tmp_path):
    instrument = synthetic_instrument(
        constraints=OrderConstraints(price_rule="hyperliquid_significant_digits"),
    )
    instrument = replace(instrument, tick_size=None)
    store, engine, stream, _, now = setup(tmp_path, instrument=instrument)
    filled = engine.submit(
        request(stream, order_type="limit", limit_price=D("100.01")),
        now=now,
        delivery_index=1,
    )
    assert filled.status == "filled" and filled.filled_quantity == 1
    with pytest.raises(ValueError, match="hyperliquid_variable_price_rule"):
        engine.submit(
            request(stream, order_type="limit", limit_price=D("100.001")),
            now=now,
            delivery_index=1,
        )
    store.close()


def test_nonmarketable_levels_do_not_create_false_cash_exclusions(tmp_path):
    instrument = synthetic_instrument()
    store, engine, stream, _, now = setup(tmp_path, cfg=config(instrument, cash="100"))
    order = engine.submit(
        request(stream, "2", order_type="limit", limit_price=D("100")),
        now=now,
        delivery_index=1,
    )
    assert order.filled_quantity == 1
    assert "limit_price_reached" in order.reasons
    assert "insufficient_cash" not in order.reasons
    assert balances(engine, now)["USD"] == 0
    store.close()


def test_sparse_reservations_track_only_consumed_prices_and_observed_increases(
    tmp_path,
):
    stream, book, batch = observation()
    store = PaperStore(tmp_path / "paper.sqlite")
    engine = PaperEngine((stream,), store, "synthetic:fixture-v1")
    now = deliver(engine, book, batch)
    assert not engine._reservations
    engine.configure(config(stream.instrument), now=now, delivery_index=1)
    assert not engine._reservations
    engine.submit(request(stream), now=now, delivery_index=1)
    assert len(engine._reservations) == 1
    _, decreased, second = observation(
        stream.instrument, mono=110, delivery=2, asks=(("100", ".5"), ("102", "2"))
    )
    now = deliver(engine, decreased, second)
    _, increased, third = observation(
        stream.instrument, mono=120, delivery=3, asks=(("100", "1.5"), ("102", "2"))
    )
    now = deliver(engine, increased, third)
    filled = engine.submit(request(stream), now=now, delivery_index=3)
    assert filled.filled_quantity == 1
    assert engine.snapshot(now).fills[-1].notional_quote == 100
    assert balances(engine, now)["BTC"] == 2
    assert len(engine._reservations) == 1
    store.close()


def test_delayed_books_have_conservative_byte_bound_and_checkpoint_restores_charge(
    tmp_path,
):
    asks = tuple((str(D("100") + D(".01") * index), "1") for index in range(1000))
    bids = tuple((str(D("99") - D(".01") * index), "1") for index in range(1000))
    stream, book, batch = observation(asks=asks, bids=bids)
    store = PaperStore(tmp_path / "paper.sqlite")
    engine = PaperEngine((stream,), store, "synthetic:fixture-v1")
    now = deliver(engine, book, batch)
    engine.configure(
        config(stream.instrument, feed_latency_ns=100_000), now=now, delivery_index=1
    )
    checkpoint = engine.checkpoint()
    with pytest.raises(PaperError, match="feed_latency_byte_limit"):
        for index in range(2, 100):
            deliver(
                engine,
                replace(book, revision=index),
                RecordedBatch(index, batch.events),
            )
    assert 0 < engine._delayed_bytes <= MAX_DELAYED_BOOK_BYTES
    assert not engine.snapshot(now).fills
    engine.restore(checkpoint)
    assert engine.checkpoint() == checkpoint
    engine.replace_streams((), books=(), now=now)
    assert engine._delayed_bytes == 0
    store.close()


def test_live_time_settles_arrival_without_delivery_and_archives_exact_restart_state(
    tmp_path,
):
    instrument = synthetic_instrument()
    store, engine, stream, _, now = setup(
        tmp_path, cfg=config(instrument, order_latency_ns=20)
    )
    order = engine.submit(request(stream), now=now, delivery_index=1)
    pending_archive = store.archived_snapshot(order.run_id)
    assert pending_archive.orders[0].status == "pending"
    before = replace(now, mono_ns=119, wall_ns=now.wall_ns + 19)
    engine.advance_time(before)
    assert not engine.snapshot(before).fills
    arrival = replace(now, mono_ns=120, wall_ns=now.wall_ns + 20)
    engine.advance_time(arrival)
    active = engine.snapshot(arrival)
    archived = store.archived_snapshot(order.run_id)
    assert active.delivery_index == archived.delivery_index == 1
    assert active.fills == archived.fills
    assert active.balances == archived.balances
    assert archived.fills[0].at == arrival
    assert archived.fills[0].book_asof.receive_mono_ns == 100
    assert "archived_not_live_projection" in archived.reasons
    assert "archived_not_live_projection" not in active.reasons
    later = replace(now, mono_ns=200, wall_ns=now.wall_ns + 100)
    engine.advance_time(later)
    assert store.archived_snapshot(order.run_id) == archived
    with pytest.raises(PaperError, match="cursor_clock_mismatch"):
        engine.advance_time(replace(later, clock_id="another-owner-clock"))
    store.close()
    reopened = PaperStore(tmp_path / "paper.sqlite")
    assert reopened.archived_snapshot(order.run_id) == archived
    fresh = PaperEngine(
        (stream,), reopened, "synthetic:fixture-v1", run_id=order.run_id
    )
    assert not fresh.snapshot(None).orders and not fresh.snapshot(None).balances
    assert reopened.archived_snapshot("unknown") is None
    reopened.close()


def test_rewind_cannot_replace_later_transition_archive(tmp_path):
    store, engine, stream, _, now = setup(tmp_path)
    first_order = engine.submit(request(stream), now=now, delivery_index=1)
    _, second_book, second = observation(stream.instrument, mono=200, delivery=2)
    later = deliver(engine, second_book, second)
    engine.submit(request(stream), now=later, delivery_index=2)
    archived = store.archived_snapshot(first_order.run_id)
    engine.reset()
    _, first_book, first = observation(stream.instrument)
    deliver(engine, first_book, first)
    assert len(engine.snapshot(now).fills) == 1
    assert store.archived_snapshot(first_order.run_id) == archived
    assert len(archived.fills) == 2
    assert archived.delivery_index == 2
    store.close()


def test_stale_observer_cannot_overwrite_newer_archive(tmp_path):
    instrument = synthetic_instrument()
    store, engine, stream, _, now = setup(
        tmp_path, cfg=config(instrument, order_latency_ns=20)
    )
    order = engine.submit(request(stream), now=now, delivery_index=1)
    other_store = PaperStore(tmp_path / "paper.sqlite")
    other = PaperEngine(
        (stream,), other_store, "synthetic:fixture-v1", run_id=order.run_id
    )
    _, first_book, first = observation(instrument)
    deliver(other, first_book, first)
    cancellation = replace(now, mono_ns=110, wall_ns=now.wall_ns + 10)
    engine.cancel(order.order_id, now=cancellation, delivery_index=1)
    archived = store.archived_snapshot(order.run_id)
    _, second_book, second = observation(instrument, mono=200, delivery=2)
    later = deliver(other, second_book, second)
    assert "stale_run_reload_required" in other.snapshot(later).reasons
    assert other_store.archived_snapshot(order.run_id) == archived
    assert archived.orders[0].status == "cancelled"
    assert not archived.fills
    other_store.close()
    store.close()


def test_legacy_paper_schema_migrates_without_losing_commands(tmp_path):
    import sqlite3

    store, engine, stream, _, now = setup(tmp_path)
    order = engine.submit(request(stream), now=now, delivery_index=1)
    store.close()
    # Exercise archive migration while retaining separately proven creation
    # evidence: a genuine v1 run without a baseline is historical-only.
    with sqlite3.connect(tmp_path / "paper.sqlite") as legacy:
        legacy.execute("DROP TABLE archives")
        legacy.execute("PRAGMA user_version=1")
    reopened = PaperStore(tmp_path / "paper.sqlite")
    assert reopened.list_run_summaries()[0].revision == 1
    assert reopened.archived_snapshot(order.run_id) is None
    resumed = PaperEngine(
        (stream,), reopened, "synthetic:fixture-v1", run_id=order.run_id
    )
    _, book, batch = observation(stream.instrument)
    deliver(resumed, book, batch)
    archived = reopened.archived_snapshot(order.run_id)
    assert archived.orders[0].status == "filled"
    assert archived.fills[0].quantity == 1
    reopened.close()


def test_live_frontier_does_not_regress_for_a_queued_older_receive_stamp(tmp_path):
    instrument = synthetic_instrument()
    store, engine, stream, _, now = setup(
        tmp_path, cfg=config(instrument, feed_latency_ns=30, order_latency_ns=36)
    )
    at140 = replace(now, mono_ns=140, wall_ns=now.wall_ns + 40)
    engine.advance_time(at140)
    pending = engine.submit(request(stream), now=at140, delivery_index=1)
    at150 = replace(now, mono_ns=150, wall_ns=now.wall_ns + 50)
    engine.advance_time(at150)
    _, queued, second = observation(
        instrument, mono=145, delivery=2, asks=(("200", "1"),)
    )
    deliver(engine, queued, second)
    assert engine.snapshot(None).at.mono_ns == 150
    arrival = replace(now, mono_ns=176, wall_ns=now.wall_ns + 76)
    engine.advance_time(arrival)
    fill = engine.snapshot(arrival).fills[0]
    assert fill.order_id == pending.order_id
    assert fill.notional_quote == 100
    assert fill.book_asof.receive_mono_ns == 100
    assert engine.snapshot(arrival).delivery_index == 2
    store.close()


@pytest.mark.parametrize(
    "payload",
    (
        Gap("sequence_gap", first_missing_ordinal=2, last_missing_ordinal=4),
        Control("reset", "resubscribe"),
        Control("disconnect", "transport_closed"),
        Control("source_change", "replacement_source"),
        Control("rejection", "subscription_rejected"),
    ),
)
def test_canonical_gap_freezes_pending_prefix_before_arrival(tmp_path, payload):
    i = synthetic_instrument()
    store, engine, stream, book, at = setup(
        tmp_path, cfg=config(i, order_latency_ns=20)
    )
    pending = engine.submit(request(stream), now=at, delivery_index=1)
    before = engine.snapshot(at)
    _, replacement, batch = observation(i, mono=200, delivery=2)
    event = replace(batch.events[0], payload=payload)
    now = deliver(engine, replacement, RecordedBatch(2, (event,)))
    frozen = engine.snapshot(now)
    assert frozen.at == before.at and frozen.delivery_index == before.delivery_index
    assert frozen.orders == (pending,) and frozen.balances == before.balances
    assert not frozen.fills and "observation_gap" in frozen.reasons
    provenance = json.loads(engine.frozen_reason.removeprefix("observation_gap:"))
    assert payload.reason_code in provenance["reason"]
    assert "delivery=2" in provenance["reason"]
    assert provenance["at"]["mono_ns"] == 200
    assert provenance["affected_keys"][0]["instrument_id"] == i.instrument_id
    _, recovered, third = observation(i, mono=300, delivery=3)
    deliver(engine, recovered, third)
    engine.replace_streams((stream,), books=(recovered,), now=now)
    assert engine.snapshot(now) == frozen
    with pytest.raises(PaperError, match="observation_gap"):
        engine.advance_time(now)
    with pytest.raises(PaperError, match="observation_gap"):
        engine.submit(request(stream), now=now, delivery_index=3)
    store.close()


@pytest.mark.parametrize("scope", ("trade", "foreign", "capture_only", "empty"))
def test_unrelated_gap_does_not_corrupt_native_pending_accounting(tmp_path, scope):
    i = synthetic_instrument()
    store, engine, stream, book, at = setup(
        tmp_path, cfg=config(i, order_latency_ns=20)
    )
    engine.submit(request(stream), now=at, delivery_index=1)
    trade_stream = replace(
        stream, stream_id="trade-stream", key=replace(stream.key, channel="trades")
    )
    engine.replace_streams((stream, trade_stream), books=(book,), now=at)
    _, _, batch = observation(i, mono=120, delivery=2)
    event = replace(batch.events[0], payload=Gap("unrelated"))
    if scope == "trade":
        event = replace(event, stream_id=trade_stream.stream_id, key=trade_stream.key)
    elif scope == "foreign":
        event = replace(event, stream_id="foreign-stream")
    elif scope == "capture_only":
        event = replace(
            event, payload=Gap("capture_only", continuity_lost=False, capture_lost=True)
        )
    else:
        assert not engine.observation_gap(
            "empty_scope", affected_keys=frozenset(), at=at
        )
        event = replace(event, payload=Control("heartbeat"))
    clock = ReplayClock()
    clock.observe_frontier(at)
    clock.advance(event)
    engine.on_batch(RecordedBatch(2, (event,)), (book,), clock)
    now = clock.reading
    assert now is not None
    assert engine.frozen_reason is None
    assert engine.snapshot(now).orders[0].status == "filled"
    assert engine.snapshot(now).fills[0].at.mono_ns == 120
    store.close()


def test_trade_envelope_gap_targets_explicitly_affected_book_stream(tmp_path):
    i = synthetic_instrument()
    store, engine, stream, book, at = setup(
        tmp_path, cfg=config(i, order_latency_ns=20)
    )
    engine.submit(request(stream), now=at, delivery_index=1)
    _, _, batch = observation(i, mono=120, delivery=2)
    event = replace(
        batch.events[0],
        stream_id="trade-stream",
        key=replace(stream.key, channel="trades"),
        payload=Gap("shared_connection_lost", affected_streams=(stream.stream_id,)),
    )
    deliver(engine, book, RecordedBatch(2, (event,)))
    assert engine.frozen_reason.startswith("observation_gap:")
    assert engine.snapshot(at).orders[0].status == "pending"
    assert not engine.snapshot(at).fills
    store.close()


@pytest.mark.parametrize("prior_run", ("none", "idle", "pending"))
@pytest.mark.parametrize("creation_delivery", (2, 3))
def test_new_run_after_trade_gap_replays_explicit_creation_baseline(
    tmp_path, prior_run, creation_delivery
):
    stream, book, first = observation(asks=(("100", "1"),))
    trade = replace(
        stream, stream_id="trade-stream", key=replace(stream.key, channel="trades")
    )
    streams = (stream, trade)
    gap = replace(
        first.events[0],
        stream_id=trade.stream_id,
        key=trade.key,
        ingest_ordinal=2,
        receive_mono_ns=200,
        receive_wall_ns=200,
        payload=Gap("shared_connection_lost", affected_streams=(stream.stream_id,)),
    )
    history = [(first, book), (RecordedBatch(2, (gap,)), book)]
    if creation_delivery == 3:
        heartbeat = replace(
            gap,
            ingest_ordinal=3,
            receive_mono_ns=300,
            receive_wall_ns=300,
            payload=Control("heartbeat"),
        )
        history.append((RecordedBatch(3, (heartbeat,)), book))
    store = PaperStore(tmp_path / "paper.sqlite")
    clock = ReplayClock()
    engine = PaperEngine(streams, store, "synthetic:fixture-v1")

    def feed(target, batch, retained):
        clock.advance(batch.events[0])
        target.on_batch(batch, (retained,), clock)

    try:
        feed(engine, first, book)
        if prior_run != "none":
            engine.configure(
                config(stream.instrument, order_latency_ns=20),
                now=clock.reading,
                delivery_index=1,
                books=(book,),
                streams=streams,
            )
            if prior_run == "pending":
                engine.submit(request(stream), now=clock.reading, delivery_index=1)
        for batch, retained in history[1:]:
            feed(engine, batch, retained)
        assert (engine.frozen_reason is not None) == (prior_run == "pending")
        run_id = engine.configure(
            config(stream.instrument),
            now=clock.reading,
            delivery_index=creation_delivery,
            books=(book,),
            streams=streams,
        )
        order = engine.submit(
            request(stream, ".5"),
            now=clock.reading,
            delivery_index=creation_delivery,
        )
        assert order.status == "filled" and order.filled_quantity == D(".5")
        expected = engine.snapshot(clock.reading)
        assert expected.fills[0].book_asof == book.asof
        assert balances(engine, clock.reading) == {"USD": D("950"), "BTC": D(".5")}

        engine.reset()
        clock.reset()
        for batch, retained in history:
            feed(engine, batch, retained)
            if batch.delivery_index < creation_delivery:
                prefix = engine.snapshot(clock.reading)
                assert not prefix.orders and not prefix.fills and not prefix.balances
        assert engine.snapshot(clock.reading) == expected

        # A later loss in this activated run cannot reuse the creation exception.
        lost = replace(
            gap,
            ingest_ordinal=creation_delivery + 1,
            receive_mono_ns=400,
            receive_wall_ns=400,
            connection_epoch=1,
        )
        history.append((RecordedBatch(creation_delivery + 1, (lost,)), book))
        feed(engine, *history[-1])
        refused = engine.submit(
            request(stream), now=clock.reading, delivery_index=creation_delivery + 1
        )
        assert refused.status == "cancelled" and not refused.filled_quantity
        tick = replace(
            lost,
            ingest_ordinal=creation_delivery + 2,
            receive_mono_ns=500,
            receive_wall_ns=500,
            payload=Control("heartbeat"),
        )
        history.append((RecordedBatch(creation_delivery + 2, (tick,)), book))
        feed(engine, *history[-1])
        refused = engine.submit(
            request(stream), now=clock.reading, delivery_index=creation_delivery + 2
        )
        assert refused.status == "cancelled" and not refused.filled_quantity

        # Fresh native evidence restores eligibility, not already consumed depth.
        update = replace(
            first.events[0],
            ingest_ordinal=creation_delivery + 3,
            receive_mono_ns=600,
            receive_wall_ns=600,
            connection_epoch=1,
        )
        reducer = BookReducer(
            stream.instrument,
            stream.key,
            segment_id=update.segment_id,
            epoch=1,
            price_validator=_validate_price,
        )
        recovered = reducer.apply((update,)).book
        assert recovered is not None
        history.append((RecordedBatch(creation_delivery + 3, (update,)), recovered))
        feed(engine, *history[-1])
        remaining = engine.submit(
            request(stream), now=clock.reading, delivery_index=creation_delivery + 3
        )
        assert remaining.status == "partial" and remaining.filled_quantity == D(".5")
        complete = engine.snapshot(clock.reading)
        assert balances(engine, clock.reading) == {"USD": D("900"), "BTC": D("1")}
        engine.reset()
        clock.reset()
        for batch, retained in history:
            feed(engine, batch, retained)
        assert engine.snapshot(clock.reading) == complete
    finally:
        store.close()

    reopened = PaperStore(tmp_path / "paper.sqlite")
    try:
        resumed = PaperEngine(streams, reopened, "synthetic:fixture-v1", run_id=run_id)
        clock.reset()
        for batch, retained in history:
            feed(resumed, batch, retained)
            if batch.delivery_index == creation_delivery:
                # Later durable commands add only the pending-history reason.
                prefix = resumed.snapshot(clock.reading)
                assert (
                    prefix.orders == expected.orders and prefix.fills == expected.fills
                )
                assert prefix.balances == expected.balances
            assert resumed.frozen_reason is None
        assert resumed.snapshot(clock.reading) == complete
    finally:
        reopened.close()


@pytest.mark.parametrize("feed_latency", (0, 5))
@pytest.mark.parametrize("restart", ("reset", "reopen"))
def test_explicit_baseline_survives_retained_projections_until_native_update(
    tmp_path, feed_latency, restart
):
    stream, retained, first = observation(asks=(("100", "1"),))
    trade = replace(
        stream, stream_id="trade-stream", key=replace(stream.key, channel="trades")
    )
    streams = (stream, trade)
    _, accepted, _ = observation(
        stream.instrument,
        mono=190,
        asks=(("110.00", "1.00"),),
        bids=(("109.00", "2.00"),),
    )

    def callback(spec, delivery, mono, payload):
        event = replace(
            first.events[0],
            stream_id=spec.stream_id,
            key=spec.key,
            ingest_ordinal=delivery,
            receive_mono_ns=mono,
            receive_wall_ns=mono,
            payload=payload,
        )
        return RecordedBatch(delivery, (event,))

    gap = callback(
        trade,
        2,
        200,
        Gap("shared_connection_lost", affected_streams=(stream.stream_id,)),
    )
    history = [(first, retained), (gap, retained)]
    store = PaperStore(tmp_path / "paper.sqlite")
    engine = PaperEngine(streams, store, "synthetic:fixture-v1")
    try:
        for batch, book in history:
            at = deliver(engine, book, batch)
        run_id = engine.configure(
            config(
                stream.instrument,
                fee=FEE,
                feed_latency_ns=feed_latency,
                order_latency_ns=20,
            ),
            now=at,
            delivery_index=2,
            books=(accepted,),
            streams=streams,
        )
        pending = engine.submit(request(stream), now=at, delivery_index=2)
        assert pending.status == "pending" and pending.arrival_at.mono_ns == 220

        # Neither an unrelated trade nor a same-key control is new book evidence.
        heartbeat = callback(trade, 3, 210, Control("heartbeat"))
        history.append((heartbeat, retained))
        at = deliver(engine, retained, heartbeat)
        assert not engine.snapshot(at).fills
        heartbeat = callback(stream, 4, 220, Control("heartbeat"))
        history.append((heartbeat, retained))
        at = deliver(engine, retained, heartbeat)
        expected = engine.snapshot(at)
        assert expected.orders[0].status == "filled"
        (fill,) = expected.fills
        assert fill.order_id == pending.order_id and fill.quantity == D("1")
        assert fill.at.mono_ns == 220
        assert fill.book_asof == accepted.asof
        assert fill.book_key == accepted.key and fill.book_revision == accepted.revision
        assert fill.book_asof.receive_mono_ns + feed_latency <= fill.at.mono_ns
        (level,) = fill.consumed_levels
        assert str(level.price) == "110.00"
        assert level.native_quantity == level.base_quantity == D("1")
        assert level.notional_quote == fill.notional_quote == D("110.00")
        assert fill.fee_amount == D("1.10") and fill.fees == FEE
        assert fill.fee_asset_id == fill.quote_asset_id == "USD"
        assert balances(engine, at) == {"USD": D("888.90"), "BTC": D("1")}
        assert expected.positions[0].cost_basis_quote == D("111.10")

        if restart == "reset":
            engine.reset()
        else:
            store.close()
            store = PaperStore(tmp_path / "paper.sqlite")
            engine = PaperEngine(streams, store, "synthetic:fixture-v1", run_id=run_id)
        for batch, book in history:
            at = deliver(engine, book, batch)
        assert engine.snapshot(at) == expected

        # Reconstructed spent baseline depth cannot fill again at 240. The
        # genuine D5 book arrives later, so it cannot backfill that arrival.
        retry = engine.submit(request(stream), now=at, delivery_index=4)
        assert retry.status == "pending" and retry.arrival_at.mono_ns == 240
        _, native, fifth = observation(
            stream.instrument,
            mono=300,
            delivery=5,
            asks=(("120.00", "1.00"),),
            bids=(("119.00", "2.00"),),
        )
        history.append((fifth, native))
        at = deliver(engine, native, fifth)
        snapshot = engine.snapshot(at)
        assert snapshot.orders[-1].status == "cancelled"
        assert snapshot.orders[-1].filled_quantity == 0
        assert "no_unreserved_depth" in snapshot.orders[-1].reasons
        assert snapshot.fills == expected.fills
        assert snapshot.balances == expected.balances

        updated = engine.submit(request(stream), now=at, delivery_index=5)
        assert updated.status == "pending"
        sixth = callback(trade, 6, 320, Control("heartbeat"))
        history.append((sixth, native))
        at = deliver(engine, native, sixth)
        complete = engine.snapshot(at)
        original, replacement = complete.fills
        assert original == fill
        assert complete.orders[-1].status == "filled"
        assert replacement.order_id == updated.order_id
        assert replacement.book_asof == native.asof
        assert replacement.book_key == native.key
        assert replacement.book_revision == native.revision
        assert replacement.book_asof.receive_mono_ns + feed_latency <= 320
        assert replacement.at.mono_ns == 320 and replacement.quantity == D("1")
        assert str(replacement.consumed_levels[0].price) == "120.00"
        assert replacement.notional_quote == D("120.00")
        assert replacement.fee_amount == D("1.20") and replacement.fees == FEE
        assert balances(engine, at) == {"USD": D("767.70"), "BTC": D("2")}
        assert complete.positions[0].cost_basis_quote == D("232.30")

        engine.reset()
        for batch, book in history:
            at = deliver(engine, book, batch)
        assert engine.snapshot(at) == complete
    finally:
        store.close()


@pytest.mark.parametrize("creation_delivery", (0, 2))
@pytest.mark.parametrize("baseline_kind", ("implicit", "empty", "explicit"))
def test_creation_book_authority_is_exact_across_reset_and_reopen(
    tmp_path, creation_delivery, baseline_kind
):
    stream, retained, first = observation(asks=(("100", "1"),))
    _, accepted, _ = observation(
        stream.instrument,
        mono=100 if creation_delivery == 0 else 190,
        asks=(("110.00", "1.00"),),
        bids=(("109.00", "2.00"),),
    )
    at = ClockReading(
        first.events[0].clock_id,
        100 if creation_delivery == 0 else 200,
        100 if creation_delivery == 0 else 200,
    )
    gap = replace(
        first.events[0],
        stream_id="trade-stream",
        key=replace(stream.key, channel="trades"),
        ingest_ordinal=2,
        receive_mono_ns=200,
        receive_wall_ns=200,
        payload=Gap("shared_connection_lost", affected_streams=(stream.stream_id,)),
    )
    history = (first, RecordedBatch(2, (gap,)))
    store = PaperStore(tmp_path / "paper.sqlite")
    engine = PaperEngine((stream,), store, "synthetic:fixture-v1")
    expected_book = (
        accepted
        if baseline_kind == "explicit"
        else retained
        if baseline_kind == "implicit" and creation_delivery == 0
        else None
    )

    def replay(target):
        if creation_delivery == 0:
            # D0 commands must already have run, without a callback supplying
            # a new baseline or overwriting the accepted one.
            assert target.snapshot(at) == expected
            with pytest.raises(PaperError, match="baseline_already_initialized"):
                target.initialize_books((retained,), at)
        else:
            deliver(target, retained, first)
            prefix = target.snapshot(None)
            assert not prefix.orders and not prefix.fills and not prefix.balances
            deliver(target, retained, history[1])
        assert target.snapshot(at) == expected
        assert tuple(target._reservations.values()) == reservations

    try:
        if creation_delivery == 0:
            engine.initialize_books((retained,), at)
        else:
            for batch in history:
                deliver(engine, retained, batch)
        kwargs = (
            {}
            if baseline_kind == "implicit"
            else {"books": () if baseline_kind == "empty" else (accepted,)}
        )
        run_id = engine.configure(
            config(stream.instrument, fee=FEE),
            now=at,
            delivery_index=creation_delivery,
            **kwargs,
        )
        order = engine.submit(
            request(stream, ".5"), now=at, delivery_index=creation_delivery
        )
        expected = engine.snapshot(at)
        reservations = tuple(engine._reservations.values())
        _, commands, baseline = store._load(run_id)
        assert len(commands) == 1
        assert baseline == (
            (stream.key,),
            () if expected_book is None else (expected_book,),
        )
        if expected_book is None:
            assert order.status == "cancelled"
            assert order.filled_quantity == 0 and order.remaining_quantity == D(".5")
            assert order.reasons == (
                "instrument_not_observed",
                "ioc_remainder_cancelled",
            )
            assert not expected.fills and not expected.positions and not reservations
            assert balances(engine, at) == {"USD": D("1000"), "BTC": D("0")}
        else:
            explicit = baseline_kind == "explicit"
            price = D("110.00") if explicit else D("100")
            notional = D("55.00") if explicit else D("50")
            fee = D(".55") if explicit else D(".50")
            basis = D("55.55") if explicit else D("50.50")
            assert order.status == "filled" and order.filled_quantity == D(".5")
            assert order.remaining_quantity == 0 and not order.reasons
            (fill,) = expected.fills
            assert fill.order_id == order.order_id
            assert fill.quantity == D(".5")
            assert fill.notional_quote == notional and fill.fee_amount == fee
            assert fill.fee_asset_id == fill.quote_asset_id == "USD"
            assert fill.fees == FEE
            assert fill.at == at and fill.delivery_index == creation_delivery
            assert fill.book_asof == expected_book.asof
            assert fill.book_key == expected_book.key
            assert fill.book_revision == expected_book.revision
            (level,) = fill.consumed_levels
            assert str(level.price) == str(price)
            assert level.native_quantity == level.base_quantity == D(".5")
            assert level.notional_quote == notional
            assert balances(engine, at) == {
                "USD": D("944.45") if explicit else D("949.50"),
                "BTC": D(".5"),
            }
            (position,) = expected.positions
            assert position.quantity == D(".5")
            assert position.cost_basis_quote == basis
            assert position.realized_pnl_quote == 0
            assert position.mark_price == (D("109.00") if explicit else D("99"))
            assert position.unrealized_pnl_quote == (
                D("-1.05") if explicit else D("-1")
            )
            (reservation,) = reservations
            assert reservation.key == expected_book.key and reservation.side == "buy"
            assert str(reservation.price) == str(price)
            assert reservation.displayed == 1 and reservation.consumed == D(".5")
        engine.reset()
        replay(engine)
    finally:
        store.close()

    reopened = PaperStore(tmp_path / "paper.sqlite")
    try:
        resumed = PaperEngine(
            (stream,), reopened, "synthetic:fixture-v1", run_id=run_id
        )
        replay(resumed)
    finally:
        reopened.close()


@pytest.mark.parametrize("scope", ("scoped", "global"))
def test_unconfigured_loss_retires_creation_books_and_fresh_delivery_rearms(
    tmp_path, scope
):
    stream, book, first = observation(asks=(("100", "1"),))
    _, fresh, second = observation(
        stream.instrument, mono=200, delivery=2, asks=(("120.00", "1.00"),)
    )
    store = PaperStore(tmp_path / "paper.sqlite")
    engine = PaperEngine((stream,), store, "synthetic:fixture-v1")
    try:
        at = deliver(engine, book, first)
        before = engine.snapshot(at)
        assert not engine.observation_gap(
            "owner_loss",
            affected_keys=frozenset((stream.key,)) if scope == "scoped" else None,
            at=at,
        )
        assert engine.snapshot(at) == before
        assert not store.list_run_summaries()
        assert not engine._books and not engine._source_books and not engine._delayed
        run_id = engine.configure(
            config(stream.instrument, fee=FEE), now=at, delivery_index=1
        )
        refused = engine.submit(request(stream, ".5"), now=at, delivery_index=1)
        assert refused.status == "cancelled" and refused.filled_quantity == 0
        assert refused.reasons == ("instrument_not_observed", "ioc_remainder_cancelled")
        assert balances(engine, at) == {"USD": D("1000"), "BTC": D("0")}
        assert not engine.snapshot(at).positions and not engine._reservations
        at = deliver(engine, fresh, second)
        filled = engine.submit(request(stream, ".5"), now=at, delivery_index=2)
        complete = engine.snapshot(at)
        assert filled.status == "filled" and filled.filled_quantity == D(".5")
        (fill,) = complete.fills
        assert fill.notional_quote == D("60") and fill.fee_amount == D(".60")
        assert fill.book_asof == fresh.asof and fill.book_key == fresh.key
        assert fill.book_revision == fresh.revision
        assert str(fill.consumed_levels[0].price) == "120.00"
        assert balances(engine, at) == {"USD": D("939.40"), "BTC": D(".5")}
        (position,) = complete.positions
        assert position.quantity == D(".5") and position.cost_basis_quote == D("60.60")
        assert position.realized_pnl_quote == 0
        assert position.mark_price == D("99")
        assert position.unrealized_pnl_quote == D("-11.10")
        reservations = tuple(engine._reservations.values())
        (reservation,) = reservations
        assert reservation.price == D("120") and reservation.displayed == D("1")
        assert reservation.consumed == D(".5")
        engine.reset()
        deliver(engine, book, first)
        deliver(engine, fresh, second)
        assert engine.snapshot(at) == complete
        assert tuple(engine._reservations.values()) == reservations
    finally:
        store.close()

    reopened = PaperStore(tmp_path / "paper.sqlite")
    try:
        resumed = PaperEngine(
            (stream,), reopened, "synthetic:fixture-v1", run_id=run_id
        )
        deliver(resumed, book, first)
        deliver(resumed, fresh, second)
        assert resumed.snapshot(at) == complete
        assert tuple(resumed._reservations.values()) == reservations
    finally:
        reopened.close()


def test_global_gap_is_durable_at_unchanged_prefix_and_new_run_is_separate(tmp_path):
    i = synthetic_instrument()
    store, engine, stream, book, at = setup(
        tmp_path, cfg=config(i, order_latency_ns=20)
    )
    pending = engine.submit(request(stream), now=at, delivery_index=1)
    before = engine.snapshot(at)
    loss_at = replace(at, mono_ns=200, wall_ns=at.wall_ns + 100)
    assert engine.observation_gap("analytical_queue_overflow", at=loss_at)
    frozen = engine.snapshot(loss_at)
    state = engine.checkpoint()
    reason = engine.frozen_reason
    assert frozen.at == at and frozen.orders == (pending,)
    assert frozen.balances == before.balances and not frozen.fills
    assert engine.observation_gap("later_loss", at=loss_at)
    assert engine.checkpoint() == state
    archived = store.archived_snapshot(pending.run_id)
    assert reason in archived.reasons and archived.at == at
    assert archived.orders == frozen.orders and archived.balances == frozen.balances
    store.close()
    reopened = PaperStore(tmp_path / "paper.sqlite")
    assert reopened.archived_snapshot(pending.run_id) == archived
    resumed = PaperEngine((stream,), reopened, engine.source_id, run_id=pending.run_id)
    resumed.restore(state)
    assert resumed.snapshot(loss_at) == frozen
    _, recovered, batch = observation(i, mono=200, delivery=2)
    deliver(resumed, recovered, batch)
    assert resumed.snapshot(loss_at) == frozen
    with pytest.raises(PaperError, match="frozen_run_requires_current_books"):
        resumed.configure(config(i), now=loss_at, delivery_index=2)
    new_id = resumed.configure(
        config(i, cash="500"),
        now=loss_at,
        delivery_index=2,
        books=(recovered,),
        streams=(stream,),
    )
    fresh = resumed.snapshot(loss_at)
    assert new_id != pending.run_id and fresh.run.parent_run_id == pending.run_id
    assert not fresh.orders and not fresh.fills and not fresh.reasons
    assert balances(resumed, loss_at)["USD"] == 500
    assert reopened.archived_snapshot(pending.run_id) == archived
    reopened.close()


def test_observation_gap_without_run_never_creates_financial_state(tmp_path):
    stream, book, batch = observation()
    store = PaperStore(tmp_path / "paper.sqlite")
    engine = PaperEngine((stream,), store, "synthetic:fixture-v1")
    at = deliver(engine, book, batch)
    before = engine.snapshot(at)
    assert not engine.observation_gap("analytical_queue_overflow", at=at)
    assert not engine._books and not engine._source_books and not engine._delayed
    assert not engine._reservations
    assert engine.snapshot(at) == before
    assert not store.list_run_summaries()
    assert not engine.snapshot(at).balances and not engine.snapshot(at).orders
    # A configured but idle run has a declared starting ledger, not exposure.
    engine.configure(config(stream.instrument), now=at, delivery_index=1)
    assert not engine.observation_gap(
        "idle_book_gap", affected_keys=frozenset((stream.key,)), at=at
    )
    balances_before = engine.snapshot(at).balances
    assert engine.observation_gap("analytical_queue_overflow", at=at)
    assert engine.snapshot(at).balances == balances_before
    assert not engine.snapshot(at).orders and not engine.snapshot(at).fills
    store.close()


def test_recorded_gap_rebuilds_on_replay_without_erasing_frozen_archive(tmp_path):
    i = synthetic_instrument()
    store, engine, stream, book, at = setup(
        tmp_path, cfg=config(i, order_latency_ns=20)
    )
    engine.submit(request(stream), now=at, delivery_index=1)
    _, current, batch = observation(i, mono=200, delivery=2)
    gap = RecordedBatch(2, (replace(batch.events[0], payload=Gap("recorded_loss")),))
    later = deliver(engine, current, gap)
    frozen = engine.snapshot(later)
    archived = store.archived_snapshot(frozen.run.run_id)
    engine.reset()
    _, _, initial = observation(i)
    deliver(engine, book, initial)
    earlier = engine.snapshot(at)
    assert engine.frozen_reason is None
    assert earlier.orders[0].status == "pending" and not earlier.fills
    assert earlier.at == at and earlier.delivery_index == 1
    engine.publish_archive()
    assert store.archived_snapshot(frozen.run.run_id) == archived
    deliver(engine, current, gap)
    assert engine.snapshot(later) == frozen
    assert store.archived_snapshot(frozen.run.run_id) == archived
    store.close()


def test_quiet_retained_selection_has_complete_prefix_and_settles_pending_order(
    tmp_path,
):
    i = synthetic_instrument()
    store, engine, stream, book, at = setup(
        tmp_path, cfg=config(i, order_latency_ns=20)
    )
    engine.submit(request(stream), now=at, delivery_index=1)
    arrival = replace(at, mono_ns=120, wall_ns=at.wall_ns + 20)
    engine.replace_streams((stream,), books=(book,), now=arrival)
    snapshot = engine.snapshot(arrival)
    assert engine.frozen_reason is None and snapshot.delivery_index == 1
    assert snapshot.orders[0].status == "filled"
    assert snapshot.fills[0].at == arrival
    assert snapshot.fills[0].book_asof == book.asof
    store.close()


@pytest.mark.parametrize("reason", ("analytical_peer_loss", "observation_departure"))
@pytest.mark.parametrize("latency", (0, 20))
def test_retired_idle_book_cannot_execute_or_reactivate_from_delayed_input(
    tmp_path, reason, latency
):
    instrument = synthetic_instrument()
    store, engine, stream, book, now = setup(
        tmp_path, cfg=config(instrument, feed_latency_ns=latency)
    )
    try:
        _, next_book, batch = observation(instrument, mono=101, delivery=2)
        now = deliver(engine, next_book, batch)
        before = engine.snapshot(now)
        engine.retire_observations(frozenset((stream.key,)), reason=reason, at=now)
        assert engine.frozen_reason is None
        retired = engine.snapshot(now)
        assert retired.balances == before.balances and not retired.fills
        later = replace(now, mono_ns=200, wall_ns=now.wall_ns + 99)
        engine.advance_time(later)
        refused = engine.submit(request(stream), now=later, delivery_index=2)
        assert not refused.filled_quantity
        # Re-adding scope alone cannot resurrect cached/deferred pre-loss depth.
        engine.replace_streams((stream,), books=(), now=later)
        refused = engine.submit(request(stream), now=later, delivery_index=2)
        assert not refused.filled_quantity
        assert not engine.snapshot(later).fills
    finally:
        store.close()


@pytest.mark.parametrize("latency", (0, 20))
def test_source_change_retires_idle_depth_until_new_observation(tmp_path, latency):
    i = synthetic_instrument()
    store, engine, stream, book, at = setup(
        tmp_path, cfg=config(i, feed_latency_ns=latency)
    )
    try:
        _, _, initial = observation(i)
        clock = ReplayClock()
        clock.advance(initial.events[0])
        history = [(initial, book)]

        def feed(batch, retained):
            clock.advance(batch.events[0])
            engine.on_batch(batch, (retained,), clock)
            history.append((batch, retained))
            assert clock.reading is not None
            return clock.reading

        # Deliver a real control at the initial observation's delayed maturity;
        # changing only the submission timestamp would not advance replay.
        initial_tick = synthetic_envelope(
            i, Control("heartbeat"), key=stream.key, ordinal=2, mono_ns=120
        )
        at = feed(RecordedBatch(2, (initial_tick,)), book)
        first = engine.submit(request(stream, ".5"), now=at, delivery_index=2)
        assert first.filled_quantity == D(".5")
        before = engine.snapshot(at)
        assert before.positions[0].mark_price is not None
        assert balances(engine, at) == {"USD": D("950"), "BTC": D(".5")}
        _, queued, second = observation(i, mono=121, delivery=3)
        feed(second, queued)
        changed = synthetic_envelope(
            i,
            Control("source_change", "replacement_source"),
            key=stream.key,
            ordinal=4,
            epoch=1,
            mono_ns=130,
        )
        now = feed(RecordedBatch(4, (changed,)), queued)
        assert engine.frozen_reason is None
        refused = engine.submit(request(stream), now=now, delivery_index=4)
        assert refused.filled_quantity == 0
        assert engine.snapshot(now).fills == before.fills
        assert engine.snapshot(now).balances == before.balances
        assert engine.snapshot(now).positions[0].mark_price is None

        # Passing the retained book again after its old latency expires must not
        # turn a pre-boundary observation into new executable depth.
        tick = synthetic_envelope(
            i, Control("heartbeat"), key=stream.key, ordinal=5, epoch=1, mono_ns=150
        )
        now = feed(RecordedBatch(5, (tick,)), queued)
        refused = engine.submit(request(stream), now=now, delivery_index=5)
        assert refused.filled_quantity == 0
        assert engine.snapshot(now).fills == before.fills
        assert engine.snapshot(now).balances == before.balances
        assert engine.snapshot(now).positions[0].mark_price is None

        _, _, fresh = observation(i, mono=160, delivery=6)
        event = replace(fresh.events[0], connection_epoch=1)
        reducer = BookReducer(
            i,
            stream.key,
            segment_id=event.segment_id,
            epoch=1,
            price_validator=_validate_price,
        )
        new_book = reducer.apply((event,)).book
        assert new_book is not None
        feed(RecordedBatch(6, (event,)), new_book)
        # The book was captured at 160; this delivered control advances replay
        # to 180 without pretending that the book itself was updated again.
        tick = synthetic_envelope(
            i, Control("heartbeat"), key=stream.key, ordinal=7, epoch=1, mono_ns=180
        )
        now = feed(RecordedBatch(7, (tick,)), new_book)
        assert now.wall_ns is None
        admitted = engine.submit(
            request(stream, order_type="limit", limit_price=D("100")),
            now=now,
            delivery_index=7,
        )
        # A real replacement observation restores eligibility, not consumed size.
        assert admitted.filled_quantity == D(".5")
        complete = engine.snapshot(now)
        assert len(complete.fills) == 2
        assert complete.fills[-1].book_asof == new_book.asof
        assert complete.fills[-1].at == ClockReading(now.clock_id, 180, 180)
        assert complete.positions[0].mark_price is not None
        assert balances(engine, now) == {"USD": D("900"), "BTC": D("1")}
        archived = store.archived_snapshot(first.run_id)
        engine.reset()
        clock.reset()
        for batch, retained in history:
            clock.advance(batch.events[0])
            engine.on_batch(batch, (retained,), clock)
        assert engine.snapshot(now) == complete
        assert store.archived_snapshot(first.run_id) == archived
    finally:
        store.close()


def test_retired_book_rearms_from_whole_callback_with_trailing_control(tmp_path):
    store, engine, stream, _, at = setup(tmp_path)
    try:
        engine.retire_observations(
            frozenset((stream.key,)), reason="analytical_peer_loss", at=at
        )
        engine.replace_streams((stream,), books=(), now=at)
        refused = engine.submit(request(stream), now=at, delivery_index=1)
        assert refused.filled_quantity == 0
        assert not engine.snapshot(at).fills
        _, _, fresh = observation(stream.instrument, mono=200, delivery=2)
        update = fresh.events[0]
        heartbeat = replace(
            update, event_index=update.event_index + 1, payload=Control("heartbeat")
        )
        events = (update, heartbeat)
        reducer = BookReducer(
            stream.instrument,
            stream.key,
            segment_id=update.segment_id,
            epoch=update.connection_epoch,
            price_validator=_validate_price,
        )
        book = reducer.apply(events).book
        assert book is not None
        assert book.asof.ingest_ordinal == heartbeat.ingest_ordinal
        assert book.asof.event_index == heartbeat.event_index
        now = deliver(engine, book, RecordedBatch(2, events))
        admitted = engine.submit(request(stream), now=now, delivery_index=2)
        assert engine.frozen_reason is None
        assert admitted.status == "filled" and admitted.filled_quantity == D("1")
        complete = engine.snapshot(now)
        assert complete.fills[0].book_asof == book.asof
        assert balances(engine, now) == {"USD": D("900"), "BTC": D("1")}
    finally:
        store.close()


def test_source_change_without_new_book_freezes_pending_order(tmp_path):
    i = synthetic_instrument()
    store, engine, stream, book, at = setup(
        tmp_path, cfg=config(i, order_latency_ns=20)
    )
    try:
        pending = engine.submit(request(stream), now=at, delivery_index=1)
        before = engine.snapshot(at)
        event = synthetic_envelope(
            i,
            Control("source_change", "replacement_source"),
            key=stream.key,
            ordinal=2,
            epoch=1,
            mono_ns=110,
        )
        clock = ReplayClock()
        clock.observe_frontier(at)
        clock.advance(event)
        engine.on_batch(RecordedBatch(2, (event,)), (book,), clock)
        frozen = engine.snapshot(clock.reading)
        assert frozen.at == before.at and frozen.delivery_index == 1
        assert frozen.orders == (pending,) and not frozen.fills
        assert frozen.balances == before.balances
        assert "observation_gap" in frozen.reasons
        with pytest.raises(PaperError, match="observation_gap"):
            engine.advance_time(ClockReading(at.clock_id, 130, 130))
    finally:
        store.close()


def test_retiring_pending_book_preserves_frozen_historical_prefix(tmp_path):
    instrument = synthetic_instrument()
    store, engine, stream, book, now = setup(
        tmp_path, cfg=config(instrument, order_latency_ns=20)
    )
    try:
        engine.submit(request(stream), now=now, delivery_index=1)
        before = engine.snapshot(now)
        boundary = replace(now, mono_ns=110, wall_ns=now.wall_ns + 10)
        engine.retire_observations(
            frozenset((stream.key,)), reason="analytical_peer_loss", at=boundary
        )
        frozen = engine.snapshot(boundary)
        assert frozen.at == before.at and frozen.orders == before.orders
        assert frozen.balances == before.balances and frozen.fills == before.fills
        checkpoint = engine.checkpoint()
        engine.retire_observations(
            frozenset((stream.key,)), reason="observation_departure", at=boundary
        )
        assert engine.snapshot(boundary) == frozen
        assert engine.checkpoint() == checkpoint
        with pytest.raises(PaperError, match="observation_gap"):
            engine.submit(request(stream), now=boundary, delivery_index=1)
    finally:
        store.close()
