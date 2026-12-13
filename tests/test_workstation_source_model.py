"""Synthetic source authority; integer/lexical expectations, not replay parity."""

from dataclasses import dataclass, field, replace
from itertools import product
import json
import os

import pytest

from src.workstation import paper
from src.workstation.book import BookReducer
from src.workstation.events import Control, Gap, SubscriptionKey
from src.workstation.instruments import synthetic_instrument
from src.workstation.paper import PaperCheckpoint, PaperEngine, PaperStore
from src.workstation.quality import ClockReading
from src.workstation.recording import RecordedBatch
from src.workstation.replay import ReplayClock
from test_workstation_paper import (
    FREE,
    config,
    observation,
    request,
    streaming_instrument,
)

DEEP = os.environ.get("PHASE3_DEEP") == "1"
PROFILES = tuple(
    product(
        ("gap", "source", "segment"),
        (False, True),
        (False, True),
        (0, 1, 3, 7) if DEEP else (0, 3),
        (-2, -1, 0, 1, 2) if DEEP else (-1, 0, 1),
    )
)


def at(t):
    return ClockReading("synthetic-clock", t, t)


def identity(book):
    return (
        book.metadata_version,
        book.connection_epoch,
        book.segment_id,
        book.asof.ingest_ordinal,
        book.asof.receive_mono_ns,
        str(book.asks[0].price),
        str(book.asks[0].quantity),
    )


@dataclass
class Model:
    """One scoped spot key: loss precedes due work, observations win due ties."""

    delay: int
    latency: int
    source: tuple | None
    current: tuple | None
    key: SubscriptionKey
    delayed: tuple | None = None
    t: int = 108
    delivery: int = 2
    frozen: bool = False
    loss: tuple | None = None
    orders: list = field(default_factory=list)
    fills: list = field(default_factory=list)

    def advance(self, t, inclusive=True):
        def due(value):
            return value < t or inclusive and value == t

        while True:
            pending = next(
                (o for o in self.orders if o[1] == "pending" and due(o[0])), None
            )
            if (
                self.delayed is not None
                and due(self.delayed[0])
                and (pending is None or self.delayed[0] <= pending[0])
            ):
                self.current = self.delayed[1]
                self.delayed = None
            elif pending is not None:
                pending[1:] = (
                    ["filled", None]
                    if self.current
                    else ["cancelled", "instrument_not_observed"]
                )
                if self.current:
                    self.fills.append((pending[0], self.delivery, self.current))
            else:
                break
        self.t = t

    def step(self, delivery, t, *, loss=False, fresh=None, reason=None):
        if self.frozen:
            return
        if loss:
            if any(o[1] == "pending" for o in self.orders):
                self.frozen = True
                self.loss = (t, reason)
                return
            self.source = self.current = self.delayed = None
        self.advance(t, False)
        self.delivery = delivery
        if fresh:
            self.source = fresh
            self.delayed = (t + self.delay, fresh)
        self.advance(t)

    def submit(self):
        self.orders.append([self.t + self.latency, "pending", None])
        self.advance(self.t)


