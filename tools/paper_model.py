"""Independent integer-only machine for the synthetic Paper spot alphabet."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass

ALPHABET = "12xgtbB"
MODES = ("implicit", "empty", "explicit")
DELAYS = (0, 2)
START_CENTS = 40602
_LEVELS = {"1": (100, 1), "2": (100, 2), "x": (101, 2)}


@dataclass(frozen=True, slots=True)
class State:
    delay: int
    cash: int = START_CENTS
    units: int = 0
    visible: str = ""
    queued: tuple[tuple[int, str], ...] = ()
    reserved_100: int = 0
    reserved_101: int = 0


@dataclass(frozen=True, slots=True)
class Order:
    delivery: int
    requested: int
    filled: int
    price: int = 0
    origin: int = 0
    revision: int = 0
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Expected:
    delivery: int
    state: State
    orders: tuple[Order, ...]
    origin: int
    revision: int
    pending: tuple[tuple[int, int, int], ...]


def initial(mode: str, delay: int) -> State:
    if mode not in MODES or delay not in DELAYS:
        raise ValueError((mode, delay))
    if mode != "explicit":
        return State(delay)
    return (
        State(delay, visible="2") if not delay else State(delay, queued=((delay, "2"),))
    )


def step(state: State, action: str) -> State:
    if len(action) != 1 or action not in ALPHABET:
        raise ValueError(action)
    cash, units, visible = state.cash, state.units, state.visible
    r100, r101 = state.reserved_100, state.reserved_101
    if action in "bB":
        if not visible:
            return state
        price, size = _LEVELS[visible]
        reserved = r100 if price == 100 else r101
        filled = min(1 if action == "b" else 2, size - reserved, cash // (101 * price))
        if not filled:
            return state
        return State(
            state.delay,
            cash - filled * 101 * price,
            units + filled,
            visible,
            state.queued,
            r100 + (filled if price == 100 else 0),
            r101 + (filled if price == 101 else 0),
        )
    if action == "g":
        return State(state.delay, cash, units, "", (), r100, r101)
    if action == "t" and not state.queued:
        return state
    queued = tuple((left - 1, token) for left, token in state.queued)
    if action in _LEVELS:
        queued += ((state.delay, action),)
    for left, token in queued:
        if left == 0:
            visible = token
            price, size = _LEVELS[token]
            if price == 100:
                r100 = min(r100, size)  # 101 is outside this depth-one coverage.
            else:
                r100, r101 = 0, min(r101, size)  # Missing 100 is covered.
    return State(
        state.delay,
        cash,
        units,
        visible,
        tuple(item for item in queued if item[0]),
        r100,
        r101,
    )


def _safe(before: State, action: str, after: State) -> None:
    """Check edges with one-lot feasibility, separately from bulk fill arithmetic."""
    assert after.delay == before.delay and after.delay in DELAYS, "latency"
    assert 0 <= after.cash <= START_CENTS and 0 <= after.units <= 4, "funds"
    expensive, remainder = divmod(START_CENTS - after.cash - 10100 * after.units, 101)
    assert remainder == 0 and 0 <= expensive <= after.units, "conservation with fees"
    assert not after.visible or after.visible in _LEVELS, "visible evidence"
    assert 0 <= after.reserved_100 <= 2 and 0 <= after.reserved_101 <= 2, "capacity"
    assert after.reserved_100 + after.reserved_101 <= after.units, "phantom reserves"
    if after.visible:
        price, size = _LEVELS[after.visible]
        reserved = after.reserved_100 if price == 100 else after.reserved_101
        assert reserved <= size, "clipping"
    last = 0
    for left, token in after.queued:
        assert last < left <= after.delay and token in _LEVELS, "bounded schedule"
        last = left
    if action in "bB":
        assert (after.visible, after.queued) == (before.visible, before.queued), (
            "order evidence"
        )
        cash, filled = before.cash, 0
        price, size = _LEVELS.get(before.visible, (0, 0))
        reserved = before.reserved_100 if price == 100 else before.reserved_101
        for _ in range(1 if action == "b" else 2):
            if filled >= size - reserved or cash < 101 * price:
                break
            cash -= 101 * price
            filled += 1
        assert (after.cash, after.units) == (cash, before.units + filled), (
            "maximal feasible fill"
        )
        assert after.reserved_100 == (
            before.reserved_100 + (filled if price == 100 else 0)
        ), "100 consumption"
        assert after.reserved_101 == (
            before.reserved_101 + (filled if price == 101 else 0)
        ), "101 consumption"
        return
    assert (after.cash, after.units) == (before.cash, before.units), "no phantom fills"
    if action == "g":
        assert not after.visible and not after.queued, "loss before maturity"
        assert (after.reserved_100, after.reserved_101) == (
            before.reserved_100,
            before.reserved_101,
        ), "loss retains reservations"
        return
    due = [token for left, token in before.queued if left == 1]
    pending = tuple((left - 1, token) for left, token in before.queued if left > 1)
    if action in _LEVELS:
        if before.delay:
            pending += ((before.delay, action),)
        else:
            due.append(action)
    visible, r100, r101 = before.visible, before.reserved_100, before.reserved_101
    for visible in due:
        if visible == "x":
            r100 = 0
        elif visible == "1":
            r100 = min(r100, 1)
    assert (after.visible, after.queued) == (visible, pending), "scheduled availability"
    assert (after.reserved_100, after.reserved_101) == (r100, r101), (
        "covered versus hidden reservations"
    )


def reachable(delay: int) -> dict[State, tuple[str, str]]:
    """Close all labelled edges by multi-source BFS; retain shortest witnesses."""
    witnesses: dict[State, tuple[str, str]] = {}
    for mode in MODES:
        witnesses.setdefault(initial(mode, delay), (mode, ""))
    frontier = deque(witnesses)
    while frontier:
        before = frontier.popleft()
        mode, prefix = witnesses[before]
        for action in ALPHABET:
            after = step(before, action)
            try:
                _safe(before, action, after)
            except AssertionError as failure:
                raise AssertionError(
                    f"mode={mode} delay={delay} word={prefix + action!r}: {failure}"
                ) from failure
            if after not in witnesses:
                witnesses[after] = (mode, prefix + action)
                frontier.append(after)
    return witnesses


def expectations(mode: str, delay: int, word: str) -> Iterator[Expected]:
    """Expand finite states with immutable order history and scheduled provenance."""
    state, delivery, revision = initial(mode, delay), 2, 1
    orders: tuple[Order, ...] = ()
    scheduled: deque[tuple[int, int, int]] = deque()
    origin = visible_revision = 0
    if mode == "explicit":
        if delay:
            scheduled.append((delivery + delay, 1, 1))
        else:
            origin = visible_revision = 1
    yield Expected(delivery, state, orders, origin, visible_revision, tuple(scheduled))
    for action in word:
        before = state
        state = step(before, action)
        if action in "bB":
            requested = 1 if action == "b" else 2
            filled = state.units - before.units
            reasons: tuple[str, ...] = ()
            if filled < requested:
                if not before.visible:
                    reasons = ("instrument_not_observed",)
                else:
                    price, size = _LEVELS[before.visible]
                    reserved = (
                        before.reserved_100 if price == 100 else before.reserved_101
                    )
                    unreserved = size - reserved
                    if not filled:
                        reasons = (
                            "no_unreserved_depth"
                            if not unreserved
                            else "insufficient_cash",
                        )
                    else:
                        if before.cash < 101 * price * min(requested, unreserved):
                            reasons = ("insufficient_cash",)
                        reasons += ("known_depth_exhausted",)
                reasons += ("ioc_remainder_cancelled",)
            orders += (
                Order(
                    delivery,
                    requested,
                    filled,
                    _LEVELS[before.visible][0] if filled else 0,
                    origin if filled else 0,
                    visible_revision if filled else 0,
                    reasons,
                ),
            )
        else:
            delivery += 1
            if action == "g":
                scheduled.clear()
                origin = visible_revision = 0
            elif action in _LEVELS:
                revision += 1
                scheduled.append((delivery + delay, delivery, revision))
            while scheduled and scheduled[0][0] <= delivery:
                _, origin, visible_revision = scheduled.popleft()
        yield Expected(
            delivery, state, orders, origin, visible_revision, tuple(scheduled)
        )
