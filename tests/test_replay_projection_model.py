"""Bounded synthetic projection histories; expected state is an authored ledger.

No recorder, disk fixture, production hash or reducer transition supplies the
membership, lexical book, cursor, epoch or quality oracle.
"""

import base64
from dataclasses import dataclass, fields, is_dataclass, replace
from decimal import Decimal
from hashlib import sha256
from itertools import product
import json

import pytest

from src.workstation.adapters.hyperliquid import HyperliquidAdapter
from src.workstation.book import ReducerState
from src.workstation.events import (
    BookUpdate,
    Control,
    Gap,
    LevelChange,
    SegmentId,
    StreamId,
    SubscriptionKey,
    synthetic_envelope,
)
from src.workstation.projection import RecordingProjection
from src.workstation.recording import StreamSpec
from src.workstation.wire import dumps, loads


@pytest.fixture(scope="module")
def model_streams():
    adapter = HyperliquidAdapter()
    metadata = adapter.parse_metadata(
        {"collateralToken": 0, "universe": [{"name": "BTC", "szDecimals": 5}]},
        {
            "tokens": [
                {"name": "USDC", "index": 0, "tokenId": "0xusdc", "szDecimals": 8}
            ],
            "universe": [],
        },
        fetch_wall_ns=1,
        payload_hash="synthetic-projection-model",
    )
    instrument = next(i for i in metadata.instruments if i.native_symbol == "BTC")
    key = SubscriptionKey.for_instrument(instrument, channel="book")
    reducer = adapter.new_reducer(instrument, key)
    # Reverse registration order, with deliberately overlapping economic books.
    return tuple(
        StreamSpec(
            StreamId(name),
            instrument,
            key,
            reducer.adapter_revision,
            reducer.config_hash,
        )
        for name in ("model-z", "model-a")
    )


@dataclass(frozen=True)
class Ledger:
    epoch: int = 1
    capture_complete: bool = True
    cursor: tuple[int, int] | None = None
    revision: int = 0
    book_cursor: tuple[int, int] | None = None
    bids: tuple[tuple[str, str], ...] = ()
    asks: tuple[tuple[str, str], ...] = ()
    lifecycle: str = "waiting_snapshot"
    integrity: str = "unknown"
    synchronized: bool = False
    transport_alive: bool = False
    reasons: tuple[str, ...] = ()
    continuous_since: int | None = None


ACTIONS = (
    "snapshot",
    "lexical",
    "gap",
    "loss",
    "reset",
    "disconnect",
    "source",
    "obsolete",
)


def advance(previous, action, ordinal):
    """Small declarative ledger: no production state, hashes or callbacks."""
    if action == "source":
        return Ledger(
            epoch=previous.epoch + 1, capture_complete=previous.capture_complete
        )
    if action == "obsolete":
        return previous
    cursor = (ordinal, 0)
    if action in ("snapshot", "lexical"):
        lexical = action == "lexical"
        return replace(
            previous,
            cursor=cursor,
            revision=previous.revision + 1,
            book_cursor=cursor,
            bids=(("60000.00", "1.00000"), ("59999.00", "3.00000"))
            if lexical
            else (("60000.0", "1.0"), ("59999.0", "3.0")),
            asks=(("60001.00", "2.00000"),) if lexical else (("60001.0", "2.0"),),
            lifecycle="live",
            integrity="valid",
            synchronized=True,
            transport_alive=True,
            reasons=(),
            continuous_since=ordinal,
        )
    if action == "loss":
        return replace(previous, cursor=cursor, capture_complete=False)
    assert action in ("gap", "reset", "disconnect")
    return replace(
        previous,
        cursor=cursor,
        lifecycle="disconnected" if action == "disconnect" else "resynchronizing",
        integrity="invalid",
        synchronized=False,
        transport_alive=False if action == "disconnect" else previous.transport_alive,
        reasons=("model-" + action,),
        continuous_since=None,
    )


