"""Independent bounded oracle versus real BookReducer, never replay-as-oracle.

Fast: two depth profiles × 149 histories = 298 histories / 1,068 original
transactions, 298 fresh-owner restores, 666 continuation transactions, and 1,490
suffix transactions. PHASE3_DEEP=1 retains these and adds 2,726 histories /
12,248 original transactions, 2,726 restores, 6,156 continuations, 13,630 suffix
transactions. Counts exclude sensitivity/reduction work; no runtime claim.

Synthetic one-stream, one-epoch, depth-two, integer-price/0.001-lot domain. No
provider checksum/sequence protocol, clock regression, metadata/source changes,
capacity exhaustion, sparse large-book path, disk, concurrency or crash claim.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from decimal import Decimal
import os

import pytest

from src.workstation.book import (
    Book,
    BookReducer,
    Level,
    RecoveryRequest,
    Reduction,
    contiguous_sequence,
)
from src.workstation.events import (
    BookUpdate,
    ChecksumInfo,
    Control,
    EventEnvelope,
    Gap,
    LevelChange,
    SequenceInfo,
    SubscriptionKey,
    synthetic_envelope,
)
from src.workstation.instruments import synthetic_instrument
from src.workstation.quality import Capabilities, ClockReading, Quality, evaluate
from src.workstation.wire import dumps, loads
from tools import native_book_model as model


@dataclass(frozen=True)
class Trace:
    phase: str
    action: str
    transaction: model.Transaction
    expected: model.Outcome
    actual: dict[str, object]
    recovery: RecoveryRequest | None

    def __str__(self) -> str:
        return (
            f"{self.phase} {self.transaction.ordinal}:{self.action} "
            f"input={self.transaction!r}\n"
            f"  expected={self.expected!r}\n"
            f"  actual={self.actual!r}; recovery={self.recovery!r}"
        )


class Mismatch(AssertionError):
    def __init__(
        self,
        phase: str,
        field: str,
        prefix: str,
        expected: object,
        actual: object,
        trace: list[Trace],
    ) -> None:
        self.phase, self.field, self.prefix = phase, field, prefix
        self.expected, self.actual = expected, actual
        self.trace = tuple(trace)
        super().__init__(
            f"{phase}/{field} at s+{prefix!r}: expected={expected!r}, actual={actual!r}"
            + "\n"
            + "\n".join(map(str, self.trace))
        )


def calculate_checksum(
    bids: tuple[Level, ...],
    asks: tuple[Level, ...],
    info: ChecksumInfo,
) -> str:
    assert info.algorithm == "synthetic-lexical-v1"
    fields = [f"bid:{level.price}:{level.quantity}" for level in bids]
    fields.extend(f"ask:{level.price}:{level.quantity}" for level in asks)
    return ";".join(fields)


def owner(
    reducer_type: type[BookReducer] = BookReducer, *, truncate: bool
) -> BookReducer:
    instrument = synthetic_instrument()
    key = SubscriptionKey.for_instrument(instrument, depth=2)
    return reducer_type(
        instrument,
        key,
        segment_id="synthetic-segment",
        truncate_depth=truncate,
        capabilities=Capabilities(
            deltas=True, sequence_scope="book", exact_event_flow=True
        ),
        sequence_validator=contiguous_sequence,
        checksum_calculator=calculate_checksum,
    )


def envelopes(
    reducer: BookReducer,
    tx: model.Transaction,
    expected: model.Outcome,
) -> tuple[EventEnvelope, ...]:
    events = []
    for index, event in enumerate(tx.events):
        payload: BookUpdate | Control | Gap
        if event.kind == "heartbeat":
            payload = Control("heartbeat")
        elif event.kind == "gap":
            payload = Gap("synthetic_loss")
        else:
            payload = BookUpdate(
                event.kind,
                tuple(
                    LevelChange(
                        change.side,
                        Decimal(change.price),
                        Decimal(change.quantity),
                        "incremental" if change.incremental else "absolute",
                    )
                    for change in event.changes
                ),
                2,
            )
        checksum = None
        if isinstance(payload, BookUpdate) and index == len(tx.events) - 1:
            checksum = ChecksumInfo(
                "synthetic-lexical-v1",
                "deliberately-wrong"
                if tx.bad_checksum
                else model.checksum(expected.state),
            )
        events.append(
            synthetic_envelope(
                reducer.instrument,
                payload,
                key=reducer.key,
                ordinal=tx.ordinal,
                event_index=index,
                mono_ns=tx.ordinal,
                source_mode="ws_delta",
                sequence=SequenceInfo(
                    "book", first=str(event.sequence), last=str(event.sequence)
                ),
                checksum=checksum,
            )
        )
    return tuple(events)


def expected_view(state: model.State) -> dict[str, object]:
    evidence = state.evidence
    bids, asks = model.lexical(state, "bid"), model.lexical(state, "ask")
    asof = (
        None
        if state.asof is None
        else (
            "synthetic-session",
            *state.asof,
            None,
            state.asof[0],
            state.asof[0],
            "synthetic-clock",
        )
    )
    return {
        "bids": bids,
        "asks": asks,
        "retained_bids": bids,
        "retained_asks": asks,
        "mapped_bids": bids,
        "mapped_asks": asks,
        "revision": state.revision,
        "book_revision": state.revision if state.asof else None,
        "sequence": None
        if state.sequence is None
        else ("book", str(state.sequence), str(state.sequence), None),
        "cursor": state.cursor,
        "last_event": state.cursor,
        "asof": asof,
        "identity": None
        if state.asof is None
        else (
            "synthetic:spot:BTC-USD",
            "synthetic-v1",
            "synthetic-segment",
            0,
        ),
        "initialized": state.initialized,
        "synchronized": state.initialized,
        "quality.lifecycle": evidence.lifecycle,
        "quality.integrity": evidence.integrity,
        "quality.transport_alive": evidence.transport_alive,
        "quality.source_mode": evidence.source_mode,
        "quality.clock_id": evidence.clock_id,
        "quality.last_transport": evidence.last_transport,
        "quality.last_observation": evidence.last_observation,
        "quality.last_change": evidence.last_change,
        "quality.last_healthy": evidence.last_healthy,
        "quality.continuous": evidence.continuous,
        "quality.reasons": evidence.reasons,
        "quality.coverage": (
            2,
            len(bids),
            len(asks),
            bids[-1][0] if bids else None,
            asks[-1][0] if asks else None,
            False,
            (),
            None,
        ),
        "quality.constants": (
            True,
            None,
            True,
            True,
            False,
            "book",
            None,
            True,
            frozenset(),
            frozenset(),
        ),
        "book_quality": True,
        "eligible": state.initialized,
    }


def _lexical(levels: Iterable[Level]) -> tuple[tuple[str, str], ...]:
    return tuple((str(level.price), str(level.quantity)) for level in levels)


def _book_view(
    book: Book | None,
    quality: Quality,
    reducer: BookReducer,
    ordinal: int,
) -> dict[str, object]:
    coverage, capabilities = quality.coverage, quality.capabilities
    return {
        "bids": () if book is None else _lexical(book.bids),
        "asks": () if book is None else _lexical(book.asks),
        "book_revision": None if book is None else book.revision,
        "asof": None
        if book is None
        else (
            str(book.asof.session_id),
            book.asof.ingest_ordinal,
            book.asof.event_index,
            book.asof.exchange_event_wall_ns,
            book.asof.receive_wall_ns,
            book.asof.receive_mono_ns,
            book.asof.clock_id,
        ),
        "identity": None
        if book is None
        else (
            str(book.instrument_id),
            book.metadata_version,
            str(book.segment_id),
            book.connection_epoch,
        ),
        "quality.lifecycle": quality.lifecycle,
        "quality.integrity": quality.integrity,
        "quality.transport_alive": quality.transport_alive,
        "quality.source_mode": quality.source_mode,
        "quality.clock_id": quality.clock_id,
        "quality.last_transport": quality.last_transport_mono_ns,
        "quality.last_observation": quality.last_book_observation_mono_ns,
        "quality.last_change": quality.last_book_change_mono_ns,
        "quality.last_healthy": quality.last_healthy_observation_mono_ns,
        "quality.continuous": quality.continuous_since_ordinal,
        "quality.reasons": quality.reason_codes,
        "quality.coverage": (
            coverage.subscribed_depth,
            coverage.retained_bid_levels,
            coverage.retained_ask_levels,
            None if coverage.worst_bid is None else str(coverage.worst_bid),
            None if coverage.worst_ask is None else str(coverage.worst_ask),
            coverage.full_depth,
            coverage.source_aggregation,
            coverage.expected_cadence_ns,
        ),
        "quality.constants": (
            quality.capture_complete,
            quality.recorded_source_mode,
            capabilities.snapshot,
            capabilities.deltas,
            capabilities.trades,
            capabilities.sequence_scope,
            capabilities.checksum_scope,
            capabilities.exact_event_flow,
            capabilities.reference_prices,
            capabilities.asset_context,
        ),
        "book_quality": book is None or book.quality == quality,
        "eligible": book is not None
        and evaluate(
            book,
            reducer.instrument,
            "paper_fill",
            ClockReading("synthetic-clock", ordinal),
        ).eligible,
    }


def actual_view(reducer: BookReducer, ordinal: int) -> dict[str, object]:
    state = reducer._state()
    sequence = state.sequence
    return {
        **_book_view(state.book, state.quality, reducer, ordinal),
        "retained_bids": _lexical(state.bids),
        "retained_asks": _lexical(state.asks),
        # Do not go through _levels: its committed-map path returns cached tuples.
        "mapped_bids": _lexical(
            sorted(reducer._bids.values(), key=lambda level: level.price, reverse=True)
        ),
        "mapped_asks": _lexical(
            sorted(reducer._asks.values(), key=lambda level: level.price)
        ),
        "revision": state.revision,
        "sequence": None
        if sequence is None
        else (sequence.scope, sequence.first, sequence.last, sequence.previous),
        "cursor": state.last_order,
        "last_event": None if state.last_event is None else state.last_event.order_key,
        "initialized": state.initialized,
        "synchronized": state.synchronized,
    }


def compare(
    expected: dict[str, object],
    actual: dict[str, object],
    *,
    phase: str,
    prefix: str,
    trace: list[Trace],
) -> None:
    for field, value in expected.items():
        if actual[field] != value:
            raise Mismatch(phase, field, prefix, value, actual[field], trace)


def advance(
    reducer: BookReducer,
    before: model.State,
    action: str,
    ordinal: int,
    phase: str,
    prefix: str,
    trace: list[Trace],
) -> model.State:
    tx = model.transaction(before, action, ordinal)
    expected = model.step(before, tx)
    events = envelopes(reducer, tx, expected)
    actual = reducer.apply(events)
    observed = actual_view(reducer, ordinal)
    trace.append(Trace(phase, action, tx, expected, observed, actual.recovery))
    wanted = expected_view(expected.state)
    compare(wanted, observed, phase=phase, prefix=prefix, trace=trace)
    compare(
        {
            "recovery": None
            if expected.recovery is None
            else (expected.recovery, "request_snapshot"),
            "changed": expected.changed,
            "published": expected.published,
        },
        {
            "recovery": None
            if actual.recovery is None
            else (actual.recovery.reason, actual.recovery.action),
            "changed": actual.changed,
            "published": actual.book is not None,
        },
        phase=phase,
        prefix=prefix,
        trace=trace,
    )
    if expected.published:
        assert actual.book is not None
        published = _book_view(actual.book, actual.book.quality, reducer, ordinal)
        compare(
            {f"published.{field}": wanted[field] for field in published},
            {f"published.{field}": value for field, value in published.items()},
            phase=phase,
            prefix=prefix,
            trace=trace,
        )
    if expected.state.revision > before.revision:
        checksum = model.checksum(expected.state)
        checked = ChecksumInfo(
            "synthetic-lexical-v1",
            checksum,
            calculated=checksum,
            result="match",
        )
        compare(
            {
                "checksums": tuple(
                    (index, checked if index == len(tx.events) - 1 else None)
                    for index in range(len(tx.events))
                )
            },
            {
                "checksums": tuple(
                    (event.event_index, event.checksum) for event in actual.events
                )
            },
            phase=phase,
            prefix=prefix,
            trace=trace,
        )
    return expected.state


@dataclass(frozen=True)
class Counts:
    original: int
    restores: int
    continuation: int
    suffix: int


def check_history(
    word: str,
    *,
    truncate: bool,
    rebuild: bool = True,
    reducer_type: type[BookReducer] = BookReducer,
) -> Counts:
    reducer = owner(reducer_type, truncate=truncate)
    state = model.State(truncate)
    trace: list[Trace] = []
    actions = "s" + word
    cut = max(1, len(actions) // 2)
    for ordinal, action in enumerate(actions, 1):
        state = advance(
            reducer, state, action, ordinal, "original", word[: ordinal - 1], trace
        )
        if rebuild and ordinal == cut:
            restored = owner(reducer_type, truncate=truncate)
            # Cross the public wire/checkpoint boundary into a genuinely fresh owner.
            restored.restore(loads(dumps(reducer.checkpoint(), canonical=False)))
            compare(
                expected_view(state),
                actual_view(restored, ordinal),
                phase="restore",
                prefix=word[: ordinal - 1],
                trace=trace,
            )
            branch, branch_trace = state, list(trace)
            continuation = actions[cut:]
            for offset, token in enumerate(continuation + model.SUFFIX, cut + 1):
                phase = "continuation" if offset <= len(actions) else "suffix"
                prefix = (
                    word[: offset - 1]
                    if phase == "continuation"
                    else word + "|" + model.SUFFIX[: offset - len(actions)]
                )
                branch = advance(
                    restored, branch, token, offset, phase, prefix, branch_trace
                )
            # Advancing the restored owner cannot mutate its original cut's state.
            compare(
                expected_view(state),
                actual_view(reducer, ordinal),
                phase="ownership",
                prefix=word[: ordinal - 1],
                trace=branch_trace,
            )
    return Counts(
        len(actions),
        int(rebuild),
        len(actions) - cut if rebuild else 0,
        len(model.SUFFIX) if rebuild else 0,
    )


def minimize(
    word: str, failure: Mismatch, *, truncate: bool, reducer_type: type[BookReducer]
) -> str:
    """Deletion-1-minimal witness retaining the original mismatch phase/field."""
    changed = True
    while changed:
        changed = False
        for index in range(len(word)):
            candidate = word[:index] + word[index + 1 :]
            try:
                check_history(
                    candidate,
                    truncate=truncate,
                    rebuild=failure.phase != "original",
                    reducer_type=reducer_type,
                )
            except Mismatch as caught:
                if (caught.phase, caught.field) == (failure.phase, failure.field):
                    word, changed = candidate, True
                    break
    return word


class CommitEventsSeparately(BookReducer):
    """Real faulty transaction boundary: publish a prefix before validating its tail.

    Checksum evidence is tail-only. The q witness has distinct contiguous IDs and reaches the actual
    quantity validator on its tail, after the first native apply has committed.
    No expected state, comparison result, or published object is fabricated.
    """

    def apply(
        self, events: tuple[EventEnvelope, ...], *, synchronized: bool = True
    ) -> Reduction:
        if len(events) < 2:
            return super().apply(events, synchronized=synchronized)
        for event in events[:-1]:
            result = super().apply(
                (replace(event, checksum=None),), synchronized=synchronized
            )
            if result.recovery is not None:
                return result
        return super().apply(events[-1:], synchronized=synchronized)


class ReturnStaleBookOnLateRejection(BookReducer):
    """Invalidate normally, but return the preceding healthy publication."""

    def apply(
        self, events: tuple[EventEnvelope, ...], *, synchronized: bool = True
    ) -> Reduction:
        previous = self.book
        result = super().apply(events, synchronized=synchronized)
        if len(events) > 1 and result.recovery is not None:
            return replace(result, book=previous)
        return result


class LeakMapOnLateRejection(BookReducer):
    """Leak the valid prefix into the map, leaving cached/public levels untouched."""

    def apply(
        self, events: tuple[EventEnvelope, ...], *, synchronized: bool = True
    ) -> Reduction:
        result = super().apply(events, synchronized=synchronized)
        if len(events) > 1 and result.recovery is not None:
            payload = events[0].payload
            assert isinstance(payload, BookUpdate)
            change = payload.changes[0]
            assert change.side == "bid" and change.quantity_semantics == "absolute"
            self._bids[change.price] = Level(change.price, change.quantity)
        return result


@pytest.mark.parametrize(
    "truncate", [False, True], ids=["advisory-depth", "truncate-depth"]
)
def test_native_integer_ledger_histories(truncate: bool) -> None:
    for word in model.histories(deep=os.environ.get("PHASE3_DEEP") == "1"):
        try:
            check_history(word, truncate=truncate)
        except Mismatch as failure:
            witness = minimize(
                word, failure, truncate=truncate, reducer_type=BookReducer
            )
            try:
                check_history(
                    witness, truncate=truncate, rebuild=failure.phase != "original"
                )
            except Mismatch as reduced:
                raise AssertionError(
                    f"truncate={truncate}; deletion-1-minimal witness={witness!r}\n{reduced}"
                ) from reduced
            raise AssertionError(
                f"unreproduced witness={witness!r}\n{failure}"
            ) from failure


@pytest.mark.parametrize("truncate", [False, True])
def test_late_rejection_fault_has_minimal_witness_and_healthy_control(
    truncate: bool,
) -> None:
    word = "ahlqms"
    check_history(word, truncate=truncate)
    with pytest.raises(Mismatch) as caught:
        check_history(
            word, truncate=truncate, rebuild=False, reducer_type=CommitEventsSeparately
        )
    failure = caught.value
    assert (failure.phase, failure.field, failure.prefix) == (
        "original",
        "bids",
        "ahlq",
    )
    witness = minimize(
        failure.prefix, failure, truncate=truncate, reducer_type=CommitEventsSeparately
    )
    assert witness == "q"
    with pytest.raises(Mismatch) as minimal:
        check_history(
            witness,
            truncate=truncate,
            rebuild=False,
            reducer_type=CommitEventsSeparately,
        )
    assert minimal.value.field == "bids"
    assert minimal.value.expected != minimal.value.actual
    rejection = minimal.value.trace[-1]
    assert rejection.recovery is not None
    assert (rejection.recovery.reason, rejection.recovery.action) == (
        "quantity is off increment",
        "request_snapshot",
    )
    assert (rejection.phase, rejection.transaction.ordinal, rejection.action) == (
        "original",
        2,
        "q",
    )
    # Its only proper deletion succeeds; this is minimal relative to the fixed s root.
    check_history(
        "", truncate=truncate, rebuild=False, reducer_type=CommitEventsSeparately
    )
    check_history(witness + "hmsl", truncate=truncate)


@pytest.mark.parametrize("truncate", [False, True])
@pytest.mark.parametrize(
    "action,reason",
    [
        ("q", "quantity is off increment"),
        ("c", "checksum_mismatch"),
        ("n", "sequence_gap"),
    ],
)
@pytest.mark.parametrize(
    "reducer_type,field",
    [
        (ReturnStaleBookOnLateRejection, "published.quality.lifecycle"),
        (LeakMapOnLateRejection, "mapped_bids"),
    ],
)
def test_late_invalidation_publication_and_map_faults(
    truncate: bool,
    action: str,
    reason: str,
    reducer_type: type[BookReducer],
    field: str,
) -> None:
    check_history(action + "hmsl", truncate=truncate)
    # Healthy multi-event commits and the witness's only deletion remain valid.
    check_history("amhl", truncate=truncate, rebuild=False, reducer_type=reducer_type)
    check_history("", truncate=truncate, rebuild=False, reducer_type=reducer_type)
    with pytest.raises(Mismatch) as caught:
        check_history(
            action, truncate=truncate, rebuild=False, reducer_type=reducer_type
        )
    failure = caught.value
    assert (failure.phase, failure.field, failure.prefix) == ("original", field, action)
    rejection = failure.trace[-1]
    assert rejection.recovery is not None
    assert (rejection.recovery.reason, rejection.recovery.action) == (
        reason,
        "request_snapshot",
    )
    assert (rejection.transaction.ordinal, rejection.action) == (2, action)
    if reducer_type is ReturnStaleBookOnLateRejection:
        assert (failure.expected, failure.actual) == ("resynchronizing", "live")
        assert rejection.actual["eligible"] is False
    else:
        bids: tuple[tuple[str, str], ...] = (("99", "1.000"), ("98", "1.000"))
        if not truncate:
            bids += (("97", "1.000"),)
        assert failure.expected == bids
        assert failure.actual == (("99", "7"),) + bids[1:]
        assert rejection.actual["bids"] == rejection.actual["retained_bids"] == bids
