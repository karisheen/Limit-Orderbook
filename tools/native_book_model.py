"""Bounded synthetic native-book oracle: integer quantities, lexical tokens, full sort.

No production imports or Decimal arithmetic. Prices are integral 95..105, quantities
use four decimal places internally, with a 0.001 lot. Lexical scale is independent
of numeric identity. Depth is two, either advisory or transaction-end truncation.
This is sequential conformance, not provider, concurrency, or crash evidence.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import product
from random import Random

ALPHABET = "salmxdgqcnh"
SUFFIX = "hmxsl"
DIRECTED = ("mlmx", "qhmsl", "chmsl", "nhmsl", "gdhsl", "ddal", "xmxm", "lalm")
UNIT = 10_000


def units(token: str) -> int:
    negative = token.startswith("-")
    whole, _, fraction = token.lstrip("-").partition(".")
    assert len(fraction) <= 4, token
    result = int(whole) * UNIT + int(fraction.ljust(4, "0"))
    return -result if negative else result


def places(token: str) -> int:
    return len(token.partition(".")[2])


def spelling(value: int, scale: int) -> str:
    sign = "-" if value < 0 else ""
    whole, fraction = divmod(abs(value), UNIT)
    return sign + str(whole) + ("." + f"{fraction:04d}"[:scale] if scale else "")


@dataclass(frozen=True, slots=True)
class Change:
    side: str
    price: str
    quantity: str
    incremental: bool = False


@dataclass(frozen=True, slots=True)
class Event:
    kind: str
    changes: tuple[Change, ...]
    sequence: int


@dataclass(frozen=True, slots=True)
class Transaction:
    ordinal: int
    events: tuple[Event, ...]
    bad_checksum: bool = False


@dataclass(frozen=True, slots=True)
class Level:
    side: str
    price: str
    quantity: str


@dataclass(frozen=True, slots=True)
class Evidence:
    lifecycle: str = "waiting_snapshot"
    integrity: str = "unknown"
    transport_alive: bool = False
    source_mode: str = "ws_snapshot"
    clock_id: str = "unset"
    last_transport: int | None = None
    last_observation: int | None = None
    last_change: int | None = None
    last_healthy: int | None = None
    continuous: int | None = None
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class State:
    truncate: bool
    levels: tuple[Level, ...] = ()
    revision: int = 0
    sequence: int | None = None
    cursor: tuple[int, int] | None = None
    asof: tuple[int, int] | None = None
    initialized: bool = False
    evidence: Evidence = Evidence()


@dataclass(frozen=True, slots=True)
class Outcome:
    state: State
    recovery: str | None = None
    changed: bool = False
    published: bool = False


def transaction(state: State, action: str, ordinal: int) -> Transaction:
    """Input generation depends only on the oracle's committed sequence cursor."""
    sequence = (state.sequence or 0) + 1
    bid = Change("bid", "99", "7")
    events: tuple[Event, ...]
    if action == "s":
        changes = tuple(
            Change(side, str(price), "1.000")
            for side, prices in (("bid", (99, 98, 97)), ("ask", (101, 102, 103)))
            for price in prices
        )
        events = (Event("snapshot", changes, sequence),)
    elif action == "a":
        events = (Event("delta", (bid, Change("bid", "99.00", "2.00")), sequence),)
    elif action == "l":
        events = (Event("delta", (Change("bid", "99.000", "1.0000"),), sequence),)
    elif action == "m":
        events = (
            Event(
                "delta", (Change("bid", "98", "3"), Change("ask", "102", "2")), sequence
            ),
            Event(
                "delta",
                (
                    Change("bid", "98.00", "1.00", True),
                    Change("bid", "98.000", "-2.000", True),
                ),
                sequence,
            ),
            Event(
                "delta",
                (Change("bid", "97", "1", True), Change("ask", "103", "0")),
                sequence + 1,
            ),
        )
    elif action == "x":
        events = (
            Event(
                "delta",
                (
                    Change("bid", "99", "0"),
                    Change("bid", "98", "0"),
                    Change("ask", "101", "0"),
                    Change("bid", "100", "1"),
                    Change("ask", "102", "1"),
                    Change("bid", "96", "4"),
                    Change("ask", "104", "4"),
                    Change("bid", "95", "0", True),
                ),
                sequence,
            ),
        )
    elif action in "qcn":
        late = (
            Change("ask", "101", "0.0001")
            if action == "q"
            else Change("ask", "102", "4")
        )
        events = (
            Event("delta", (bid,), sequence),
            Event("delta", (late,), sequence + (2 if action == "n" else 1)),
        )
    elif action == "d":
        events = (Event("delta", (bid,), sequence - 1),)
    elif action == "g":
        events = (Event("gap", (), sequence),)
    elif action == "h":
        events = (Event("heartbeat", (), sequence),)
    else:
        raise ValueError(action)
    return Transaction(ordinal, events, action == "c")