def compare(engine, model, trace):
    """Decode only the observed owner; all expected identities are authored text."""
    state = paper._decode(engine.checkpoint(), PaperCheckpoint)
    snap = engine.snapshot(None)
    context = f"trace={trace!r}"
    assert all(
        b.key == model.key
        and b.instrument_id == model.key.instrument_id
        and b.revision == 1
        for b in (*state.books, *state.source_books, *(x.book for x in state.delayed))
    ), "identity " + context
    assert tuple(map(identity, state.source_books)) == (
        (model.source,) if model.source else ()
    ), "source " + context
    assert tuple(map(identity, state.books)) == (
        (model.current,) if model.current else ()
    ), "current " + context
    assert tuple((x.available_at.mono_ns, identity(x.book)) for x in state.delayed) == (
        (model.delayed,) if model.delayed else ()
    ), "delayed " + context
    assert (snap.at, snap.delivery_index) == (at(model.t), model.delivery), (
        "cut " + context
    )
    assert bool(engine.frozen_reason) == model.frozen, "freeze " + context
    assert ("observation_gap" in snap.reasons) == model.frozen, context
    if model.frozen:
        provenance = json.loads(engine.frozen_reason.split(":", 1)[1])
        assert provenance["at"] == {
            "clock_id": "synthetic-clock",
            "mono_ns": model.loss[0],
            "wall_ns": model.loss[0],
        }, context
        assert provenance["reason"].startswith(model.loss[1]), context
        assert len(provenance["affected_keys"]) == 1, context
    assert [(o.arrival_at.mono_ns, o.status, o.reasons) for o in snap.orders] == [
        (due, status, (reason, "ioc_remainder_cancelled") if reason else ())
        for due, status, reason in model.orders
    ], "orders " + context
    assert [(o.filled_quantity, o.remaining_quantity) for o in snap.orders] == [
        (1, 0) if status == "filled" else (0, 1) for _, status, _ in model.orders
    ], context
    assert len(snap.fills) == len(model.fills), "fills " + context
    for fill, (due, delivery, evidence) in zip(snap.fills, model.fills, strict=True):
        assert (fill.book_key, fill.book_revision) == (model.key, 1), context
        assert (
            fill.at,
            fill.delivery_index,
            fill.book_asof.ingest_ordinal,
            fill.book_asof.receive_mono_ns,
            fill.quantity,
            fill.notional_quote,
            fill.fee_amount,
            str(fill.consumed_levels[0].price),
        ) == (
            at(due),
            delivery,
            evidence[3],
            evidence[4],
            1,
            int(evidence[5].split(".")[0]),
            0,
            evidence[5],
        ), context
    assert {b.asset_id: b.available for b in snap.balances} == {
        "USD": 1000 - sum(int(e[5].split(".")[0]) for _, _, e in model.fills),
        "BTC": len(model.fills),
    }, "balances " + context


def history(path, profile, *, witness=None, fault=None):
    boundary, peer_loss, dependent, delay, offset = profile
    stream, old, first = observation(asks=(("100.00", "20.00"),))
    peer, _, _ = observation(synthetic_instrument(base="ETH"))
    peer = replace(peer, stream_id="source-model-peer")
    seed = (
        stream.instrument.metadata_version,
        0,
        "synthetic-segment",
        1,
        100,
        "100.00",
        "20.00",
    )
    model = Model(delay, 10 if dependent else 0, seed, seed, key=stream.key)
    clock = ReplayClock()
    store = PaperStore(path)
    try:
        engine = PaperEngine((stream, peer), store, "synthetic:source-model")
        clock.advance(first.events[0])
        engine.on_batch(first, (old,), clock)
        engine.configure(
            config(
                stream.instrument, feed_latency_ns=delay, order_latency_ns=model.latency
            ),
            now=at(100),
            delivery_index=1,
        )
        trace = []
        retained = old

        def feed(name, delivery, t, target=stream, *, loss=False, fresh=False):
            nonlocal retained
            epoch = 1 if boundary == "source" else 0
            segment = (
                "replacement-segment" if boundary == "segment" else "synthetic-segment"
            )
            payload = (
                Gap("model_loss")
                if boundary == "gap"
                else Control("source_change", "model_loss")
            )
            if fresh:
                _, _, batch = observation(
                    stream.instrument,
                    mono=t,
                    delivery=delivery,
                    asks=(("110.00", "20.00"),),
                )
                event = replace(
                    batch.events[0], connection_epoch=epoch, segment_id=segment
                )
                retained = (
                    BookReducer(
                        stream.instrument, stream.key, epoch=epoch, segment_id=segment
                    )
                    .apply((event,))
                    .book
                )
                assert retained is not None
                expected = (
                    stream.instrument.metadata_version,
                    epoch,
                    segment,
                    delivery,
                    t,
                    "110.00",
                    "20.00",
                )
            else:
                event = replace(
                    first.events[0],
                    stream_id=target.stream_id,
                    key=target.key,
                    ingest_ordinal=delivery,
                    receive_mono_ns=t,
                    receive_wall_ns=t,
                    connection_epoch=epoch if delivery >= 3 and target == stream else 0,
                    segment_id=segment
                    if delivery >= 3 and target == stream
                    else "synthetic-segment",
                    payload=payload if loss else Control("heartbeat"),
                )
                expected = None
            clock.advance(event)
            engine.on_batch(RecordedBatch(delivery, (event,)), (retained,), clock)
            model.step(
                delivery,
                t,
                loss=loss and target == stream,
                fresh=expected,
                reason="canonical_gap:model_loss"
                if boundary == "gap"
                else "canonical_source_change:model_loss",
            )
            trace.append(name)
            compare(engine, model, trace)

        def submit():
            engine.submit(
                request(stream), now=at(model.t), delivery_index=model.delivery
            )
            model.submit()
            compare(engine, model, trace + ["submit"])

        feed("mature-baseline", 2, 108)
        if dependent:
            submit()
        feed(boundary, 3, 118 + offset, peer if peer_loss else stream, loss=True)
        if witness:
            fault()
            feed(
                "retained-heartbeat" if witness == "stale" else "genuine-replacement",
                4,
                130,
                fresh=witness == "refuse",
            )
            return
        if not dependent:
            submit()
        feed("unaffected-heartbeat", 4, 121, peer)
        feed("retained-heartbeat", 5, 122)
        feed("genuine-replacement", 6, 123, fresh=True)
        feed("before-maturity", 7, 123 + max(0, delay - 1), peer)
        feed("maturity", 8, 123 + delay, peer)
        if not model.frozen:
            submit()
        feed("suffix", 9, 140, peer)
    finally:
        store.close()


