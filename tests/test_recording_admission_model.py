"""Bounded synthetic admission histories; charge policy is not an RSS claim."""

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
import os
import sys
import threading

import pytest

from src.workstation import recording
from src.workstation.events import Control, RawFrame
from src.workstation.recording import (
    Recorder,
    RecorderLimits,
    RecordingError,
    RecordingReader,
)
from tests.test_recording import fixture_message, fixture_stream, recorder_at


DEEP = os.environ.get("PHASE3_DEEP") == "1"
WAIT = 5


def _messages(count):
    specs = (fixture_stream("ledger-a"), fixture_stream("ledger-b"))
    messages = []
    for ordinal in range(1, count + 1):
        raw, event = fixture_message(specs[(ordinal - 1) % 2], ordinal)
        events = (event,) + tuple(
            replace(
                event,
                event_index=index,
                payload=Control("heartbeat", "synthetic", str(index)),
            )
            for index in range(1, 2 + ordinal % 3)
        )
        messages.append((raw, events))
    return specs, messages


def _actions(messages, count, trailing):
    # Receive order and callback order differ, without reversing either stream.
    result = [("raw", messages[0][0]), ("events", messages[0][1])]
    result += [("raw", messages[i][0]) for i in range(1, count)]
    order = list(range(2, count, 2)) + list(range(1, count, 2))
    result += [("events", messages[i][1]) for i in order]
    if trailing:
        result.append(("raw", messages[count][0]))
    return result


@dataclass
class Ledger:
    count_limit: int
    byte_limit: int
    pending: list = field(default_factory=list)
    accepted: list = field(default_factory=list)
    high_count: int = 0
    high_bytes: int = 0
    terminal: bool = False

    def offer(self, owner, action, charge):
        count = len(self.pending) + 1
        total = sum(item[2] for item in self.pending) + charge
        accepted = (
            not self.terminal and count <= self.count_limit and total <= self.byte_limit
        )
        try:
            getattr(owner, "append_" + action[0])(action[1])
        except RecordingError as exc:
            actual = False
            assert ("sink failed" if self.terminal else "capacity") in str(exc)
        else:
            actual = True
        assert actual == accepted, (
            "admission decision: uncompleted work must remain charged"
        )
        if accepted:
            item = (*action, charge)
            self.pending.append(item)
            self.accepted.append(item)
            self.high_count = max(self.high_count, count)
            self.high_bytes = max(self.high_bytes, total)
        else:
            self.terminal = True
        self.check(owner)

    def check(self, owner, *, done=False):
        health = owner.health
        assert (health.queue_count, health.queue_bytes) == (
            len(self.pending),
            sum(item[2] for item in self.pending),
        ), "outstanding queue/in-flight ledger"
        assert (health.high_water_count, health.high_water_bytes) == (
            self.high_count,
            self.high_bytes,
        )
        assert health.incomplete_reasons == (
            ("queue_overflow",) if self.terminal else ()
        )
        assert health.terminal_failure is self.terminal
        assert health.state == (
            "incomplete" if self.terminal else "finalized" if done else "recording"
        )
        assert owner.last_delivery_index == sum(
            kind == "events" for kind, _, _ in self.accepted
        )


class Dispatch:
    def __init__(self):
        self.start = threading.Event()
        self.entered = [threading.Event() for _ in range(32)]
        self.release = [threading.Event() for _ in range(32)]
        self.seen = []
        self.manifest = None

    def wrap(self, original, kind):
        def blocked(owner, value):
            index = len(self.seen)
            self.seen.append((kind, value.events if kind == "events" else value))
            self.entered[index].set()
            if not self.release[index].wait(WAIT):
                raise RuntimeError("admission test dispatch was not released")
            original(owner, value)

        return blocked

    def at(self, index, expected):
        assert self.entered[index].wait(WAIT), (
            "worker failed to reach controlled dispatch"
        )
        assert self.seen[index] == expected[:2], "FIFO dispatch changed an atomic offer"