def event_for(spec, previous, action, ordinal):
    epoch = previous.epoch
    if action in ("snapshot", "lexical", "obsolete"):
        expected = advance(
            previous, "snapshot" if action == "obsolete" else action, ordinal
        )
        # Unsorted inputs force production side ordering rather than test ordering.
        changes = [
            LevelChange(side, Decimal(price), Decimal(quantity))
            for side, levels in (("ask", expected.asks), ("bid", expected.bids[::-1]))
            for price, quantity in levels
        ]
        payload = BookUpdate("snapshot", tuple(changes))
        if action == "obsolete":
            epoch -= 1
    elif action in ("gap", "loss"):
        payload = Gap(
            "model-" + action,
            first_missing_ordinal=ordinal,
            last_missing_ordinal=ordinal + 2,
            continuity_lost=action == "gap",
            capture_lost=action == "loss",
            affected_streams=(spec.stream_id,),
        )
    else:
        payload = Control(
            "source_change" if action == "source" else action, "model-" + action
        )
        if action == "source":
            epoch += 1
    return synthetic_envelope(
        spec.instrument,
        payload,
        ordinal=ordinal,
        epoch=epoch,
        key=spec.key,
        stream_id=spec.stream_id,
        segment_id=SegmentId(f"model-segment-{epoch}"),
        connection_id=f"model-connection-{epoch}",
        source_mode="ws_snapshot",
    )


def apply_action(projection, specs, ledger, step, ordinal):
    stream, action = step
    previous = ledger.get(stream, Ledger())
    event = event_for(specs[stream], previous, action, ordinal)
    projection.apply_events((event,))
    return {**ledger, stream: advance(previous, action, ordinal)}


def assert_ledger(projection, ledger):
    checkpoints = projection.checkpoints()
    auxiliary = json.loads(projection.checkpoint_state())["value"]
    expected_streams = sorted(ledger)
    assert sorted(projection.reducers) == expected_streams
    assert [row[0] for row in auxiliary[3]] == expected_streams
    assert [checkpoint.stream_id for checkpoint in checkpoints] == [
        stream for stream in expected_streams if ledger[stream].cursor is not None
    ]
    # Book provenance has no stream ID, and these streams deliberately share a
    # subscription. Distinct authored cursors identify their ordered publications.
    assert [
        (
            (book.asof.ingest_ordinal, book.asof.event_index),
            book.connection_epoch,
            str(book.segment_id),
            book.revision,
            tuple((str(level.price), str(level.quantity)) for level in book.bids),
            tuple((str(level.price), str(level.quantity)) for level in book.asks),
        )
        for book in projection.books()
    ] == [
        (
            ledger[stream].book_cursor,
            ledger[stream].epoch,
            f"model-segment-{ledger[stream].epoch}",
            ledger[stream].revision,
            ledger[stream].bids,
            ledger[stream].asks,
        )
        for stream in expected_streams
        if ledger[stream].book_cursor is not None
    ]
    by_stream = {checkpoint.stream_id: checkpoint for checkpoint in checkpoints}
    for row in auxiliary[3]:
        stream, mode, epoch, segment, complete, checkpoint_hash = row
        expected = ledger[stream]
        assert (mode, epoch, segment, complete) == (
            "ws_snapshot",
            str(expected.epoch),
            f"model-segment-{expected.epoch}",
            expected.capture_complete,
        )
        assert bool(checkpoint_hash) is (expected.cursor is not None)
        reducer = projection.reducers[stream]
        assert reducer.epoch == expected.epoch
        assert reducer.segment_id == f"model-segment-{expected.epoch}"
        assert reducer.synchronized is expected.synchronized
        quality = reducer.quality
        assert (
            quality.lifecycle,
            quality.integrity,
            quality.transport_alive,
            quality.capture_complete,
            quality.reason_codes,
            quality.continuous_since_ordinal,
        ) == (
            expected.lifecycle,
            expected.integrity,
            expected.transport_alive,
            expected.capture_complete,
            expected.reasons,
            expected.continuous_since,
        )
        if expected.cursor is not None:
            checkpoint = by_stream[stream]
            assert (checkpoint.ordinal, checkpoint.event_index) == expected.cursor
            assert checkpoint.segment_id == f"model-segment-{expected.epoch}"
            state = loads(checkpoint.reducer_state, ReducerState)
            assert state.last_order == expected.cursor
            assert state.epoch == expected.epoch
            assert state.segment_id == f"model-segment-{expected.epoch}"
            assert state.revision == expected.revision
            assert state.initialized is expected.synchronized
            assert [
                (str(level.price), str(level.quantity)) for level in state.bids
            ] == list(expected.bids)
            assert [
                (str(level.price), str(level.quantity)) for level in state.asks
            ] == list(expected.asks)
        book = reducer.book
        if expected.book_cursor is None:
            assert book is None
        else:
            assert book is not None
            assert (
                book.asof.ingest_ordinal,
                book.asof.event_index,
            ) == expected.book_cursor
            assert book.connection_epoch == expected.epoch
            assert book.revision == expected.revision
            assert book.quality == quality
            assert [
                (str(level.price), str(level.quantity)) for level in book.bids
            ] == list(expected.bids)
            assert [
                (str(level.price), str(level.quantity)) for level in book.asks
            ] == list(expected.asks)