@pytest.mark.parametrize("profile", PROFILES)
def test_generated_scoped_source_histories(tmp_path, profile):
    history(tmp_path / "source.sqlite", profile)


@pytest.mark.parametrize("mutant", ("stale", "refuse"))
def test_minimal_source_mutants(tmp_path, monkeypatch, mutant):
    profile = ("gap", False, False, 0, 0)
    # Same real path must pass before injecting precisely the transaction-proof fault.
    history(tmp_path / "control.sqlite", profile)
    history(
        tmp_path / "minimal-control.sqlite", profile, witness=mutant, fault=lambda: None
    )

    def fault():
        monkeypatch.setattr(
            PaperEngine,
            "_batch_observes_book",
            staticmethod(lambda *args: mutant == "stale"),
        )

    with pytest.raises(AssertionError, match="source trace="):
        history(tmp_path / "mutant.sqlite", profile, witness=mutant, fault=fault)


@pytest.mark.parametrize("authority", ("verified", "missing", "unverified"))
@pytest.mark.parametrize("delay,offset", tuple(product((0, 3), (-1, 0, 1))))
@pytest.mark.parametrize("dated_fee", (False, True))
def test_descriptor_authority_and_fee_arrival_ties(
    tmp_path, authority, delay, offset, dated_fee
):
    stream, initial, first = observation(asks=(("100.00", "20.00"),))
    descriptor = replace(stream.instrument, metadata_version="authority-v2")
    if authority == "unverified":
        descriptor = replace(
            streaming_instrument(descriptor), metadata_version="authority-v2"
        )
    maturity = 110 + delay
    due = maturity + offset
    fee_date = maturity if dated_fee else 1
    store = PaperStore(tmp_path / "authority.sqlite")
    clock = ReplayClock()
    trace = (authority, delay, offset, dated_fee)
    try:
        engine = PaperEngine((stream,), store, "synthetic:authority-model")

        def feed(batch, book):
            clock.advance(batch.events[0])
            engine.on_batch(batch, (book,), clock)

        def tick(delivery, t, book):
            event = replace(
                first.events[0],
                ingest_ordinal=delivery,
                receive_mono_ns=t,
                receive_wall_ns=t,
                payload=Control("heartbeat"),
            )
            feed(RecordedBatch(delivery, (event,)), book)

        feed(first, initial)
        engine.configure(
            config(
                stream.instrument,
                feed_latency_ns=delay,
                order_latency_ns=due - 100,
                fee=replace(FREE, asof_wall_ns=fee_date),
            ),
            now=at(100),
            delivery_index=1,
        )
        engine.submit(request(stream), now=at(100), delivery_index=1)
        if authority != "missing":
            engine.replace_streams(
                (replace(stream, instrument=descriptor),), books=(), now=at(100)
            )
        _, fresh, second = observation(
            descriptor, mono=110, delivery=2, asks=(("110.00", "20.00"),)
        )
        feed(second, fresh)
        state = paper._decode(engine.checkpoint(), PaperCheckpoint)
        expected_new = (
            "authority-v2",
            0,
            "synthetic-segment",
            2,
            110,
            "110.00",
            "20.00",
        )
        expected_old = (
            stream.instrument.metadata_version,
            0,
            "synthetic-segment",
            1,
            100,
            "100.00",
            "20.00",
        )
        assert tuple(map(identity, state.source_books)) == (expected_new,), trace
        assert tuple(map(identity, state.books)) == (
            expected_old if delay else expected_new,
        ), trace
        assert tuple(
            (x.available_at.mono_ns, identity(x.book)) for x in state.delayed
        ) == (((maturity, expected_new),) if delay else ()), trace
        tick(3, 120, fresh)
        snapshot = engine.snapshot(None)
        reason = (
            "instrument_metadata_unavailable"
            if offset >= 0 and authority == "missing"
            else "instrument_metadata_unverified"
            if offset >= 0 and authority == "unverified"
            else "fee_date_in_future"
            if due < fee_date
            else None
        )
        order = snapshot.orders[0]
        assert (order.status, order.reasons, order.filled_quantity) == (
            ("cancelled", (reason, "ioc_remainder_cancelled"), 0)
            if reason
            else ("filled", (), 1)
        ), trace
        assert len(snapshot.fills) == int(reason is None), trace
        price = 100 if offset < 0 else 110
        if not reason:
            fill = snapshot.fills[0]
            assert (
                fill.at,
                fill.delivery_index,
                fill.book_asof.ingest_ordinal,
                fill.quantity,
                fill.notional_quote,
                fill.fee_amount,
            ) == (
                at(due),
                1 if due < 110 else 2,
                1 if offset < 0 else 2,
                1,
                price,
                0,
            ), trace
        assert {b.asset_id: b.available for b in snapshot.balances} == {
            "USD": 1000 - (price if not reason else 0),
            "BTC": int(reason is None),
        }, trace
        # Real subsequent descriptor + native update, not a blanket refusal oracle.
        verified = replace(stream.instrument, metadata_version="authority-v3")
        engine.replace_streams(
            (replace(stream, instrument=verified),), books=(), now=at(120)
        )
        _, recovery, fourth = observation(
            verified, mono=130, delivery=4, asks=(("120.00", "20.00"),)
        )
        feed(fourth, recovery)
        tick(5, 140, recovery)
        engine.submit(request(stream), now=at(140), delivery_index=5)
        tick(6, 160, recovery)
        complete = engine.snapshot(None)
        assert complete.orders[-1].status == "filled", trace
        assert (
            complete.fills[-1].book_asof.ingest_ordinal,
            complete.fills[-1].notional_quote,
            complete.fills[-1].fee_amount,
        ) == (4, 120, 0), trace
        assert {b.asset_id: b.available for b in complete.balances} == {
            "USD": 880 - (price if not reason else 0),
            "BTC": 1 + int(reason is None),
        }, trace
    finally:
        store.close()


