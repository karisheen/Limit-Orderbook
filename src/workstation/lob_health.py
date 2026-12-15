"""Observation-free control summaries over the existing display runtime."""

import time
from typing import cast

from .quality import ClockReading
from .runtime import ClientSession, RuntimeFailure, TerminalRuntime


def _closing(runtime: TerminalRuntime) -> bool:
    return (
        runtime.closed
        or runtime._close_task is not None
        or runtime.display is not None
        and (runtime.display._closing or runtime.display._close_task is not None)
    )


def _unavailable(session: ClientSession) -> bool:
    return (
        _closing(session.runtime)
        or session.closed
        or session._close_task is not None
        or session.status in ("loading", "seeking", "unavailable", "error")
    )


async def health(runtime: TerminalRuntime) -> dict:
    """Read one loop-owned cut without frames, activity, ACKs or worker mutation.

    Service readiness only promises an admissible display source. Quote counts
    and the primary's native book/trade states remain independent disclosures.
    Busy analytical owners never qualify their last completed presentation.
    """
    display = runtime.display
    if display is None:
        raise ValueError("Status requires a display service.")
    budget = display.transport.status()
    live = runtime.sources.get("live")
    ready = (
        not _closing(runtime)
        and runtime._listing_refresh_task is None
        and live is not None
        and live["status"] == "ready"
        and runtime._display_denial("live", display.primary, budget=budget) is None
    )
    if ready:
        try:
            display.resolve((display.primary,))
        except ValueError:
            ready = False
    sessions = []
    registry_statuses = None
    for session in runtime.sessions.values():
        if session.mode != "live":
            continue
        monitor = display.monitor.snapshot(session.id)
        current = 0
        if not (_closing(runtime) or session.closed or session._close_task):
            current = sum(
                row["state"] == "current"
                and runtime._display_denial("live", row["instrument_id"], budget=budget)
                is None
                for row in monitor["rows"]
            )
        book = trades = "unavailable"
        if (
            not _unavailable(session)
            and not session.lock.locked()
            and not session.actions.locked()
            and not session.active_work
            and not session.live_inflight
            and session.live_processed == session.live_admitted
            and session.live_loss is None
            and runtime.registry is not None
            and runtime._display_denial("live", session.instrument_id, budget=budget)
            is None
        ):
            # No await: a free owner cannot start work while these references
            # are inspected. The fresh registry status rejects old epochs;
            # wall-clock aging does not advance the owner's analytical clock.
            previous = session.live_clock.reading
            now = (
                ClockReading(previous.clock_id, time.monotonic_ns(), time.time_ns())
                if previous is not None
                else None
            )
            if registry_statuses is None:
                registry_statuses = runtime.registry.snapshot()
            statuses = {
                status.key: status
                for status in registry_statuses
                if session.live_stream_keys.get(status.stream_id) == status.key
            }
            for row in session._readiness(session.live_books, now, statuses=statuses):
                if row["role"] == "primary":
                    book, trades = row["book"]["state"], row["trades"]["state"]
                    break
        sessions.append(
            {
                "book": book,
                "trades": trades,
                "current": current,
                "watches": len(monitor["rows"]),
            }
        )
    return {
        "ready": ready,
        "state": budget["state"],
        "remaining_seconds": budget["remaining_seconds"],
        "connections": budget["connections"],
        "blocked": sorted(
            venue for venue in display.venues if venue in budget["blocked"]
        ),
        "owners": runtime.reservations
        + sum(
            session.mode == "live" and not session.closed
            for session in runtime.sessions.values()
        ),
        "venues": {
            venue: (
                status.state
                if (status := display.registry.catalog.statuses.get(venue)) is not None
                else "unavailable"
            )
            for venue in display.venues
        },
        "sessions": sessions,
    }


def _transitioning(runtime: TerminalRuntime, session: ClientSession) -> bool:
    display = runtime.display
    assert display is not None
    registry, monitor = display.registry, display.monitor
    clients = {session.id, *(client for client, _ in session.peers.values())}
    return bool(
        registry._closing
        or any(registry._client_operations.values())
        or any(lease.client_id not in clients for lease in registry._leases.values())
        or any(owner != session.id for owner in monitor._owners)
        or (monitor._transition is not None and not monitor._transition.done())
    )


async def restore(runtime: TerminalRuntime, ids: tuple[str, ...]) -> int:
    """Explicitly replace exact quote watches for one connected live document.

    Serialize against reservations and browser actions; never choose a primary,
    create an owner, retry, or substitute an inadmissible instrument. A lost
    browser or revoked authority cannot receive a successful confirmation.
    """
    display = runtime.display
    if display is None or _closing(runtime):
        raise ValueError("Start the display service before restoring watches.")
    if not isinstance(ids, tuple) or any(not isinstance(item, str) for item in ids):
        raise ValueError("Use an exact tuple of permitted instrument IDs.")
    try:
        display.resolve(ids)
    except ValueError:
        raise ValueError(
            "Watch set unavailable; use distinct permitted instrument IDs."
        ) from None
    if runtime.session_lock.locked():
        raise ValueError(
            "Display ownership is changing; finish the browser action first."
        )
    async with runtime.session_lock:
        owners = [
            session for session in runtime.sessions.values() if session.mode == "live"
        ]
        if (
            runtime.reservations
            or runtime._listing_refresh_task is not None
            or len(owners) != 1
        ):
            raise ValueError(
                "Keep exactly one live browser open with no pending sessions."
            )
        session = owners[0]
        if not session.socket_attached:
            raise ValueError(
                "Connect exactly one live browser before restoring watches."
            )
        # Ordinary frame publication and feed delivery may hold the analytical
        # lock. Only lifecycle/actions block a quote-only change; watch's frame
        # path already handles a busy analytical owner without reusing eligibility.
        if (
            _unavailable(session)
            or session.actions.locked()
            or _transitioning(runtime, session)
        ):
            raise ValueError(
                "Live browser is unavailable or busy; finish its action first."
            )
        generation = str(session.generation)
        primary = session.instrument_id
        async with session.activity(), session.actions:
            session.presentation_changed.set()
            try:
                runtime._require_display_live("live", (primary,))
                result = await runtime.watch(session, generation, ids)
                if (
                    _unavailable(session)
                    or not session.socket_attached
                    or runtime.sessions.get(session.id) is not session
                    or session.instrument_id != primary
                ):
                    raise ValueError(
                        "Browser disconnected or changed; watches were not confirmed."
                    )
                session.check(generation)
                runtime._require_display_live("live", (primary, *ids))
                monitor = cast(dict, result["monitor"])
                rows = monitor["rows"]
                if tuple(row["instrument_id"] for row in rows) != ids:
                    raise ValueError(
                        "Watch replacement was not confirmed; inspect the live browser."
                    )
                return len(rows)
            except RuntimeFailure:
                raise ValueError(
                    "Watch replacement refused; check display authority and the live browser."
                ) from None
            finally:
                session.presentation_changed.set()