def test_exhaustive_two_step_histories_restore_and_distinguishing_suffix(model_streams):
    """All 16² branches; every distinct prefix is restored and both streams continue.

    The seed makes streams overlap, while each action leaves the other stream
    idle. Equal economics with different spelling must not reuse stale state.
    A fresh snapshot suffix distinguishes pristine/revision/epoch/loss history.
    Shared prefixes are checked once, without dropping any two-action branch.
    """
    specs = {spec.stream_id: spec for spec in model_streams}
    left, right = sorted(specs)
    alphabet = tuple(product((left, right), ACTIONS))
    seed = ((left, "snapshot"), (right, "lexical"))
    suffix = ((right, "snapshot"), (left, "lexical"))

    def check_prefix(owner, ledger, ordinal):
        assert_ledger(owner, ledger)
        saved = owner.checkpoints()
        auxiliary = owner.checkpoint_state()
        restored = RecordingProjection(model_streams)
        restored.restore(saved, auxiliary)
        assert_ledger(restored, ledger)
        continued = ledger
        for offset, continuation in enumerate(suffix, ordinal + 1):
            continued = apply_action(restored, specs, continued, continuation, offset)
            assert_ledger(restored, continued)
        # Continuation cannot mutate the live owner or its frozen checkpoints.
        assert_ledger(owner, ledger)
        assert owner.checkpoint_state() == auxiliary
        assert tuple(cp.reducer_state for cp in owner.checkpoints()) == tuple(
            cp.reducer_state for cp in saved
        )
        return saved, auxiliary

    owner = RecordingProjection(model_streams)
    ledger = {}
    assert_ledger(owner, ledger)
    for ordinal, step in enumerate(seed, 1):
        ledger = apply_action(owner, specs, ledger, step, ordinal)
        seed_checkpoint = check_prefix(owner, ledger, ordinal)
    for first in alphabet:
        prefix = RecordingProjection(model_streams)
        prefix.restore(*seed_checkpoint)
        prefix_ledger = apply_action(prefix, specs, ledger, first, 3)
        prefix_checkpoint = check_prefix(prefix, prefix_ledger, 3)
        for second in alphabet:
            branch = RecordingProjection(model_streams)
            branch.restore(*prefix_checkpoint)
            branch_ledger = apply_action(branch, specs, prefix_ledger, second, 4)
            check_prefix(branch, branch_ledger, 4)


def seeded_projection(model_streams):
    specs = {spec.stream_id: spec for spec in model_streams}
    ledger = {}
    owner = RecordingProjection(model_streams)
    for ordinal, stream in enumerate(sorted(specs), 1):
        ledger = apply_action(owner, specs, ledger, (stream, "snapshot"), ordinal)
    return owner, specs, ledger


