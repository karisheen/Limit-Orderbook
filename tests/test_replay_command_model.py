"""Synthetic disk replay + same-store Paper commands; independent integer/lexical cuts.

One spot book, free quote fees, zero feed delay, 10ns order delay, monotone
prices and receive times. No crash durability or venue-fill claim.
"""

import asyncio
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
import os
import random
from types import SimpleNamespace

import pytest

from src.workstation.alerts import AlertRule
from src.workstation.paper import PaperCheckpoint, PaperEngine, PaperError, PaperStore
from src.workstation.quality import ClockReading
from src.workstation.replay import DeliveryDigestObserver
from src.workstation.runtime import TerminalRuntime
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
    check_snapshot(paper.snapshot(paper._at), ids, cut)


def check_snapshot(snapshot, ids, cut):
    orders, fills, cash, units = ledger(cut)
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


@asynccontextmanager
async def runtime_owner(authored, tmp_path):
    capture = authored[0]
    runtime = TerminalRuntime(state_dir=tmp_path / "state")
    try:
        descriptor = await runtime._catalog_work(
            runtime._capture_descriptor, capture.path
        )
        manifest = descriptor[0]
        source_id = manifest.session_id
        runtime.capture_map[source_id] = capture.path
        runtime.capture_descriptors[source_id] = descriptor
        runtime.sources[source_id] = {
            "id": source_id,
            "mode": "replay",
            "status": "ready",
            "label": "synthetic command ledger",
            "recording": True,
            "synthetic": True,
            "streams": len(manifest.streams),
            "duration_ns": None,
            "reasons": [],
        }
        session = await runtime.create("replay", source_id)
        await session.control(str(session.generation), "reset")
        yield runtime, session
    finally:
        await runtime.close()


async def runtime_seek(session, cut, *, restored=False):
    await session.control(str(session.generation), "seek", delivery_index=str(cut))

    def check():
        assert session.replay.cursor.delivery_index == cut
        assert lexical(session.replay.books()) == expected_book(cut)
        assert lexical(tuple(session.paper._source_books.values())) == (
            expected_book(cut)
        )
        assert (session.replay.checkpoint_status == "observer_cut_restored") is restored

    async with session.lock:
        await session.work(check)


def test_runtime_paper_creation_and_resumed_commands_bypass_cached_cuts(
    authored, tmp_path
):
    async def scenario():
        async with runtime_owner(authored, tmp_path) as (runtime, session):
            spec, ids = authored[1], {}
            await runtime_seek(session, 2)
            await runtime_seek(session, 3, restored=True)
            await runtime_seek(session, 0)

            def configure_run():
                return session.paper.configure(
                    config(spec.instrument, cash="10000", order_latency_ns=10),
                    now=ClockReading(CLOCK, 0, 1700000000000000000),
                    delivery_index=0,
                    books=(),
                )

            async with session.lock:
                run = await session.work(configure_run)
            # A run with revision zero is already incompatible with command-free cuts.
            await runtime_seek(session, 2)
            await runtime_seek(session, 0)

            def author(cut):
                now = ClockReading(CLOCK, cut * 10, 1700000000000000000 + cut)
                for at, kind, label, quantity in COMMANDS:
                    if at != cut:
                        continue
                    if kind == "submit":
                        ids[label] = session.paper.submit(
                            request(spec, str(quantity)), now=now, delivery_index=cut
                        ).order_id
                    else:
                        session.paper.cancel(ids[label], now=now, delivery_index=cut)
                snapshot = session.paper.snapshot(session.paper._at)
                assert snapshot.run.source_id == session.source_identity
                assert snapshot.run.revision == sum(c[0] <= cut for c in COMMANDS)
                check_snapshot(snapshot, ids, cut)
                archive = session.paper_store.archived_snapshot(run)
                assert archive.run.revision == snapshot.run.revision
                assert "archived_not_live_projection" in archive.reasons
                check_snapshot(archive, ids, cut)

            for cut in range(7):
                if cut:
                    await session.control(str(session.generation), "step")
                async with session.lock:
                    await session.work(author, cut)

            # A second owner caches command-free prefixes before resuming the exact
            # same source's durable commands, never the fixture's unrelated SOURCE.
            resumed = await runtime.create("replay", session.source_id)
            await runtime_seek(resumed, 2)
            await runtime_seek(resumed, 3, restored=True)

            def resume_run():
                candidate = resumed._paper_candidate(SimpleNamespace(run_id=run))
                resumed._resume_paper(candidate)

            async with resumed.lock:
                await resumed.work(resume_run)

            def check_commands(owner, cut):
                check_accounting(owner.paper, ids, cut)
                assert owner.paper.snapshot(owner.paper._at).run.revision == len(
                    COMMANDS
                )
                assert lexical(owner.replay.books()) == expected_book(cut)
                assert lexical(tuple(owner.paper._source_books.values())) == (
                    expected_book(cut)
                )
                depth = (
                    (100, 3, 1),
                    (100, 3, 3),
                    (101, 2, 1),
                    (101, 2, 1),
                    (102, 4, 3),
                    (102, 4, 4),
                )
                assert tuple(
                    (r.price, r.displayed, r.consumed)
                    for r in owner.paper._reservations.values()
                ) == ((depth[cut - 1],) if cut else ())
                archive = owner.paper_store.archived_snapshot(run)
                check_snapshot(archive, ids, 6)
                assert archive.run.revision == len(COMMANDS)
                assert "archive_command_revision_superseded" not in archive.reasons

            for owner in (session, resumed):
                for cut in (2, 0, 4, 1):
                    await runtime_seek(owner, cut)
                    async with owner.lock:
                        await owner.work(check_commands, owner, cut)
                    for suffix in range(cut + 1, 7):
                        await owner.control(str(owner.generation), "step")
                        async with owner.lock:
                            await owner.work(check_commands, owner, suffix)

    asyncio.run(scenario())


