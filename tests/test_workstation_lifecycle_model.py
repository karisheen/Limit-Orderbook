"""Bounded real live-owner schedules; no network or presentation coalescing.

Fast: eight schedules (width 1/3, success/failure, stop/close), plus one
shield-only negative and its successful control. Deep: 32 schedules (width
1/2/3/5, two/four cancellations), plus the same two controls. Each schedule
checks queued, detached-lock-wait, executing, cancellation, joined and recovered
prefixes. This is not exhaustive asyncio scheduling or a durability claim.
"""

import asyncio
import os
import threading
from dataclasses import dataclass, field
from itertools import product

import pytest

from src.workstation import runtime as runtime_module
from test_workstation_api_runtime import (
    drain_fixture_session,
    live_runtime,
    live_trade_events,
    ready_fixture_session,
    wait_fixture_gate,
)


DEEP = os.environ.get("PHASE3_DEEP") == "1"
SCHEDULES = tuple(
    product(
        (1, 2, 3, 5) if DEEP else (1, 3),
        (2, 4) if DEEP else (2,),
        (False, True),
        ("stop", "close"),
    )
)


@dataclass
class Ledger:
    offered: list[int] = field(default_factory=list)
    queued: list[int] = field(default_factory=list)
    detached: list[int] = field(default_factory=list)
    worker: list[int] = field(default_factory=list)
    released: list[int] = field(default_factory=list)
    applied: list[int] = field(default_factory=list)
    rejected: list[int] = field(default_factory=list)
    abandoned: list[int] = field(default_factory=list)
    processed: int = 0
    charges: dict[int, int] = field(default_factory=dict)

    def offer(self, events, *, reject=False):
        ordinal = events[0].ingest_ordinal
        self.offered.append(ordinal)
        self.charges[ordinal] = len(repr(events))
        (self.rejected if reject else self.queued).append(ordinal)

    def check(self, session, baseline, evidence, phase, waiter=None):
        admitted, processed, delivery = baseline
        reserved = self.queued + self.detached + self.worker
        actual = {
            "waiter_done": waiter.done() if waiter is not None else False,
            "queued": [item[0][0].ingest_ordinal for item in session.live_queue._queue],
            "detached_waiting": session.live_inflight if not session.active_work else 0,
            "worker_inflight": session.live_inflight if session.active_work else 0,
            "active_work": session.active_work,
            "reserved_bytes": session.live_bytes,
            "reserved_count": sum(session.live_counts.values()),
            "admitted": session.live_admitted - admitted,
            "processed": session.live_processed - processed,
            "released": evidence,
            "history": [
                batch.events[0].ingest_ordinal
                for batch in session.history
                if batch.delivery_index > delivery
            ],
            "delivery": session.delivery - delivery,
        }
        expected = {
            "waiter_done": False,
            "queued": self.queued,
            "detached_waiting": len(self.detached),
            "worker_inflight": len(self.worker),
            "active_work": int(bool(self.worker)),
            "reserved_bytes": sum(self.charges[item] for item in reserved),
            "reserved_count": len(reserved),
            "admitted": len(self.offered) - len(self.rejected),
            "processed": self.processed,
            "released": self.released,
            "history": self.applied,
            "delivery": len(self.applied),
        }
        for name, wanted in expected.items():
            assert actual[name] == wanted, (
                f"{phase}: {name}: {actual[name]!r} != {wanted!r}"
            )
        accounted = reserved + self.released + self.rejected + self.abandoned
        assert len(set(accounted)) == len(accounted)
        assert sorted(accounted) == sorted(self.offered)


async def cancellation_cut(task):
    """FIFO callback barriers let the cancelled waiter run; no time-based polling."""
    task.cancel()
    for _ in range(2):
        reached = asyncio.Event()
        asyncio.get_running_loop().call_soon(reached.set)
        await reached.wait()