@contextmanager
def _owner(root, monkeypatch, specs, limits, weights=None, mutant=False):
    gate = Dispatch()
    original_run, original_offer, original_size = (
        Recorder._run,
        Recorder._offer,
        recording._size,
    )
    with monkeypatch.context() as patch:

        def run(owner):
            # No producer can race the initial, entirely queued prefix.
            if not gate.start.wait(WAIT):
                owner.mark_incomplete("test_start_barrier_expired")
            original_run(owner)

        def uncharged(owner, kind, value, size):
            # The sole mutation is admission's effective bound: give back exactly
            # the in-flight reservation. Keep health accounting and storage real.
            with owner._condition:
                saved = owner.limits
                owner.limits = replace(
                    saved,
                    queue_count=saved.queue_count + owner._inflight_count,
                    queue_bytes=saved.queue_bytes + owner._inflight_bytes,
                )
                try:
                    return original_offer(owner, kind, value, size)
                finally:
                    owner.limits = saved

        patch.setattr(Recorder, "_run", run)
        patch.setattr(Recorder, "_write_raw", gate.wrap(Recorder._write_raw, "raw"))
        patch.setattr(
            Recorder, "_write_events", gate.wrap(Recorder._write_events, "events")
        )
        if mutant:
            patch.setattr(Recorder, "_offer", uncharged)
        owner = recorder_at(root, streams=specs, limits=limits)
        try:
            if weights is not None:
                # Independent unit inputs at the top-level charge seam. All
                # metadata, serialization, projection and durable writes are real.
                patch.setattr(
                    recording,
                    "_size",
                    lambda value: (
                        weights[id(value)]
                        if id(value) in weights
                        else original_size(value)
                    ),
                )
            yield owner, gate
        finally:
            gate.start.set()
            for release in gate.release:
                release.set()
            try:
                gate.manifest = asyncio.run(owner.finalize())
            finally:
                owner._thread.join(WAIT)
                assert not owner._thread.is_alive(), "recorder worker leaked"


def _recovered(owner, gate, ledger):
    assert gate.seen == [(kind, value) for kind, value, _ in ledger.accepted]
    ledger.pending.clear()
    ledger.check(owner, done=True)
    manifest = gate.manifest
    raws = sorted(
        (value for kind, value, _ in ledger.accepted if kind == "raw"),
        key=lambda raw: raw.ingest_ordinal,
    )
    batches = [value for kind, value, _ in ledger.accepted if kind == "events"]
    assert (manifest.raw_count, manifest.batch_count, manifest.event_count) == (
        len(raws),
        len(batches),
        sum(map(len, batches)),
    )
    assert manifest.complete is not ledger.terminal
    assert manifest.incomplete_reasons == owner.health.incomplete_reasons
    assert recording.recover_recordings(owner.root) == ()
    if ledger.terminal:
        with pytest.raises(RecordingError, match="capture incomplete: queue_overflow"):
            RecordingReader(owner.path)
    with RecordingReader(owner.path, allow_incomplete=ledger.terminal) as reader:
        assert reader.manifest == manifest
        assert list(reader.iter_raw()) == raws
        for position in range(1, len(batches) + 1):
            actual = list(reader.iter_batches(stop_delivery=position))
            assert [(batch.delivery_index, batch.events) for batch in actual] == list(
                enumerate(batches[:position], 1)
            )
        for raw in raws:
            assert reader.raw_frame(raw.stream_id, raw.ingest_ordinal) == raw
        for position, events in enumerate(batches, 1):
            for event in events:
                assert (
                    reader.resolve_delivery(event.ingest_ordinal, event.event_index)
                    == position
                )
    # Drain and recovery never erase a terminal fence or reopen a closed owner.
    with pytest.raises(RecordingError, match="closed"):
        owner.append_raw(raws[0])
    ledger.check(owner, done=True)


