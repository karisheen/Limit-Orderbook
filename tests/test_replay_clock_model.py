"""Bounded exhaustive model check of ReplayClock transitions.

Every trace of length DEPTH over ALPHABET (reset, or an event/command reading of
one of two clocks at a tied, regressing or zero monotonic time) is replayed on a
real ReplayClock and compared at every prefix with a declarative model of the
steps since the last reset. This covers the explicit finite domain only.
"""

from itertools import product
from typing import NamedTuple

from src.workstation.events import Control, synthetic_envelope
from src.workstation.instruments import synthetic_instrument
from src.workstation.quality import ClockReading
from src.workstation.replay import ReplayClock

CLOCKS = ("venue-a", "venue-b")
MONOS = (0, 4, 7)
EVENT, COMMAND, RESET = "event", "command", "reset"
ALPHABET = (RESET, *product((EVENT, COMMAND), CLOCKS, MONOS))
DEPTH = 4
# Above every mono in MONOS, so a probe delay of zero can only mean "no frontier".
PROBE_MONO = 100


def wall(position, mono):
    # Distinct per step and regressing with position: the latest wall must win.
    return 1_000 * (DEPTH - position) + mono


class Expected(NamedTuple):
    virtual_mono_ns: int
    reading: ClockReading | None
    source_reading: ClockReading | None
    discontinuities: int
    frontiers: tuple[int | None, ...]


def expected(segment):
    """Declarative state after `segment`, the readings since the last reset."""
    frontiers = tuple(
        max((mono for _, seen, mono, _ in segment if seen == clock), default=None)
        for clock in CLOCKS
    )
    firsts = tuple(
        next((mono for _, seen, mono, _ in segment if seen == clock), None)
        for clock in CLOCKS
    )
    reading = None
    if segment:
        kind, clock, mono, observed_wall = segment[-1]
        peak = frontiers[CLOCKS.index(clock)]
        reading = ClockReading(
            clock, peak, observed_wall if kind == COMMAND and mono == peak else None
        )
    return Expected(
        sum(peak - first for peak, first in zip(frontiers, firsts) if peak is not None),
        reading,
        next(
            (
                ClockReading(clock, mono, observed_wall)
                for kind, clock, mono, observed_wall in reversed(segment)
                if kind == EVENT
            ),
            None,
        ),
        sum(left[1] != right[1] for left, right in zip(segment, segment[1:])),
        frontiers,
    )


def test_replay_clock_matches_declarative_model_on_bounded_exhaustive_traces():
    instrument = synthetic_instrument()

    def envelope(clock, mono, receive_wall):
        return synthetic_envelope(
            instrument,
            Control("heartbeat"),
            clock_id=clock,
            mono_ns=mono,
            receive_wall_ns=receive_wall,
        )

    cells = tuple(product(CLOCKS, MONOS, range(DEPTH)))
    events = {
        (clock, mono, position): envelope(clock, mono, wall(position, mono))
        for clock, mono, position in cells
    }
    commands = {
        (clock, mono, position): ClockReading(clock, mono, wall(position, mono))
        for clock, mono, position in cells
    }
    probes = tuple(envelope(clock, PROBE_MONO, 0) for clock in CLOCKS)

    def observe(clock):
        delays = tuple(clock.delay_ns(probe) for probe in probes)
        return Expected(
            clock.virtual_mono_ns,
            clock.reading,
            clock.source_reading,
            clock.discontinuities,
            tuple(None if delay == 0 else PROBE_MONO - delay for delay in delays),
        )

    fresh, empty = ReplayClock(), expected(())
    assert observe(fresh) == empty
    hash_by_state = {empty: fresh.state_hash}
    state_by_hash = {fresh.state_hash: empty}

    for trace in product(ALPHABET, repeat=DEPTH):
        clock = ReplayClock()
        segment, state = (), empty
        for position, step in enumerate(trace):
            if step == RESET:
                clock.reset()
                segment, after = (), empty
            else:
                kind, clock_id, mono = step
                segment += ((kind, clock_id, mono, wall(position, mono)),)
                after = expected(segment)
                index = CLOCKS.index(clock_id)
                previous = state.frontiers[index]
                delta = 0 if previous is None else after.frontiers[index] - previous
                if kind == EVENT:
                    event = events[clock_id, mono, position]
                    assert clock.delay_ns(event) == delta, (trace, position)
                    assert clock.advance(event) == delta, (trace, position)
                else:
                    reading = commands[clock_id, mono, position]
                    assert clock.observe_frontier(reading) == delta, (trace, position)
            state = after
            assert observe(clock) == state, (trace, position)
        state_hash = clock.state_hash
        assert hash_by_state.setdefault(state, state_hash) == state_hash, trace
        assert state_by_hash.setdefault(state_hash, state) == state, trace