def test_unapplied_command_is_not_descriptor_authority(tmp_path):
    stream, old, first = observation(asks=(("100.00", "20.00"),))
    pinned = replace(
        stream, instrument=replace(stream.instrument, metadata_version="pinned-v2")
    )
    store = PaperStore(tmp_path / "future-command.sqlite")
    clock = ReplayClock()
    try:
        engine = PaperEngine((stream,), store, "synthetic:future-authority")

        def feed(batch, book):
            clock.advance(batch.events[0])
            engine.on_batch(batch, (book,), clock)

        def cut(count):
            snap = engine.snapshot(None)
            assert [o.status for o in snap.orders] == ["cancelled"] + ["filled"] * (
                count - 1
            )
            assert snap.orders[0].reasons == (
                "instrument_metadata_unavailable",
                "ioc_remainder_cancelled",
            )
            assert [
                (f.book_asof.ingest_ordinal, f.notional_quote) for f in snap.fills
            ] == [(2, 110)] * (count - 1)
            assert {b.asset_id: b.available for b in snap.balances} == {
                "USD": 1000 - 110 * (count - 1),
                "BTC": count - 1,
            }

        feed(first, old)
        engine.configure(
            config(pinned.instrument), now=at(100), delivery_index=1, streams=(pinned,)
        )
        engine.submit(request(stream), now=at(100), delivery_index=1)
        cut(1)
        engine.replace_streams((stream,), books=(), now=at(100))
        _, new, second = observation(
            stream.instrument, mono=200, delivery=2, asks=(("110.00", "20.00"),)
        )
        feed(second, new)
        engine.submit(request(stream), now=at(200), delivery_index=2)
        cut(2)
        engine.reset()
        clock.reset()
        feed(first, old)
        cut(1)  # Future means an unapplied command, not an invented venue date.
        checkpoint = engine.checkpoint()
        feed(second, new)
        cut(2)
        engine.reset()
        engine.restore(checkpoint)
        cut(1)
        feed(second, new)
        cut(2)
    finally:
        store.close()