def test_runtime_run_creation_and_first_command_remain_future_at_earlier_cuts(
    authored, tmp_path
):
    async def scenario():
        async with runtime_owner(authored, tmp_path) as (_, session):
            spec = authored[1]
            await runtime_seek(session, 1)
            await runtime_seek(session, 2, restored=True)

            def configure_run():
                return session.paper.configure(
                    config(spec.instrument, cash="10000", order_latency_ns=10),
                    now=session.replay.clock.source_reading,
                    delivery_index=2,
                    books=session.replay.books(),
                )

            async with session.lock:
                run = await session.work(configure_run)
            await runtime_seek(session, 1)
            await runtime_seek(session, 4)

            def submit():
                return session.paper.submit(
                    request(spec, "3"),
                    now=session.replay.clock.source_reading,
                    delivery_index=4,
                ).order_id

            async with session.lock:
                order_id = await session.work(submit)

            def check_snapshot_at(snapshot, cut):
                assert snapshot.run.run_id == run
                assert snapshot.run.revision == 1
                assert snapshot.delivery_index == cut
                assert ("run_not_active_at_cursor" in snapshot.reasons) is (cut < 2)
                assert ("future_commands_fork_required" in snapshot.reasons) is (
                    cut < 4
                )
                assert tuple(
                    (
                        o.order_id,
                        o.delivery_index,
                        o.arrival_at.mono_ns,
                        o.status,
                        o.filled_quantity,
                        o.remaining_quantity,
                    )
                    for o in snapshot.orders
                ) == (
                    ()
                    if cut < 4
                    else ((order_id, 4, 50, "pending", 0, 3),)
                    if cut == 4
                    else ((order_id, 4, 50, "filled", 3, 0),)
                )
                assert tuple(
                    (f.order_id, f.quantity, f.notional_quote, f.delivery_index)
                    for f in snapshot.fills
                ) == (() if cut < 5 else ((order_id, 3, 306, 5),))
                assert {b.asset_id: b.available for b in snapshot.balances} == (
                    {}
                    if cut < 2
                    else {"USD": 10000, "BTC": 0}
                    if cut < 5
                    else {"USD": 9694, "BTC": 3}
                )

            def check(cut):
                check_snapshot_at(session.paper.snapshot(session.paper._at), cut)
                assert lexical(session.replay.books()) == expected_book(cut)
                assert lexical(tuple(session.paper._source_books.values())) == (
                    expected_book(cut)
                )
                assert tuple(
                    (r.price, r.displayed, r.consumed)
                    for r in session.paper._reservations.values()
                ) == (() if cut < 5 else ((102, 4, 3),))
                archive = session.paper_store.archived_snapshot(run)
                check_snapshot_at(archive, 5)
                assert "archived_not_live_projection" in archive.reasons

            await session.control(str(session.generation), "step")
            async with session.lock:
                await session.work(check, 5)
            for cut in (1, 0, 3, 4):
                await runtime_seek(session, cut)
                async with session.lock:
                    await session.work(check, cut)
                for suffix in range(cut + 1, 7):
                    await session.control(str(session.generation), "step")
                    async with session.lock:
                        await session.work(check, suffix)

    asyncio.run(scenario())


def test_runtime_removed_alert_command_history_still_disables_cached_cuts(
    authored, tmp_path
):
    async def scenario():
        async with runtime_owner(authored, tmp_path) as (_, session):
            await runtime_seek(session, 1)
            await runtime_seek(session, 2, restored=True)
            rule = AlertRule(
                "never-fires",
                authored[1].key,
                "spread_shock",
                "above",
                10000,
                9000,
                "bps",
            )

            async with session.lock:
                await session.work(session.alerts.put_rule, rule, delivery_index=2)
            await runtime_seek(session, 1)

            def check_rules(cut, present):
                snapshot = session.alerts.snapshot()
                assert snapshot.delivery_index == cut
                assert tuple(r.rule_id for r in snapshot.rules) == (
                    ("never-fires",) if present else ()
                )
                assert snapshot.events == ()
                assert lexical(session.replay.books()) == expected_book(cut)

            async with session.lock:
                await session.work(check_rules, 1, False)
            await runtime_seek(session, 3)
            async with session.lock:
                await session.work(check_rules, 3, True)
                await session.work(
                    session.alerts.remove_rule, rule.rule_id, delivery_index=3
                )
            for cut in (0, 1, 2, 3):
                await runtime_seek(session, cut)
                async with session.lock:
                    await session.work(check_rules, cut, cut == 2)
                for suffix in range(cut + 1, 7):
                    await session.control(str(session.generation), "step")
                    async with session.lock:
                        await session.work(check_rules, suffix, suffix == 2)

    asyncio.run(scenario())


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