@pytest.mark.parametrize(
    "malformation",
    [
        "mixed",
        "duplicate",
        "conflicting_duplicate",
        "duplicate_auxiliary",
        "auxiliary_epoch",
        "auxiliary_segment",
        "auxiliary_complete",
    ],
)
def test_failed_checkpoint_group_restore_leaves_owner_and_continuation_untouched(
    model_streams, malformation
):
    owner, specs, ledger = seeded_projection(model_streams)
    original = owner.checkpoints()
    original_auxiliary = owner.checkpoint_state()
    left, right = sorted(specs)
    ledger = apply_action(owner, specs, ledger, (right, "loss"), 3)
    ledger = apply_action(owner, specs, ledger, (left, "lexical"), 4)
    newer = owner.checkpoints()
    auxiliary = original_auxiliary
    if malformation == "mixed":
        bad = (original[0], newer[1])
    elif malformation == "duplicate":
        bad = (*original, original[0])
    elif malformation == "conflicting_duplicate":
        bad = (newer[0], *original)
    else:
        bad = original
        document = json.loads(auxiliary)
        rows = document["value"][3]
        if malformation == "duplicate_auxiliary":
            rows.append(rows[0])
        else:
            # Preserve the genuine checkpoint and its matching state hash while
            # contradicting one auxiliary field. Fail after the first stream has
            # already restored into the candidate, without replacing live owners.
            row = rows[-1]
            if malformation == "auxiliary_epoch":
                row[2] = str(int(row[2]) + 1)
            elif malformation == "auxiliary_segment":
                row[3] = "unrecorded-segment"
            else:
                row[4] = not row[4]
        auxiliary = json.dumps(document).encode()
    before = owner.checkpoint_state()
    reducer_owners = tuple(owner.reducers.values())
    with pytest.raises(ValueError):
        owner.restore(bad, auxiliary)
    assert all(
        actual is expected
        for actual, expected in zip(
            owner.reducers.values(), reducer_owners, strict=True
        )
    )
    assert owner.checkpoint_state() == before
    assert tuple(cp.reducer_state for cp in owner.checkpoints()) == tuple(
        cp.reducer_state for cp in newer
    )
    assert_ledger(owner, ledger)
    for ordinal, step in enumerate(
        ((left, "source"), (right, "lexical"), (left, "snapshot")), 5
    ):
        ledger = apply_action(owner, specs, ledger, step, ordinal)
        assert_ledger(owner, ledger)


@pytest.mark.parametrize("canonical", [False, True])
def test_checkpoint_wire_roundtrip_restores_embedded_lexical_book(
    model_streams, canonical
):
    owner, specs, ledger = seeded_projection(model_streams)
    left, right = sorted(specs)
    ledger = apply_action(owner, specs, ledger, (left, "lexical"), 3)
    saved = owner.checkpoints()
    restored = RecordingProjection(model_streams)
    restored.restore(
        tuple(loads(dumps(cp, canonical=canonical)) for cp in saved),
        owner.checkpoint_state(),
    )
    assert_ledger(restored, ledger)
    for reducer in restored.reducers.values():
        assert str(reducer.quality.coverage.worst_bid) == (
            "59999.00" if reducer.book.asof.ingest_ordinal == 3 else "59999.0"
        )
        assert str(reducer.book.quality.coverage.worst_ask) == (
            "60001.00" if reducer.book.asof.ingest_ordinal == 3 else "60001.0"
        )
    for ordinal, step in enumerate(((right, "lexical"), (left, "snapshot")), 4):
        ledger = apply_action(restored, specs, ledger, step, ordinal)
        assert_ledger(restored, ledger)