async def lifecycle(
    tmp_path,
    monkeypatch,
    width,
    repeats,
    failure,
    stop,
    *,
    mutant=False,
    worker_only=False,
):
    runtime, registry, instrument = live_runtime(tmp_path)
    release = threading.Event()
    entered = asyncio.Event()
    detached = asyncio.Event()
    closed_worker = threading.Event()
    loop = asyncio.get_running_loop()
    session = None
    closing = None
    lock_held = False
    owned = []
    released: list[int] = []
    worker_exits = []
    drain_owner = None
    original_join = runtime_module.join_owned
    error = RuntimeError("authored lifecycle worker failure")

    async def observed_join(future):
        owned.append(future)
        if mutant and drain_owner is not None and future is drain_owner:
            return await asyncio.shield(future)
        return await original_join(future)

    try:
        session = await ready_fixture_session(runtime, registry, instrument)
        baseline = (session.live_admitted, session.live_processed, session.delivery)
        ledger = Ledger()
        apply_batch = session._apply_live_batch
        take_batch = session._take_live_batch
        release_batch = session._release_live_batch
        close_worker = session._close_worker

        def take(first, limit=128):
            nonlocal drain_owner
            batch = take_batch(first, limit)
            drain_owner = asyncio.current_task()
            detached.set()
            return batch

        def apply(batch, bootstrap=False):
            ordinals = tuple(item[0][0].ingest_ordinal for item in batch)
            loop.call_soon_threadsafe(entered.set)
            try:
                if not release.wait(5):
                    raise AssertionError("worker release gate timed out")
                if failure:
                    raise error
                return apply_batch(batch, bootstrap)
            finally:
                worker_exits.append(ordinals)

        def relinquish(batch):
            released.extend(item[0][0].ingest_ordinal for item in batch)
            release_batch(batch)

        def close():
            # The real cleanup must not run until the gated analytical worker exits.
            assert worker_exits, "close: worker still owns observer state"
            close_worker()
            closed_worker.set()

        monkeypatch.setattr(session, "_take_live_batch", take)
        monkeypatch.setattr(session, "_apply_live_batch", apply)
        monkeypatch.setattr(session, "_release_live_batch", relinquish)
        monkeypatch.setattr(session, "_close_worker", close)
        monkeypatch.setattr(runtime_module, "join_owned", observed_join)
        clock = session.live_clock.reading.mono_ns

        def offer(ordinal, *, reject=False):
            assert session is not None
            events = live_trade_events(session, instrument, ordinal, clock + ordinal)
            ledger.offer(events, reject=reject)
            session.offer(events, ())

        ledger.check(session, baseline, released, "empty")
        for ordinal in range(100, 100 + width):
            offer(ordinal)
            ledger.check(session, baseline, released, f"offer-{ordinal}")
        await session.lock.acquire()
        lock_held = True
        session.live_task = asyncio.create_task(session.consume_live())
        await wait_fixture_gate(
            detached, owner=session.live_task, detail="detached batch"
        )
        ledger.detached, ledger.queued = ledger.queued, []
        ledger.check(session, baseline, released, "detached", session.live_task)
        if not worker_only:
            for index in range(repeats):
                await cancellation_cut(session.live_task)
                ledger.check(
                    session,
                    baseline,
                    released,
                    f"detached/cancel-{index + 1}",
                    session.live_task,
                )
        session.lock.release()
        lock_held = False
        await wait_fixture_gate(
            entered, owner=session.live_task, detail="executor entry"
        )
        ledger.worker, ledger.detached = ledger.detached, []
        ledger.check(session, baseline, released, "worker", session.live_task)
        if not worker_only:
            offer(200)
            ledger.check(
                session, baseline, released, "queued-behind-worker", session.live_task
            )
        for index in range(repeats):
            await cancellation_cut(session.live_task)
            ledger.check(
                session,
                baseline,
                released,
                f"worker/cancel-{index + 1}",
                session.live_task,
            )
            assert not worker_exits
            assert drain_owner is not None
            assert not drain_owner.cancelled(), (
                "waiter cancellation reached drain owner"
            )
        if stop == "close":
            closing = asyncio.create_task(session.close())
            for index in range(repeats):
                # First schedule close's protected owner before cancelling its waiter.
                reached = asyncio.Event()
                loop.call_soon(reached.set)
                await reached.wait()
                await cancellation_cut(closing)
                ledger.check(session, baseline, released, f"close/cancel-{index + 1}")
                assert not closing.done(), "close: waiter released before worker"
                assert not closed_worker.is_set()
        release.set()
        result = (
            await asyncio.wait_for(
                asyncio.gather(session.live_task, return_exceptions=True), 5
            )
        )[0]
        assert isinstance(result, asyncio.CancelledError)
        # Task.exception/result preserves the actual cancellation cause; gather may not.
        with pytest.raises(asyncio.CancelledError) as cancelled:
            session.live_task.result()
        assert cancelled.value.__cause__ is (error if failure else None)
        assert worker_exits == [tuple(ledger.worker)]
        assert drain_owner is not None
        assert not drain_owner.cancelled(), (
            "joined drain was cancelled instead of its waiter"
        )
        ledger.released.extend(ledger.worker)
        if not failure:
            ledger.applied.extend(ledger.worker)
            ledger.processed += len(ledger.worker)
        ledger.worker = []
        if closing is None:
            ledger.check(session, baseline, released, "joined")
            if failure:
                assert session.status == "error" and session.error == str(error)
                offer(201, reject=True)
                ledger.check(session, baseline, released, "failure-refuses-new-work")
        else:
            result = (
                await asyncio.wait_for(
                    asyncio.gather(closing, return_exceptions=True), 5
                )
            )[0]
            assert isinstance(result, asyncio.CancelledError)
            assert closed_worker.is_set() and session.closed
            ledger.abandoned, ledger.queued = ledger.queued, []
            ledger.processed = len(ledger.offered)
            ledger.check(session, baseline, released, "closed")

        # Recovery is a real public owner transition, never clearing an error by hand.
        monkeypatch.setattr(session, "_apply_live_batch", apply_batch)
        monkeypatch.setattr(session, "_take_live_batch", take_batch)
        if closing is not None:
            session = await ready_fixture_session(runtime, registry, instrument)
        elif failure:
            generation = session.generation
            await runtime.select(session, str(generation), instrument.instrument_id)
            await drain_fixture_session(session)
            assert session.generation == generation + 1
            assert session.status not in ("error", "unavailable", "loading")
        else:
            await drain_fixture_session(session)
            ledger.applied.extend(ledger.queued)
            ledger.released.extend(ledger.queued)
            ledger.processed += len(ledger.queued)
            ledger.queued = []
            ledger.check(session, baseline, released, "resumed")
        if failure or closing is not None:
            assert not any(
                batch.events[0].ingest_ordinal in ledger.offered
                for batch in session.history
            ), "recovery imported abandoned history"
            assert (
                session.live_bytes == session.live_inflight == session.active_work == 0
            )
            assert session.live_queue.empty()
            assert session.live_processed == session.live_admitted
        recovered = (session.live_admitted, session.live_processed, session.delivery)
        # Observe real relinquishment independently of the authored recovery ledger.
        if closing is None:
            monkeypatch.setattr(session, "_release_live_batch", release_batch)
        recovery_release = session._release_live_batch
        recovery_evidence: list[int] = []

        def recovered_release(batch):
            recovery_evidence.extend(item[0][0].ingest_ordinal for item in batch)
            recovery_release(batch)

        monkeypatch.setattr(session, "_release_live_batch", recovered_release)
        recovery = Ledger()
        events = live_trade_events(
            session, instrument, 300, session.live_clock.reading.mono_ns + 1
        )
        recovery.offer(events)
        session.offer(events, ())
        recovery.check(session, recovered, recovery_evidence, "recovery-offer")
        await drain_fixture_session(session)
        recovery.applied = [300]
        recovery.processed = 1
        recovery.released, recovery.queued = recovery.queued, []
        recovery.check(session, recovered, recovery_evidence, "recovery-applied")
    finally:
        release.set()
        if lock_held:
            assert session is not None
            session.lock.release()
        # Restore joining before cleanup even when the intentional mutant fails.
        monkeypatch.setattr(runtime_module, "join_owned", original_join)
        if session is not None and session.live_task is not None:
            session.live_task.cancel()
        tasks = [
            task
            for task in (closing, drain_owner, session.live_task if session else None)
            if task is not None
        ]
        try:
            if tasks or owned:
                await asyncio.wait_for(
                    asyncio.gather(*tasks, *owned, return_exceptions=True), 5
                )
        finally:
            try:
                await asyncio.wait_for(runtime.close(), 5)
            finally:
                await asyncio.wait_for(registry.close(), 5)


@pytest.mark.parametrize("width,repeats,failure,stop", SCHEDULES)
def test_live_owner_prefix_ledger(tmp_path, monkeypatch, width, repeats, failure, stop):
    asyncio.run(lifecycle(tmp_path, monkeypatch, width, repeats, failure, stop))


@pytest.mark.parametrize("mutant", (False, True), ids=("joined-control", "shield-only"))
def test_unjoined_worker_witness(tmp_path, monkeypatch, mutant):
    async def scenario():
        if mutant:
            with pytest.raises(AssertionError, match="worker/cancel-2: waiter_done"):
                await lifecycle(
                    tmp_path,
                    monkeypatch,
                    1,
                    2,
                    False,
                    "stop",
                    mutant=True,
                    worker_only=True,
                )
        else:
            await lifecycle(
                tmp_path, monkeypatch, 1, 2, False, "stop", worker_only=True
            )

    asyncio.run(scenario())
