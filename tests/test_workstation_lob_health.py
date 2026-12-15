"""Control summaries and explicit watch restore, using only authored sockets."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
import json
from threading import Event
import time
from types import SimpleNamespace

import pytest

from src.workstation import lob_health
from src.workstation.display_profile import DISPLAY_VENUES, DisplayProfile
from src.workstation.instruments import MetadataSnapshot
from src.workstation.lob_health import health, restore
from src.workstation.runtime import TerminalRuntime
from tools.display_fixture import AuthoredMarkets


PRIMARY = "kraken:spot-v2:spot:BTC/USD"
WATCHES = ("coinbase:advanced-trade:spot:ETH-USD", "kraken:spot-v2:spot:SOL/USD")


@asynccontextmanager
async def display(*, fixture=None):
    profile = DisplayProfile(
        DISPLAY_VENUES,
        PRIMARY,
        fixture=AuthoredMarkets() if fixture is None else fixture,
    )
    runtime = TerminalRuntime(display=profile)
    try:
        await runtime.start()
        yield profile, runtime
    finally:
        await runtime.close()


async def connected(runtime):
    session = await runtime.create("live", "live", PRIMARY)
    # The owner is real; only the browser attachment is authored offline.
    session.socket_attached = True
    await current(runtime)
    return session


async def current(runtime):
    async with asyncio.timeout(4):
        while True:
            result = await health(runtime)
            if result["sessions"] and all(
                row["book"] == row["trades"] == "current"
                and row["current"] == row["watches"]
                for row in result["sessions"]
            ):
                return result
            await asyncio.sleep(0.01)


def watches(profile, session):
    return tuple(
        str(item.instrument_id) for item in profile.monitor._owners.get(session.id, ())
    )


@pytest.mark.asyncio
async def test_service_ready_without_browser_and_only_safe_metadata():
    async with display() as (profile, runtime):
        result = await health(runtime)
        assert result == {
            "ready": True,
            "state": "open",
            "remaining_seconds": profile.transport.duration_seconds,
            "connections": 0,
            "blocked": [],
            "owners": 0,
            "venues": {venue: "available" for venue in DISPLAY_VENUES},
            "sessions": [],
        }
        runtime.reservations = 1
        try:
            reserved = await health(runtime)
            assert reserved["owners"] == 1
            assert reserved["ready"]
            assert reserved["sessions"] == []
        finally:
            runtime.reservations = 0
        await runtime.close()
        closed = await health(runtime)
        assert not closed["ready"]
        assert closed["state"] == "closed"
        assert closed["connections"] == 0


@pytest.mark.asyncio
async def test_health_never_publishes_or_advances_the_owner(monkeypatch):
    async with display() as (_, runtime):
        session = await connected(runtime)

        async def forbidden_frame():
            raise AssertionError("status must not publish a frame")

        monkeypatch.setattr(session, "frame", forbidden_frame)
        before = (
            session.last_access,
            session.frame_sequence,
            dict(session.pending_acks),
            dict(session.pending_views),
            session.live_clock.reading,
            session.delivery,
            session.live_processed,
            session.live_admitted,
        )
        evidence = session.health_evidence
        readiness = session.readiness
        statuses = session.readiness_statuses
        for _ in range(3):
            result = await health(runtime)
            assert result["ready"]
            assert result["sessions"] == [
                {"book": "current", "trades": "current", "current": 12, "watches": 12}
            ]
            assert PRIMARY not in json.dumps(result)
        assert before == (
            session.last_access,
            session.frame_sequence,
            dict(session.pending_acks),
            dict(session.pending_views),
            session.live_clock.reading,
            session.delivery,
            session.live_processed,
            session.live_admitted,
        )
        assert session.health_evidence is evidence
        assert session.readiness is readiness
        assert session.readiness_statuses is statuses
        for lock in (session.lock, session.actions):
            async with lock:
                busy = (await health(runtime))["sessions"][0]
                assert busy["book"] == busy["trades"] == "unavailable"
                assert busy["current"] == busy["watches"] == 12
        with monkeypatch.context() as patch:
            patch.setattr(session, "live_admitted", session.live_admitted + 1)
            pending = (await health(runtime))["sessions"][0]
            assert pending["book"] == pending["trades"] == "unavailable"
            assert pending["current"] == 12


@pytest.mark.asyncio
async def test_quote_and_native_clocks_are_independent(monkeypatch):
    async with display() as (profile, runtime):
        session = await connected(runtime)
        now = time.monotonic_ns()
        with monkeypatch.context() as patch:
            patch.setattr(profile.monitor, "_clock_ns", lambda: now + 60_000_000_000)
            quote_stale = (await health(runtime))["sessions"][0]
            assert quote_stale["current"] == 0
            assert quote_stale["book"] == quote_stale["trades"] == "current"
        clock = session.live_clock.reading
        with monkeypatch.context() as patch:
            patch.setattr(
                lob_health,
                "time",
                SimpleNamespace(
                    monotonic_ns=lambda: now + 60_000_000_000,
                    time_ns=time.time_ns,
                ),
            )
            native_stale = (await health(runtime))["sessions"][0]
            assert native_stale["book"] == native_stale["trades"] == "stale"
            assert native_stale["current"] == native_stale["watches"] == 12
        assert session.live_clock.reading == clock


@pytest.mark.asyncio
async def test_current_quotes_and_book_do_not_imply_native_trades(monkeypatch):
    from tools.display_wire import _Market

    original = _Market.trades

    async def no_primary_prints(market, lane, instrument, ns):
        if str(instrument.instrument_id) != PRIMARY:
            await original(market, lane, instrument, ns)

    monkeypatch.setattr(_Market, "trades", no_primary_prints)
    async with display() as (_, runtime):
        session = await runtime.create("live", "live", PRIMARY)
        session.socket_attached = True
        async with asyncio.timeout(4):
            while True:
                result = await health(runtime)
                row = result["sessions"][0]
                if row["book"] == "current" and row["current"] == 12:
                    break
                await asyncio.sleep(0.01)
        assert result["ready"]
        assert row["trades"] != "current"


@pytest.mark.asyncio
async def test_old_completed_readiness_cannot_qualify_a_new_epoch(monkeypatch):
    async with display() as (profile, runtime):
        session = await connected(runtime)
        statuses = profile.registry.snapshot()
        session.readiness_statuses = {status.key: status for status in statuses}
        # Author a registry epoch boundary while retaining the owner's old cut.
        monkeypatch.setattr(
            profile.registry,
            "snapshot",
            lambda: tuple(
                replace(status, connection_epoch=status.connection_epoch + 1)
                for status in statuses
            ),
        )
        result = (await health(runtime))["sessions"][0]
        assert result["book"] == result["trades"] == "rebuilding"
        assert result["current"] == 12
        assert session.readiness_statuses == {status.key: status for status in statuses}


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["loading", "seeking", "unavailable", "error"])
async def test_unavailable_owners_do_not_reuse_eligibility_or_restore(
    monkeypatch, state
):
    async with display() as (profile, runtime):
        session = await connected(runtime)
        before = watches(profile, session)
        monkeypatch.setattr(session, "status", state)
        result = await health(runtime)
        assert result["ready"]
        assert result["sessions"][0]["book"] == "unavailable"
        assert result["sessions"][0]["trades"] == "unavailable"
        with pytest.raises(ValueError, match="unavailable or busy"):
            await restore(runtime, WATCHES)
        assert watches(profile, session) == before


@pytest.mark.asyncio
async def test_budget_denial_redacts_reasons_and_never_confirms_refused_watches():
    async with display() as (profile, runtime):
        session = await connected(runtime)
        before = watches(profile, session)
        profile.transport._blocked["coinbase"] = "private provider observation"
        result = await health(runtime)
        assert result["ready"]
        assert result["blocked"] == ["coinbase"]
        assert result["sessions"][0]["current"] == 9
        assert "private provider observation" not in json.dumps(result)
        with pytest.raises(ValueError, match="refused") as error:
            await restore(runtime, WATCHES)
        assert "private provider observation" not in str(error.value)
        assert watches(profile, session) == before
        profile.transport._blocked["kraken"] = "private provider observation"
        result = await health(runtime)
        assert not result["ready"]
        assert result["sessions"][0]["book"] == "unavailable"
        assert result["sessions"][0]["trades"] == "unavailable"


@pytest.mark.asyncio
async def test_expired_budget_fences_all_retained_evidence(monkeypatch):
    async with display() as (profile, runtime):
        session = await connected(runtime)
        before = watches(profile, session)
        deadline = profile.transport._deadline
        assert deadline is not None
        monkeypatch.setattr(profile.transport, "_clock", lambda: deadline + 1)
        result = await health(runtime)
        assert not result["ready"]
        assert result["state"] == "expired"
        assert result["remaining_seconds"] == 0
        assert result["sessions"] == [
            {
                "book": "unavailable",
                "trades": "unavailable",
                "current": 0,
                "watches": 12,
            }
        ]
        with pytest.raises(ValueError, match="refused"):
            await restore(runtime, WATCHES)
        assert watches(profile, session) == before


class _SuspendedMarkets(AuthoredMarkets):
    def populate(self, catalog):
        super().populate(catalog)
        original = catalog.instruments.get(PRIMARY)
        instrument = replace(
            original,
            status="suspended",
            metadata_version=original.metadata_version + "-suspended",
            metadata_asof_wall_ns=original.metadata_asof_wall_ns + 1,
        )
        catalog.instruments.apply_metadata(
            MetadataSnapshot(
                "authored-suspended", time.time_ns(), "suspended", (instrument,)
            )
        )


@pytest.mark.asyncio
async def test_suspended_requested_primary_is_not_replaced_by_available_products():
    async with display(fixture=_SuspendedMarkets()) as (profile, runtime):
        result = await health(runtime)
        assert not result["ready"]
        assert result["state"] == "open"
        assert result["venues"]["kraken"] == "available"
        assert result["owners"] == 0
        assert profile.primary == PRIMARY


@pytest.mark.asyncio
async def test_closing_service_cannot_qualify_retained_evidence(monkeypatch):
    async with display() as (profile, runtime):
        session = await connected(runtime)
        before = watches(profile, session)
        with monkeypatch.context() as patch:
            patch.setattr(profile, "_closing", True)
            result = await health(runtime)
            assert not result["ready"]
            assert result["sessions"][0]["book"] == "unavailable"
            assert result["sessions"][0]["trades"] == "unavailable"
            assert result["sessions"][0]["current"] == 0
            with pytest.raises(ValueError, match="Start the display service"):
                await restore(runtime, WATCHES)
        assert watches(profile, session) == before


@pytest.mark.asyncio
async def test_restore_replaces_exact_watches_and_never_changes_primary():
    async with display() as (profile, runtime):
        session = await connected(runtime)
        generation = session.generation
        assert await restore(runtime, WATCHES) == 2
        assert watches(profile, session) == WATCHES
        assert session.instrument_id == profile.primary == PRIMARY
        assert session.generation == generation
        assert await restore(runtime, ()) == 0
        assert watches(profile, session) == ()
        assert session.instrument_id == PRIMARY


@pytest.mark.asyncio
async def test_restore_accepts_normal_concurrent_browser_publication(monkeypatch):
    async with display() as (profile, runtime):
        session = await connected(runtime)
        entered, release = asyncio.Event(), Event()
        loop = asyncio.get_running_loop()
        original = session._view

        def held_view(*args):
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(4):
                raise AssertionError("authored publication release deadline")
            return original(*args)

        monkeypatch.setattr(session, "_view", held_view)
        publication = asyncio.create_task(session.frame())
        try:
            async with asyncio.timeout(4):
                await entered.wait()
                assert session.lock.locked() and session.active_work
                assert await restore(runtime, WATCHES) == 2
            assert watches(profile, session) == WATCHES
            assert session.instrument_id == PRIMARY
        finally:
            release.set()
            await publication


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ids",
    [
        (PRIMARY, PRIMARY),
        ("kraken:spot-v2:spot:NOT-LISTED/USD",),
        (PRIMARY,) * 49,
        ("private observation",),
        (None,),
        [PRIMARY],
    ],
)
async def test_invalid_restore_is_atomic_and_does_not_echo_input(ids):
    async with display() as (profile, runtime):
        session = await connected(runtime)
        before = watches(profile, session)
        with pytest.raises(ValueError) as error:
            await restore(runtime, ids)
        assert "private observation" not in str(error.value)
        assert watches(profile, session) == before
        assert session.instrument_id == PRIMARY


@pytest.mark.asyncio
async def test_restore_requires_one_connected_owner_without_competing_transitions(
    monkeypatch,
):
    async with display() as (profile, runtime):
        with pytest.raises(ValueError, match="exactly one"):
            await restore(runtime, WATCHES)
        session = await connected(runtime)
        before = watches(profile, session)
        with monkeypatch.context() as patch:
            patch.setattr(session, "socket_attached", False)
            with pytest.raises(ValueError, match="Connect exactly one"):
                await restore(runtime, WATCHES)
        with monkeypatch.context() as patch:
            patch.setattr(runtime, "reservations", 1)
            with pytest.raises(ValueError, match="no pending sessions"):
                await restore(runtime, WATCHES)
        for lock in (runtime.session_lock, session.actions):
            async with lock:
                with pytest.raises(ValueError, match="changing|busy"):
                    await restore(runtime, WATCHES)
        other = await runtime.create("live", "live", PRIMARY)
        assert not other.socket_attached
        with pytest.raises(ValueError, match="exactly one"):
            await restore(runtime, WATCHES)
        assert watches(profile, session) == before
        assert (await health(runtime))["owners"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("empty", [False, True])
async def test_retiring_document_is_still_a_competing_owner(monkeypatch, empty):
    async with display() as (profile, runtime):
        session = await connected(runtime)
        other = await connected(runtime)
        if empty:
            async with other.actions:
                await runtime.watch(other, str(other.generation), ())
        before = watches(profile, session)
        closing, release = asyncio.Event(), asyncio.Event()
        original = other.close

        async def held_close():
            closing.set()
            await release.wait()
            await original()

        monkeypatch.setattr(other, "close", held_close)
        removal = asyncio.create_task(runtime.remove(other.id))
        try:
            async with asyncio.timeout(4):
                await closing.wait()
            await current(runtime)
            assert other.id not in runtime.sessions
            with pytest.raises(ValueError, match="busy"):
                await restore(runtime, WATCHES)
            assert watches(profile, session) == before
        finally:
            release.set()
            await removal


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", ["disconnect", "generation"])
async def test_restore_never_confirms_across_browser_identity_loss(
    monkeypatch, boundary
):
    async with display() as (profile, runtime):
        session = await connected(runtime)
        original = runtime.watch
        calls = 0

        async def watch(owner, generation, ids):
            nonlocal calls
            calls += 1
            result = await original(owner, generation, ids)
            if boundary == "disconnect":
                owner.socket_attached = False
            else:
                owner.generation += 1
            return result

        monkeypatch.setattr(runtime, "watch", watch)
        with pytest.raises(ValueError, match="not confirmed|refused"):
            await restore(runtime, WATCHES)
        assert calls == 1
        assert watches(profile, session) == WATCHES
        assert session.instrument_id == PRIMARY
