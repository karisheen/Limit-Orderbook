"""Synthetic disk replay + same-store Paper commands; independent integer/lexical cuts.

One spot book, free quote fees, zero feed delay, 10ns order delay, monotone
prices and receive times. No acceleration, crash durability or venue-fill claim.
"""

from contextlib import contextmanager
from dataclasses import replace
import os
import random

import pytest

from src.workstation.paper import PaperCheckpoint, PaperEngine, PaperError, PaperStore
from src.workstation.quality import ClockReading
from src.workstation.replay import DeliveryDigestObserver
from src.workstation.wire import dumps, loads
from tests.test_recording import fixture_stream
from tests.test_replay import CLOCK, raw, record, replay
from tests.test_workstation_paper import config, request


# Equal numeric snapshots deliberately have distinct lexical evidence.
BOOKS = (
    ("100.0", "3.000"),
    ("100.00", "3.0000"),
    ("101.0", "2.000"),
    ("101.00", "2.0000"),
    ("102.0", "4.000"),
    ("102.00", "4.0000"),
)
# Authored order, not a trace learned from Paper. Cancel and replacement share D2.
COMMANDS = (
    (0, "submit", "a", 1),
    (1, "submit", "b", 2),
    (1, "submit", "c", 1),
    (2, "submit", "d", 2),
    (2, "cancel", "d", 0),
    (2, "submit", "e", 1),
    (4, "submit", "f", 3),
    (5, "submit", "g", 2),
)
SOURCE = "synthetic:observer-command-ledger"


def lexical(books):
    return tuple(
        (
            book.asof.ingest_ordinal,
            str(book.bids[0].price),
            str(book.bids[0].quantity),
            str(book.asks[0].price),
            str(book.asks[0].quantity),
        )
        for book in books
    )


def expected_book(cut):
    return ((cut, "99.00", "4.000", *BOOKS[cut - 1]),) if cut else ()


class PrefixCallbacks(DeliveryDigestObserver):
    def reset(self):
        super().reset()
        self.rows = []

    def on_batch(self, batch, books, clock):
        self.rows.append(
            (
                batch.delivery_index,
                tuple(
                    (e.ingest_ordinal, e.event_index, type(e.payload).__name__)
                    for e in batch.events
                ),
                lexical(books),
            )
        )
        super().on_batch(batch, books, clock)


class TracedPaper(PaperEngine):
    def reset(self):
        self.command_trace = []
        super().reset()

    def _apply_command(self, command):
        self.command_trace.append((command.sequence, command.kind, command.order_id))
        super()._apply_command(command)