@pytest.mark.parametrize("canonical", [False, True])
def test_tiny_quantity_checkpoint_roundtrip_preserves_embedded_spelling(
    model_streams, canonical
):
    instrument = replace(model_streams[0].instrument, lot_size=Decimal("0.00000001"))
    template = HyperliquidAdapter().new_reducer(instrument, model_streams[0].key)
    spec = replace(
        model_streams[0],
        instrument=instrument,
        adapter_revision=template.adapter_revision,
        config_hash=template.config_hash,
    )
    owner = RecordingProjection((spec,))
    snapshot = event_for(spec, Ledger(), "lexical", 1)
    snapshot = replace(
        snapshot,
        payload=BookUpdate(
            "snapshot",
            tuple(
                replace(
                    change,
                    quantity=Decimal(
                        "0.00000010" if change.side == "bid" else "0.00000020"
                    ),
                )
                for change in snapshot.payload.changes
            ),
        ),
    )
    owner.apply_events((snapshot,))
    saved = owner.checkpoints()
    restored = RecordingProjection((spec,))
    restored.restore(
        tuple(loads(dumps(cp, canonical=canonical)) for cp in saved),
        owner.checkpoint_state(),
    )
    book = restored.reducers[spec.stream_id].book
    assert book is not None
    assert [(str(level.price), str(level.quantity)) for level in book.bids] == [
        ("60000.00", "1.0E-7"),
        ("59999.00", "1.0E-7"),
    ]
    assert [(str(level.price), str(level.quantity)) for level in book.asks] == [
        ("60001.00", "2.0E-7"),
    ]
    assert str(book.quality.coverage.worst_bid) == "59999.00"
    assert str(book.quality.coverage.worst_ask) == "60001.00"
    assert restored.checkpoints()[0].reducer_state == saved[0].reducer_state


@pytest.mark.parametrize("canonical_base", [False, True])
def test_outer_checkpoint_mixed_canonical_book_rejects_atomically(
    model_streams, canonical_base
):
    owner, specs, ledger = seeded_projection(model_streams)
    original = owner.checkpoints()
    checkpoint = original[-1]
    lexical = checkpoint.book
    canonical = loads(dumps(lexical))
    # Both directions contain individually legitimate spellings, but neither
    # mixed book is one of the two complete permitted outer representations.
    base, other = (canonical, lexical) if canonical_base else (lexical, canonical)
    changed = replace(
        base,
        quality=replace(
            base.quality,
            coverage=replace(
                base.quality.coverage,
                worst_bid=other.quality.coverage.worst_bid,
            ),
        ),
    )
    bad = (*original[:-1], replace(checkpoint, book=changed))
    auxiliary = owner.checkpoint_state()
    stream = min(specs)
    ledger = apply_action(owner, specs, ledger, (stream, "lexical"), 3)
    before = owner.checkpoint_state()
    reducer_owners = tuple(owner.reducers.values())
    with pytest.raises(ValueError, match="inconsistent checkpoint book spelling"):
        owner.restore(bad, auxiliary)
    assert all(
        actual is expected
        for actual, expected in zip(
            owner.reducers.values(), reducer_owners, strict=True
        )
    )
    assert owner.checkpoint_state() == before
    assert_ledger(owner, ledger)
    ledger = apply_action(owner, specs, ledger, (stream, "snapshot"), 4)
    assert_ledger(owner, ledger)