def ordered(levels: list[Level], truncate: bool) -> tuple[Level, ...]:
    sides = []
    for side in ("bid", "ask"):
        result = sorted(
            (level for level in levels if level.side == side),
            key=lambda level: units(level.price),
            reverse=side == "bid",
        )
        sides.extend(result[:2] if truncate else result)
    return tuple(sides)


def lexical(state: State, side: str) -> tuple[tuple[str, str], ...]:
    return tuple(
        (level.price, level.quantity) for level in state.levels if level.side == side
    )


def checksum(state: State) -> str:
    """Synthetic checksum protocol deliberately includes every lexical token."""
    return ";".join(
        level.side + ":" + level.price + ":" + level.quantity for level in state.levels
    )


def step(before: State, tx: Transaction) -> Outcome:
    cursor = tx.ordinal, len(tx.events) - 1
    candidate = list(before.levels)
    sequence = before.sequence
    initialized = before.initialized
    book_events = False
    snapshot = False
    heartbeat = False
    previous_in_transaction: int | None = None

    def reject(reason: str) -> Outcome:
        evidence = replace(
            before.evidence,
            lifecycle="resynchronizing",
            integrity="invalid",
            continuous=None,
            reasons=(reason,),
        )
        return Outcome(
            replace(before, cursor=cursor, initialized=False, evidence=evidence),
            reason,
            published=before.asof is not None,
        )

    for event in tx.events:
        if event.kind == "gap":
            return reject("synthetic_loss")
        # Equal sequence IDs share one transaction; old IDs in a new one do not.
        if event.sequence != previous_in_transaction and event.kind != "snapshot":
            if sequence is not None and event.sequence <= sequence:
                continue
            if sequence is not None and event.sequence != sequence + 1:
                return reject("sequence_gap")
        previous_in_transaction = sequence = event.sequence
        if event.kind == "heartbeat":
            heartbeat = True
            continue
        book_events = True
        if event.kind == "snapshot":
            candidate = []
            initialized = snapshot = True
        elif not initialized:
            return reject("snapshot_required")
        for change in event.changes:
            quantity = units(change.quantity)
            if quantity % 10:
                return reject("quantity is off increment")
            matching = [
                level
                for level in candidate
                if level.side == change.side
                and units(level.price) == units(change.price)
            ]
            scale = places(change.quantity)
            if change.incremental and matching:
                quantity += units(matching[0].quantity)
                scale = max(scale, places(matching[0].quantity))
            if quantity < 0:
                return reject("invalid decimal sign")
            candidate = [level for level in candidate if level not in matching]
            if quantity:
                candidate.append(
                    Level(change.side, change.price, spelling(quantity, scale))
                )
    levels = ordered(candidate, before.truncate)
    if book_events and tx.bad_checksum:
        return reject("checksum_mismatch")
    evidence = replace(
        before.evidence,
        transport_alive=True,
        source_mode="ws_delta",
        clock_id="synthetic-clock",
        last_transport=tx.ordinal,
    )
    if not book_events:
        if heartbeat and before.initialized:
            evidence = replace(evidence, last_healthy=tx.ordinal)
        return Outcome(
            replace(before, sequence=sequence, cursor=cursor, evidence=evidence),
            published=before.initialized,
        )

    def economics(items: tuple[Level, ...]) -> tuple[tuple[str, int, int], ...]:
        return tuple(
            (level.side, units(level.price), units(level.quantity)) for level in items
        )

    changed = economics(levels) != economics(before.levels)
    evidence = replace(
        evidence,
        lifecycle="live",
        integrity="valid",
        last_observation=tx.ordinal,
        last_change=tx.ordinal if changed else evidence.last_change,
        last_healthy=tx.ordinal,
        continuous=tx.ordinal
        if snapshot or evidence.continuous is None
        else evidence.continuous,
        reasons=(),
    )
    state = State(
        before.truncate,
        levels,
        before.revision + 1,
        sequence,
        cursor,
        cursor,
        True,
        evidence,
    )
    return Outcome(state, changed=changed, published=True)


def histories(deep: bool = False) -> tuple[str, ...]:
    """Fast: 149 words/profile; deep adds 1,331 triples and 32 length-24 words.

    Each word has a separate initial snapshot. Both depth profiles run exactly the
    same words. Random seeds and the fast cases are unchanged in the deep profile.
    """
    short = tuple(
        "".join(word)
        for length in range(3)
        for word in product(ALPHABET, repeat=length)
    )
    random = Random(42)
    longer = tuple(
        "".join(random.choice(ALPHABET) for _ in range(12)) for _ in range(8)
    )
    fast = short + DIRECTED + longer
    if not deep:
        return fast
    triples = tuple("".join(word) for word in product(ALPHABET, repeat=3))
    longer_deep = tuple(
        "".join(random.choice(ALPHABET) for _ in range(24)) for _ in range(32)
    )
    return fast + triples + longer_deep