def ledger(cut):
    """Integer IOC ledger: publish boundary depth, settle FIFO arrivals, then commands."""
    orders: dict[str, tuple[int, int, str, int]] = {}
    fills = []
    cash, units, consumed, previous_price = 10_000, 0, 0, None
    for delivery in range(cut + 1):
        if delivery:
            price, quantity = (int(text.split(".")[0]) for text in BOOKS[delivery - 1])
            # Prices only rise here; no hidden/reappearing-price assumption is needed.
            if price != previous_price:
                consumed = 0
            previous_price = price
            for label, order in orders.items():
                requested, submitted, status, filled = order
                if status != "pending" or submitted + 1 != delivery:
                    continue
                take = min(requested, quantity - consumed, cash // price)
                consumed += take
                cash -= take * price
                units += take
                status = (
                    "filled"
                    if take == requested
                    else "partial"
                    if take
                    else "cancelled"
                )
                orders[label] = (requested, submitted, status, take)
                if take:
                    fills.append((label, take, price * take, delivery))
        for at, kind, label, quantity in COMMANDS:
            if at != delivery:
                continue
            if kind == "submit":
                orders[label] = (quantity, delivery, "pending", 0)
            else:
                quantity, submitted, _, _ = orders[label]
                orders[label] = (quantity, submitted, "cancelled", 0)
    return orders, fills, cash, units


def check_accounting(paper, ids, cut):
    orders, fills, cash, units = ledger(cut)
    snapshot = paper.snapshot(paper._at)
    context = f"D{cut} commands={tuple(c for c in COMMANDS if c[0] <= cut)}"
    actual_orders = tuple(
        (
            o.order_id,
            o.request.quantity,
            o.delivery_index,
            o.status,
            o.filled_quantity,
            o.remaining_quantity,
            o.arrival_at.mono_ns,
        )
        for o in snapshot.orders
    )
    expected_orders = tuple(
        (
            ids[label],
            quantity,
            submitted,
            status,
            filled,
            quantity - filled,
            (submitted + 1) * 10,
        )
        for label, (quantity, submitted, status, filled) in orders.items()
    )
    assert actual_orders == expected_orders, f"{context}/orders"
    assert tuple(
        (
            f.order_id,
            f.quantity,
            f.notional_quote,
            f.delivery_index,
            f.book_asof.ingest_ordinal,
            f.at.mono_ns,
            f.fee_amount,
        )
        for f in snapshot.fills
    ) == tuple(
        (ids[label], quantity, notional, at, at, at * 10, 0)
        for label, quantity, notional, at in fills
    ), f"{context}/fills"
    assert {b.asset_id: b.available for b in snapshot.balances} == {
        "USD": cash,
        "BTC": units,
    }, f"{context}/balances"
    assert snapshot.delivery_index == cut, f"{context}/delivery"


def check_cut(session, paper, callbacks, ids, cut):
    check_accounting(paper, ids, cut)
    assert session.cursor.delivery_index == cut, f"D{cut}/cursor"
    assert lexical(session.books()) == expected_book(cut), f"D{cut}/lexical"
    assert lexical(tuple(paper._source_books.values())) == expected_book(cut), (
        f"D{cut}/paper-books"
    )
    assert callbacks.rows == [
        (at, ((at, 0, "BookUpdate"),), expected_book(at)) for at in range(1, cut + 1)
    ], f"D{cut}/callbacks"
    assert paper.command_trace == [
        (sequence, kind, ids[label])
        for sequence, (at, kind, label, _) in enumerate(COMMANDS, 1)
        if at <= cut
    ], f"D{cut}/command-order"


@pytest.fixture(scope="module")
def authored(tmp_path_factory):
    root = tmp_path_factory.mktemp("observer-commands")
    spec = fixture_stream("command-book")
    frames = tuple(
        raw(
            spec,
            at,
            {
                "channel": "l2Book",
                "data": {
                    "coin": spec.instrument.native_symbol,
                    "time": 1700000000000 + at,
                    "levels": [
                        [{"px": "99.00", "sz": "4.000", "n": 1}],
                        [{"px": price, "sz": quantity, "n": 1}],
                    ],
                },
            },
        )
        for at, (price, quantity) in enumerate(BOOKS, 1)
    )
    capture = record(root / "capture", (spec,), frames, checkpoint_interval=2)
    path, ids = root / "paper.sqlite", {}
    store = PaperStore(path)
    try:
        paper = TracedPaper((spec,), store, SOURCE, archive_enabled=False)
        callbacks = PrefixCallbacks()
        with replay(capture, observers=(paper, callbacks)) as session:
            run = paper.configure(
                config(spec.instrument, cash="10000", order_latency_ns=10),
                now=ClockReading(CLOCK, 0, 1700000000000000000),
                delivery_index=0,
                books=(),
            )
            for cut in range(7):
                if cut:
                    session.step()
                now = ClockReading(CLOCK, cut * 10, 1700000000000000000 + cut)
                for at, kind, label, quantity in COMMANDS:
                    if at != cut:
                        continue
                    if kind == "submit":
                        ids[label] = paper.submit(
                            request(spec, str(quantity)),
                            now=now,
                            delivery_index=cut,
                        ).order_id
                    else:
                        paper.cancel(ids[label], now=now, delivery_index=cut)
                check_cut(session, paper, callbacks, ids, cut)
    finally:
        store.close()
    return capture, spec, path, run, ids


@contextmanager
def owner(authored, mode):
    capture, spec, path, run, ids = authored
    store = PaperStore(path)
    try:
        paper = TracedPaper((spec,), store, SOURCE, run_id=run, archive_enabled=False)
        callbacks = PrefixCallbacks()
        with replay(capture, mode=mode, observers=(paper, callbacks)) as session:
            yield session, paper, callbacks, ids
    finally:
        store.close()


@pytest.mark.parametrize("mode", ["raw", "normalized"])
def test_persisted_commands_nonmonotone_cuts_and_suffixes(authored, mode):
    rng = random.Random(42)
    cuts = [0, 1, 3, 6, 2, 5, 0, 4]
    cuts += [
        rng.randrange(7) for _ in range(64 if os.getenv("PHASE3_DEEP") == "1" else 8)
    ]
    with owner(authored, mode) as (session, paper, callbacks, ids):
        for cut in cuts:
            session.seek_delivery(cut)
            check_cut(session, paper, callbacks, ids, cut)
            for suffix in range(cut + 1, 7):
                session.step()
                check_cut(session, paper, callbacks, ids, suffix)


@pytest.mark.parametrize("mode", ["raw", "normalized"])
def test_rewind_command_fence_and_failed_paper_restore_are_atomic(authored, mode):
    with owner(authored, mode) as (session, paper, callbacks, ids):
        session.seek_delivery(6)
        future = loads(paper.checkpoint(), PaperCheckpoint)
        session.seek_delivery(2)
        before = paper.checkpoint()
        revision = paper._run.revision
        with pytest.raises(PaperError, match="^future_commands_fork_required$"):
            paper.submit(
                request(authored[1]), now=session.clock.source_reading, delivery_index=2
            )
        assert paper.checkpoint() == before
        assert paper.store._revision(paper._run.run_id) == revision
        # A valid revision cannot make future command applications an earlier cut.
        invalid = replace(future, delivery_index=2)
        with pytest.raises(PaperError, match="^checkpoint_command_cut_mismatch$"):
            paper.restore(dumps(invalid, canonical=False))
        assert paper.checkpoint() == before
        # This is failed Paper.restore, NOT failed ReplaySession.seek: no session fence.
        session.require_healthy()
        check_cut(session, paper, callbacks, ids, 2)
        for cut in range(3, 7):
            session.step()
            check_cut(session, paper, callbacks, ids, cut)


@pytest.mark.parametrize("mode", ["raw", "normalized"])
@pytest.mark.parametrize(
    "fault,cut", [("swap_competing_commands", 2), ("arrival_before_book", 3)]
)
def test_command_oracle_rejects_precise_order_mutants(
    authored, mode, fault, cut, monkeypatch
):
    with owner(authored, mode) as (session, paper, callbacks, ids):
        session.seek_delivery(cut)
        check_cut(session, paper, callbacks, ids, cut)  # Real passing control first.
        if fault == "swap_competing_commands":
            commands = paper._commands
            monkeypatch.setattr(
                paper,
                "_commands",
                (
                    commands[0],
                    commands[2],
                    commands[1],
                    *commands[3:],
                ),
            )
        else:
            on_batch = paper.on_batch

            def arrive_first(batch, books, clock, **kwargs):
                if batch.delivery_index == 3:
                    paper._advance(clock.reading)
                on_batch(batch, books, clock, **kwargs)

            monkeypatch.setattr(paper, "on_batch", arrive_first)
        # The swapped commands first diverge at D1; the early arrival at D3.
        prefix = 0 if fault == "swap_competing_commands" else 2
        session.seek_delivery(prefix)
        check_cut(session, paper, callbacks, ids, prefix)
        session.seek_delivery(cut)
        snapshot = paper.snapshot(paper._at)
        orders, _, _, _ = ledger(cut)
        expected_states = {
            ids[label]: (status, filled, quantity - filled)
            for label, (quantity, _, status, filled) in orders.items()
        }
        if fault == "swap_competing_commands":
            # C takes one of the two remaining units before B can consume both.
            expected_states[ids["b"]] = ("partial", 1, 1)
            expected_states[ids["c"]] = ("filled", 1, 0)
            expected_fills = {
                ids["a"]: (1, 100, 1),
                ids["b"]: (1, 100, 2),
                ids["c"]: (1, 100, 2),
            }
        else:
            # E sees exhausted D2 depth instead of the fresh D3 ask.
            expected_states[ids["e"]] = ("cancelled", 0, 1)
            expected_fills = {
                ids["a"]: (1, 100, 1),
                ids["b"]: (2, 200, 2),
            }
        assert {
            order.order_id: (
                order.status,
                order.filled_quantity,
                order.remaining_quantity,
            )
            for order in snapshot.orders
        } == expected_states
        assert {
            fill.order_id: (fill.quantity, fill.notional_quote, fill.delivery_index)
            for fill in snapshot.fills
        } == expected_fills
        # Retain the oracle rejection, independently of tuple iteration order.
        with pytest.raises(AssertionError, match=rf"D{cut} .*\/orders"):
            check_accounting(paper, ids, cut)
        monkeypatch.undo()
        session.seek_delivery(cut)
        check_cut(session, paper, callbacks, ids, cut)
        for suffix in range(cut + 1, 7):
            session.step()
            check_cut(session, paper, callbacks, ids, suffix)