@pytest.mark.parametrize(
    "field", ["bid_quantity", "ask_price", "coverage_worst_bid", "coverage_worst_ask"]
)
def test_outer_checkpoint_book_lexical_mismatch_rejects_atomically(
    model_streams, field
):
    owner, specs, ledger = seeded_projection(model_streams)
    original = owner.checkpoints()
    auxiliary = owner.checkpoint_state()
    checkpoint = original[-1]
    book = checkpoint.book
    assert book is not None
    native = loads(checkpoint.reducer_state, ReducerState)
    assert native.book is not None
    if field == "bid_quantity":
        before = book.bids[0].quantity
        after = Decimal("1.00000")
        changed = replace(
            book,
            bids=(replace(book.bids[0], quantity=after), *book.bids[1:]),
        )
    elif field == "ask_price":
        before = book.asks[0].price
        after = Decimal("60001.00000")
        changed = replace(
            book,
            asks=(replace(book.asks[0], price=after), *book.asks[1:]),
        )
    else:
        bound = field.removeprefix("coverage_")
        before = getattr(book.quality.coverage, bound)
        assert before is not None
        after = Decimal(str(before) + "0000")
        changed = replace(
            book,
            quality=replace(
                book.quality,
                coverage=replace(book.quality.coverage, **{bound: after}),
            ),
        )
    assert before == after
    assert str(before) != str(after)
    # Numeric dataclass equality hides the disagreement in the actual outer
    # Book; neither the serialized reducer state nor its digest is changed.
    assert changed == native.book
    bad = (*original[:-1], replace(checkpoint, book=changed))

    left, right = sorted(specs)
    ledger = apply_action(owner, specs, ledger, (left, "lexical"), 3)
    ledger = apply_action(owner, specs, ledger, (right, "loss"), 4)
    state = owner.checkpoint_state()
    reducer_owners = tuple(owner.reducers.values())
    with pytest.raises(ValueError):
        owner.restore(bad, auxiliary)
    assert all(
        actual is expected
        for actual, expected in zip(
            owner.reducers.values(), reducer_owners, strict=True
        )
    )
    assert owner.checkpoint_state() == state
    assert_ledger(owner, ledger)
    for ordinal, step in enumerate(((right, "lexical"), (left, "snapshot")), 5):
        ledger = apply_action(owner, specs, ledger, step, ordinal)
        assert_ledger(owner, ledger)


def test_nonadvancing_source_epoch_rejection_preserves_live_owner(model_streams):
    owner, specs, ledger = seeded_projection(model_streams)
    stream = min(specs)
    good = event_for(specs[stream], ledger[stream], "source", 3)
    before = owner.checkpoint_state()
    for epoch in (0, ledger[stream].epoch):
        with pytest.raises(ValueError, match="nonadvancing recorded source epoch"):
            owner.apply_events((replace(good, connection_epoch=epoch),))
        assert owner.checkpoint_state() == before
        assert_ledger(owner, ledger)
    snapshot = event_for(specs[stream], ledger[stream], "lexical", 3)
    for rejected in (
        replace(snapshot, connection_epoch=0),
        replace(snapshot, connection_epoch=2),
        replace(snapshot, segment_id=SegmentId("unannounced-segment")),
    ):
        owner.apply_events((rejected,))
        assert owner.checkpoint_state() == before
        assert_ledger(owner, ledger)
    ledger = apply_action(owner, specs, ledger, (stream, "lexical"), 4)
    assert_ledger(owner, ledger)


def canonical_value(value):
    """Independent JSON preimage for trusted persisted native reducer records.

    Deliberately not a general wire validator: production must still validate
    native state before hashing. Decimal formatting uses only the stdlib.
    """
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, Decimal):
        if not value:
            return "0"
        fixed = format(value, "f")
        return fixed.rstrip("0").rstrip(".") if "." in fixed else fixed
    if isinstance(value, int):
        return str(value)
    if isinstance(value, bytes):
        return {"$bytes": base64.b64encode(value).decode("ascii")}
    if isinstance(value, frozenset):
        return [canonical_value(item) for item in sorted(value)]
    if is_dataclass(value):
        return {
            "$type": type(value).__name__,
            **{
                field.name: canonical_value(getattr(value, field.name))
                for field in fields(value)
            },
        }
    assert isinstance(value, (tuple, list))
    return [canonical_value(item) for item in value]