def _history(root, monkeypatch, profile, axis, offset, unit=False):
    count, trailing = 3 + profile // 2, bool(profile % 2)
    specs, messages = _messages(count + 2)
    actions = _actions(messages, count, trailing)
    recovery = [("raw", messages[-1][0]), ("events", messages[-1][1])]
    all_actions = actions + recovery
    if unit:
        charges = [3 + 2 * index for index in range(len(all_actions))]
        weights = {
            id(value): charge for (_, value), charge in zip(all_actions, charges)
        }
    else:
        charges = [recording._size(value) for _, value in all_actions]
        weights = None
        # Expose actual top-level measurements and representation-independent
        # lower bounds; the separate unit seam does not reuse this calculation.
        for (_, value), charge in zip(all_actions, charges):
            lower = (
                len(value.payload)
                if isinstance(value, RawFrame)
                else sum(sys.getsizeof(event) for event in value)
            )
            assert charge >= sys.getsizeof(value) + lower
    boundary = len(actions) if axis == "count" else sum(charges[: len(actions)])
    limits = RecorderLimits(
        queue_count=boundary + offset if axis == "count" else 32,
        queue_bytes=boundary + offset if axis == "bytes" else 1024 * 1024,
        finalize_timeout=WAIT,
    )
    ledger = Ledger(limits.queue_count, limits.queue_bytes)
    with _owner(root, monkeypatch, specs, limits, weights) as (owner, gate):
        ledger.check(owner)
        for index in range(2):
            ledger.offer(owner, actions[index], charges[index])
        gate.start.set()
        gate.at(0, ledger.pending[0])
        ledger.check(owner)  # queued -> in flight does not free either resource.
        for action, charge in zip(actions[2:], charges[2 : len(actions)]):
            ledger.offer(owner, action, charge)
        assert ledger.terminal is (offset == -1)
        if ledger.terminal:
            for action, charge in zip(recovery, charges[-2:]):
                ledger.offer(owner, action, charge)
        dispatch = 0
        while len(ledger.pending) > 1:
            gate.release[dispatch].set()
            dispatch += 1
            gate.at(dispatch, ledger.pending[1])
            ledger.pending.pop(0)
            ledger.check(owner)
        # Completion releases space. Healthy owners admit a fresh complete
        # message; terminal owners still reject it even with that space freed.
        for action, charge in zip(recovery, charges[-2:]):
            ledger.offer(owner, action, charge)
        while len(ledger.pending) > 1:
            gate.release[dispatch].set()
            dispatch += 1
            gate.at(dispatch, ledger.pending[1])
            ledger.pending.pop(0)
            ledger.check(owner)
    _recovered(owner, gate, ledger)


@pytest.mark.parametrize("profile", range(6 if DEEP else 2))
@pytest.mark.parametrize("axis", ["count", "bytes"])
@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_observed_charge_adjacent_capacity_histories(
    tmp_path, monkeypatch, profile, axis, offset
):
    _history(tmp_path, monkeypatch, profile, axis, offset)


@pytest.mark.parametrize("axis", ["count", "bytes"])
@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_independent_unit_charge_ledger(tmp_path, monkeypatch, axis, offset):
    _history(tmp_path, monkeypatch, 0, axis, offset, unit=True)


@pytest.mark.parametrize("axis", ["count", "bytes"])
def test_minimal_inflight_omission_witness_and_controls(tmp_path, monkeypatch, axis):
    specs, messages = _messages(2)
    actions = [("raw", raw) for raw, _ in messages]
    weights = {id(value): 1 for _, value in actions}

    def witness(name, *, mutant, capacity, offers, first=0):
        limits = RecorderLimits(
            queue_count=capacity if axis == "count" else 8,
            queue_bytes=capacity if axis == "bytes" else 8,
            finalize_timeout=WAIT,
        )
        ledger = Ledger(limits.queue_count, limits.queue_bytes)
        with _owner(tmp_path / name, monkeypatch, specs, limits, weights, mutant) as (
            owner,
            gate,
        ):
            ledger.offer(owner, actions[first], 1)
            gate.start.set()
            gate.at(0, ledger.pending[0])
            ledger.check(owner)
            if offers == 2:
                ledger.offer(owner, actions[1], 1)
        _recovered(owner, gate, ledger)

    # Two raw offers are deletion-1-minimal: one in flight, one over capacity.
    # The negative is an incorrect public append result, not an internal counter.
    with pytest.raises(AssertionError, match="admission decision"):
        witness("mutant", mutant=True, capacity=1, offers=2)
    witness("real-refusal", mutant=False, capacity=1, offers=2)
    witness("delete-second-offer", mutant=True, capacity=1, offers=1)
    witness("delete-first-offer", mutant=True, capacity=1, offers=1, first=1)
    witness("roomy-positive", mutant=True, capacity=2, offers=2)