def independent_state_hash(projection):
    states = []
    for stream, reducer in sorted(projection.reducers.items()):
        persisted = loads(reducer.checkpoint().reducer_state, ReducerState)
        states.append(
            (str(stream), projection.modes[stream], replace(persisted, last_event=None))
        )
    preimage = json.dumps(
        {
            "schema_version": 1,
            "value": canonical_value((states, tuple(projection.dedup))),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")
    return sha256(preimage).hexdigest()


def test_state_hash_has_independent_canonical_preimage_at_each_boundary(model_streams):
    owner, specs, ledger = seeded_projection(model_streams)
    left, right = sorted(specs)
    history = (
        (left, "lexical"),
        (right, "loss"),
        (left, "gap"),
        (right, "source"),
        (left, "disconnect"),
        (right, "snapshot"),
        (left, "source"),
        (left, "lexical"),
    )
    assert owner.state_hash == independent_state_hash(owner)
    for ordinal, step in enumerate(history, 3):
        ledger = apply_action(owner, specs, ledger, step, ordinal)
        assert owner.state_hash == independent_state_hash(owner)
        restored = RecordingProjection(model_streams)
        restored.restore(owner.checkpoints(), owner.checkpoint_state())
        assert (
            restored.state_hash == independent_state_hash(restored) == owner.state_hash
        )


@pytest.mark.parametrize("count", [0, 1, 63, 64, 65, 128, 257, 513])
def test_state_hash_preserves_ordered_dedup_canonical_preimage(model_streams, count):
    owner, _, ledger = seeded_projection(model_streams)
    identities = tuple(
        (f"source-{index}", "venue-λ", 'event-"\\\n', f"識別-{index}-\U0001d11e")
        for index in range(count)
    )
    owner.dedup.clear()
    owner.dedup.update((identity, None) for identity in reversed(identities))
    reverse_hash = owner.state_hash
    assert reverse_hash == independent_state_hash(owner)
    checkpoints = owner.checkpoints()
    book_hash = owner.book_hash

    # Reorder the same owner, preserving membership and all reducer state.
    for identity in identities:
        owner.dedup.move_to_end(identity)
    forward_hash = owner.state_hash
    assert forward_hash == independent_state_hash(owner)
    if count > 1:
        assert forward_hash != reverse_hash
    else:
        assert forward_hash == reverse_hash
    assert owner.checkpoints() == checkpoints
    assert owner.book_hash == book_hash
    assert_ledger(owner, ledger)

    restored = RecordingProjection(model_streams)
    restored.restore(checkpoints, owner.checkpoint_state())
    assert tuple(restored.dedup) == identities
    assert restored.state_hash == independent_state_hash(restored) == forward_hash
    assert_ledger(restored, ledger)

    for identity in reversed(identities):
        owner.dedup.move_to_end(identity)
    assert owner.state_hash == independent_state_hash(owner) == reverse_hash


def test_hash_rechecks_direct_protocol_and_diagnostic_mutations(model_streams):
    owner, specs, ledger = seeded_projection(model_streams)
    stream = min(ledger)
    reducer = owner.reducers[stream]
    good = owner.state_hash
    owner.checkpoints()
    owner.checkpoint_state()
    diagnostic = reducer._last_event
    assert diagnostic is not None
    reducer._last_event = replace(
        diagnostic, payload=Control("heartbeat", "diagnostic", "λ")
    )
    assert owner.state_hash == independent_state_hash(owner) == good
    reducer.protocol_state = b"\x00\xffprotocol-v2"
    assert owner.state_hash == independent_state_hash(owner)
    assert owner.state_hash != good
    # Public checkpoint caches are delivery-owned, unlike state_hash validation.
    ledger = apply_action(owner, specs, ledger, (stream, "lexical"), 3)
    assert_ledger(owner, ledger)
    saved = owner.checkpoints()
    restored = RecordingProjection(model_streams)
    restored.restore(saved, owner.checkpoint_state())
    assert restored.reducers[stream].protocol_state == b"\x00\xffprotocol-v2"
    assert restored.state_hash == owner.state_hash


@pytest.mark.parametrize("mutation", ["epoch", "diagnostic_epoch", "protocol"])
def test_good_hash_does_not_cache_away_native_validation(model_streams, mutation):
    owner, _, ledger = seeded_projection(model_streams)
    reducer = owner.reducers[min(ledger)]
    assert owner.state_hash == independent_state_hash(owner)
    owner.checkpoints()
    owner.checkpoint_state()
    if mutation == "epoch":
        reducer.epoch = 10**128
    elif mutation == "diagnostic_epoch":
        assert reducer._last_event is not None
        reducer._last_event = replace(reducer._last_event, connection_epoch=10**128)
    else:
        reducer.protocol_state = "invalid protocol bytes"
    with pytest.raises(ValueError):
        _ = owner.state_hash
