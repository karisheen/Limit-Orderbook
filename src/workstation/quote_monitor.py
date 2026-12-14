"""Bounded, volatile quote presentation with explicitly injected acquisition.

One reader serves each venue's owner union. Counters describe physical activity:
connections includes sockets still closing, subscriptions counts distinct native
instruments (not publisher channel legs), and attempts/messages/payload_bytes are
cumulative. Payload bytes are UTF-8 application bytes, not network-wire bytes.
Nothing starts until replace(); snapshots never acquire or refresh data.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
import math
import time
from typing import Protocol

from websockets.exceptions import ConnectionClosed, InvalidStatus

from .instruments import Instrument
from .ownership import join_owned
from .precision import text
from .quote_protocol import QuoteProtocol, QuoteUpdate
from .transport import PublicTransportError, retry_after_seconds


_MAX_PAYLOAD_BYTES = 1024 * 1024
_MAX_ATTEMPTS = 4
_STABLE_QUOTING_NS = 60_000_000_000
_MAX_RETRY_AFTER_SECONDS = 120.0
_HYPERLIQUID_HEARTBEAT_SECONDS = 30.0


class _Socket(Protocol):
    def __aiter__(self) -> AsyncIterator[str | bytes]: ...

    async def send(self, message: str) -> None: ...


_Connect = Callable[..., AbstractAsyncContextManager[_Socket]]


@dataclass(frozen=True)
class _Observation:
    update: QuoteUpdate
    received_ns: int
    received_wall_ns: int


@dataclass(frozen=True)
class _Failure:
    reason: str
    state: str = "recovering"
    retry_after: float = 0

    @property
    def terminal(self) -> bool:
        return self.state != "recovering"


@dataclass(eq=False)
class _Group:
    instruments: tuple[Instrument, ...]
    epoch: int
    state: str = "connecting"
    reason: str | None = None
    active: bool = True
    terminal: bool = False
    failures: int = 0
    observations: dict[tuple[str, str], _Observation] = field(default_factory=dict)
    task: asyncio.Task[None] | None = None
    retiring: "_Group | None" = None

    def invalidate(self, state: str, reason: str | None) -> None:
        self.observations.clear()
        self.state, self.reason = state, reason


class QuoteMonitor:
    """Explicit owner leases; at most four consecutive unsuccessful epochs.

    A transient fault starts a fresh epoch after the configured delay. Policy,
    unsupported and rate refusals park until the venue's final lease is released;
    changing its watch list is not permission to retry. Replacements validate in
    full before committing. Concurrent replacements coalesce while departing
    sockets join, so an obsolete intermediate scope never opens a new socket.
    Cancellation joins an already committed mutation before propagating.
    """

    def __init__(
        self,
        connect: _Connect,
        *,
        clock_ns: Callable[[], int] = time.monotonic_ns,
        stale_ns: int = 5_000_000_000,
        reconnect_seconds: float = 5.0,
    ) -> None:
        if not callable(connect) or not callable(clock_ns):
            raise ValueError("quote monitor requires injected transport and clock")
        if type(stale_ns) is not int or stale_ns <= 0:
            raise ValueError("invalid quote freshness deadline")
        if (
            type(reconnect_seconds) not in (int, float)
            or not math.isfinite(reconnect_seconds)
            or reconnect_seconds < 0
        ):
            raise ValueError("invalid quote reconnect delay")
        self._connect = connect
        self._clock_ns = clock_ns
        self._stale_ns = stale_ns
        self._reconnect_seconds = reconnect_seconds
        self._owners: dict[str, tuple[Instrument, ...]] = {}
        self._desired: dict[str, _Group] = {}
        self._running: dict[str, _Group] = {}
        self._transition: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._closed = False
        self._epoch = 0
        self._connections = 0
        self._attempts = 0
        self._messages = 0
        self._payload_bytes = 0

    def _check_loop(self) -> None:
        loop = asyncio.get_running_loop()
        if self._loop is not None and self._loop is not loop:
            raise RuntimeError("quote monitor is bound to one asyncio loop")
        self._loop = loop

    def _next_epoch(self) -> int:
        self._epoch += 1
        return self._epoch

    def _prepare(
        self, owners: dict[str, tuple[Instrument, ...]]
    ) -> dict[str, tuple[Instrument, ...]]:
        if len(owners) > 4:
            raise ValueError("quote owner capacity exceeded")
        instruments: dict[str, Instrument] = {}
        for watches in owners.values():
            for instrument in watches:
                previous = instruments.get(instrument.instrument_id)
                if previous is not None and previous != instrument:
                    raise ValueError("conflicting quote instrument metadata")
                instruments[instrument.instrument_id] = instrument
        if len(instruments) > 64:
            raise ValueError("aggregate quote capacity exceeded")
        # A new version may replace a sole owner's descriptor; rewriting a
        # still-published version is not an admissible metadata update.
        for group in self._desired.values():
            for previous in group.instruments:
                candidate = instruments.get(previous.instrument_id)
                if (
                    candidate is not None
                    and candidate.metadata_version == previous.metadata_version
                    and candidate != previous
                ):
                    raise ValueError("quote metadata version collision")
        venues: dict[str, list[Instrument]] = {}
        for instrument in instruments.values():
            venues.setdefault(instrument.venue, []).append(instrument)
        scopes = {
            venue: tuple(sorted(members, key=lambda item: item.instrument_id))
            for venue, members in venues.items()
        }
        for members in scopes.values():
            QuoteProtocol(members)
        return scopes

    def _commit(
        self,
        owners: dict[str, tuple[Instrument, ...]],
        scopes: dict[str, tuple[Instrument, ...]],
    ) -> None:
        desired: dict[str, _Group] = {}
        for venue, instruments in scopes.items():
            previous = self._desired.get(venue)
            if previous is not None and previous.instruments == instruments:
                desired[venue] = previous
                continue
            group = _Group(instruments, self._next_epoch())
            if previous is not None:
                group.failures = previous.failures
                group.retiring = (
                    previous if previous.task is not None else previous.retiring
                )
                if previous.terminal:
                    group.terminal = True
                    group.invalidate(previous.state, previous.reason)
            desired[venue] = group
        self._owners, self._desired = owners, desired
        for venue, group in self._running.items():
            if desired.get(venue) is not group:
                group.active = False
                if not group.terminal:
                    group.invalidate("recovering", "scope_changed")
                if group.task is not None and not group.task.done():
                    if not group.task.cancelling():
                        group.task.cancel()

    async def _settle(self) -> None:
        if self._transition is None or self._transition.done():
            if self._running == self._desired:
                return
            self._transition = asyncio.create_task(self._reconcile())
        await join_owned(self._transition)

    async def replace(self, owner: str, instruments: tuple[Instrument, ...]) -> None:
        self._check_loop()
        text(owner, "quote owner")
        if self._closed:
            raise RuntimeError("quote monitor is closed")
        if not isinstance(instruments, tuple) or len(instruments) > 48:
            raise ValueError("invalid quote watch set")
        seen: set[str] = set()
        for instrument in instruments:
            if not isinstance(instrument, Instrument):
                raise ValueError("quote watches require instrument metadata")
            if instrument.instrument_id in seen:
                raise ValueError("duplicate quote watch")
            seen.add(instrument.instrument_id)
        owners = self._owners.copy()
        if instruments:
            owners[owner] = instruments
        else:
            owners.pop(owner, None)
        scopes = self._prepare(owners)
        self._commit(owners, scopes)
        await self._settle()

    async def release(self, owner: str) -> None:
        self._check_loop()
        text(owner, "quote owner")
        if owner in self._owners:
            owners = self._owners.copy()
            del owners[owner]
            self._commit(owners, self._prepare(owners))
        await self._settle()

    async def close(self) -> None:
        self._check_loop()
        self._closed = True
        self._commit({}, {})
        await self._settle()

    async def _reconcile(self) -> None:
        while True:
            departing = [
                (venue, group)
                for venue, group in self._running.items()
                if self._desired.get(venue) is not group
            ]
            if not departing:
                break
            tasks = [group.task for _, group in departing if group.task is not None]
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            for venue, retired in departing:
                replacement = self._desired.get(venue)
                if replacement is not None and replacement.retiring is retired:
                    # A send can fail while cancellation is being joined. Keep
                    # that outcome across uninterrupted leases, but not after
                    # the venue's final owner has withdrawn.
                    replacement.retiring = None
                    replacement.failures = retired.failures
                    if retired.terminal:
                        replacement.terminal = True
                        replacement.invalidate(retired.state, retired.reason)
                del self._running[venue]
            # A newer replacement may have arrived during socket cleanup. Only
            # the latest desired groups are considered after every join.
        for venue, group in self._desired.items():
            if venue not in self._running:
                self._running[venue] = group
                if not group.terminal:
                    group.task = asyncio.create_task(self._run(venue, group))

    @asynccontextmanager
    async def _socket(self, endpoint: str) -> AsyncIterator[_Socket]:
        context = self._connect(
            endpoint,
            max_size=_MAX_PAYLOAD_BYTES,
            max_queue=1,
            open_timeout=10,
            close_timeout=5,
            ping_interval=20,
            ping_timeout=20,
        )
        socket = await context.__aenter__()
        self._connections += 1
        try:
            try:
                yield socket
            except BaseException as exc:
                if not await join_owned(
                    asyncio.create_task(
                        context.__aexit__(type(exc), exc, exc.__traceback__)
                    )
                ):
                    raise
            else:
                await join_owned(
                    asyncio.create_task(context.__aexit__(None, None, None))
                )
        finally:
            self._connections -= 1

    @staticmethod
    def _failure(exc: BaseException) -> _Failure:
        status: int | None = None
        delay = 0.0
        reason = None
        if isinstance(exc, InvalidStatus):
            status = exc.response.status_code
            delay = max(
                (
                    retry_after_seconds(value)
                    for value in exc.response.headers.get_all("Retry-After")
                ),
                default=0.0,
            )
        elif isinstance(exc, PublicTransportError):
            status = exc.status
            reason = exc.reason
            delay = exc.retry_after
        if status in (401, 403, 451) or reason == "blocked":
            return _Failure("blocked", "blocked")
        if status in (404, 410) or reason == "unsupported":
            return _Failure("unsupported", "unavailable")
        if status in (418, 429) or reason == "rate_limited":
            return _Failure("rate_limited", "blocked")
        if reason == "circuit_open":
            return _Failure("circuit_open", "blocked")
        if not math.isfinite(delay) or delay > _MAX_RETRY_AFTER_SECONDS:
            return _Failure("retry_after_exceeded", "unavailable")
        if status is not None:
            if 500 <= status <= 599:
                return _Failure("server_error", retry_after=max(0, delay))
            return _Failure("transport_refused", "unavailable")
        if isinstance(exc, ConnectionClosed):
            code = exc.rcvd.code if exc.rcvd is not None else None
            if code == 1008:
                return _Failure("blocked", "blocked")
            if code == 1013:
                return _Failure("rate_limited", "blocked")
            return _Failure("connection_closed")
        if isinstance(exc, (OSError, TimeoutError)):
            return _Failure("network_error")
        if isinstance(exc, ValueError):
            return _Failure("invalid_payload")
        if reason in ("network_error", "server_error"):
            return _Failure(reason, retry_after=max(0, delay))
        return _Failure("transport_error", "unavailable")

    @staticmethod
    def _fault(group: _Group, failure: _Failure) -> None:
        if not failure.terminal:
            group.failures += 1
            if group.failures >= _MAX_ATTEMPTS:
                failure = _Failure(f"retry_exhausted:{failure.reason}", "unavailable")
        group.terminal = failure.terminal
        group.invalidate(failure.state, failure.reason)

    async def _heartbeat_pause(self) -> None:
        await asyncio.sleep(_HYPERLIQUID_HEARTBEAT_SECONDS)

    async def _hyperliquid_stream(
        self, socket: _Socket, protocol: QuoteProtocol, venue: str, group: _Group
    ) -> _Failure:
        requests = iter(protocol.requests)
        if not group.active or self._desired.get(venue) is not group:
            raise asyncio.CancelledError
        first = next(requests)
        if first.body is not None:
            await socket.send(first.body.decode("utf-8"))
        if not group.active or self._desired.get(venue) is not group:
            raise asyncio.CancelledError
        group.state, group.reason = "waiting", None

        activity = asyncio.Event()
        failure: _Failure | None = None
        cancelled: asyncio.CancelledError | None = None
        sender: asyncio.Task[None] | None = None

        def record(candidate: _Failure) -> None:
            nonlocal failure
            if failure is None:
                failure = candidate
                self._fault(group, candidate)
            elif candidate.terminal and not failure.terminal:
                # Concurrent receive/send failures describe one failed epoch.
                # A provider refusal wins without charging another retry.
                failure = candidate
                group.terminal = True
                group.invalidate(candidate.state, candidate.reason)

        def completed(task: asyncio.Task[None]) -> None:
            if not task.cancelled():
                error = task.exception()
                if error is not None:
                    record(self._failure(error))
                elif task is receiver:
                    record(_Failure("connection_closed"))

        def elapsed(task: asyncio.Task[None]) -> None:
            if task.cancelled():
                return
            error = task.exception()
            if error is not None:
                record(self._failure(error))
            elif sender is not None and (not sender.done() or not activity.is_set()):
                # Invalidate at the deadline, before joining a blocked send.
                record(self._failure(TimeoutError()))

        async def subscribe() -> None:
            for request in requests:
                if not group.active or failure is not None or receiver.done():
                    return
                if request.body is not None:
                    await socket.send(request.body.decode("utf-8"))

        # Begin receipt after the first permitted send, not after the entire
        # paced union. Later subscriptions share this epoch's receiver,
        # heartbeat and failure arbitration, including retirement joins.
        receiver = asyncio.create_task(
            self._receive(socket, protocol, venue, group, activity)
        )
        receiver.add_done_callback(completed)
        subscriptions = asyncio.create_task(subscribe())
        subscriptions.add_done_callback(completed)
        timer = asyncio.create_task(self._heartbeat_pause())
        timer.add_done_callback(elapsed)
        tasks = {receiver, subscriptions, timer}
        try:
            while failure is None:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                if failure is not None:
                    break
                if receiver in done:
                    raise asyncio.CancelledError
                if subscriptions in done:
                    tasks.remove(subscriptions)
                if sender is not None and sender in done:
                    tasks.remove(sender)
                if timer in done:
                    tasks.remove(timer)
                    activity.clear()
                    # One shared ping. Require an inbound frame or pong by the
                    # next tick, never count transport activity as fresh prices.
                    sender = asyncio.create_task(socket.send('{"method":"ping"}'))
                    sender.add_done_callback(completed)
                    tasks.add(sender)
                    timer = asyncio.create_task(self._heartbeat_pause())
                    timer.add_done_callback(elapsed)
                    tasks.add(timer)
        except asyncio.CancelledError as exc:
            cancelled = exc
        except Exception as exc:
            record(self._failure(exc))
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            try:
                await join_owned(asyncio.gather(*tasks, return_exceptions=True))
            except asyncio.CancelledError as exc:
                cancelled = exc
        # Completion callbacks observe real failures even when retirement races
        # their delivery. Cancellation must not replace a classified refusal.
        if failure is not None:
            return failure
        assert cancelled is not None
        raise cancelled

    async def _receive(
        self,
        socket: _Socket,
        protocol: QuoteProtocol,
        venue: str,
        group: _Group,
        activity: asyncio.Event | None = None,
    ) -> None:
        healthy_since: int | None = None
        last_touch: int | None = None
        async for payload in socket:
            try:
                self._messages += 1
                size = (
                    len(payload.encode("utf-8"))
                    if isinstance(payload, str)
                    else len(payload)
                )
                self._payload_bytes += size
                if (
                    not group.active
                    or self._desired.get(venue) is not group
                    or group.state != "waiting"
                ):
                    raise asyncio.CancelledError
                if size > _MAX_PAYLOAD_BYTES:
                    raise ValueError("quote payload exceeds size bound")
                received_ns = self._clock_ns()
                received_wall_ns = time.time_ns()
                updates = protocol.consume(payload)
                if activity is not None:
                    activity.set()
                touched = withdrawn = False
                for update in updates:
                    key = (update.instrument_id, update.lane)
                    if update.values:
                        group.observations[key] = _Observation(
                            update, received_ns, received_wall_ns
                        )
                        if update.lane == "touch":
                            touched = True
                    else:
                        # An explicit empty native touch clears prior
                        # sides; it is not fresh price evidence.
                        group.observations.pop(key, None)
                        if update.lane == "touch":
                            withdrawn = True
                # Judge the whole frame before ending a failure
                # streak: a withdrawal breaks continuity even when
                # another row is usable. Independent quiet rows do
                # not prevent sustained venue-level touch delivery.
                if group.failures:
                    if withdrawn:
                        healthy_since = last_touch = None
                    elif touched:
                        if (
                            healthy_since is None
                            or last_touch is None
                            or received_ns - last_touch >= self._stale_ns
                        ):
                            healthy_since = received_ns
                        last_touch = received_ns
                        if received_ns - healthy_since >= _STABLE_QUOTING_NS:
                            group.failures = 0
            finally:
                del payload
            # Buffered socket iterators need not yield on every frame.
            await asyncio.sleep(0)

    async def _session(self, venue: str, group: _Group) -> _Failure:
        failure: _Failure | None = None
        try:
            protocol = QuoteProtocol(group.instruments)
            self._attempts += 1
            async with self._socket(protocol.endpoint) as socket:
                try:
                    if venue == "hyperliquid":
                        failure = await self._hyperliquid_stream(
                            socket, protocol, venue, group
                        )
                    else:
                        for request in protocol.requests:
                            if not group.active:
                                return _Failure("scope_changed", "unavailable")
                            if request.body is not None:
                                await socket.send(request.body.decode("utf-8"))
                        group.state = "waiting"
                        group.reason = None
                        await self._receive(socket, protocol, venue, group)
                        failure = _Failure("connection_closed")
                        self._fault(group, failure)
                except asyncio.CancelledError:
                    group.invalidate("recovering", "cancelled")
                    raise
                except Exception as exc:
                    failure = self._failure(exc)
                    self._fault(group, failure)
                # Invalidation above precedes the potentially slow close handshake.
        except Exception as exc:
            # A close failure cannot weaken an already observed provider denial.
            if failure is None:
                failure = self._failure(exc)
                self._fault(group, failure)
        return failure or _Failure("connection_closed")

    async def _run(self, venue: str, group: _Group) -> None:
        while group.active and self._desired.get(venue) is group:
            failure = await self._session(venue, group)
            if not group.active or group.terminal:
                return
            await asyncio.sleep(max(self._reconnect_seconds, failure.retry_after))
            if not group.active or self._desired.get(venue) is not group:
                return
            group.epoch = self._next_epoch()
            group.invalidate("connecting", None)

    def _lane(self, observation: _Observation | None, now: int) -> dict | None:
        if observation is None:
            return None
        age = max(0, now - observation.received_ns)
        if age >= self._stale_ns:
            return None
        update = observation.update
        return {
            "channel": update.channel,
            "exchange_ns": (
                str(update.exchange_ns) if update.exchange_ns is not None else None
            ),
            "age_ns": str(age),
            "received_wall_ns": str(observation.received_wall_ns),
            **update.values,
        }

    def snapshot(self, owner: str) -> dict:
        text(owner, "quote owner")
        now = self._clock_ns()
        rows = []
        for instrument in self._owners.get(owner, ()):
            group = self._desired[instrument.venue]
            observation = group.observations.get((instrument.instrument_id, "touch"))
            touch = self._lane(observation, now)
            context = self._lane(
                group.observations.get((instrument.instrument_id, "context")), now
            )
            state, reason = group.state, group.reason
            if touch is not None:
                state, reason = "current", None
            elif observation is not None:
                state, reason = "stale", "stale"
            rows.append(
                {
                    "instrument_id": str(instrument.instrument_id),
                    "metadata_version": instrument.metadata_version,
                    "state": state,
                    "reason": reason,
                    "epoch": group.epoch,
                    "touch": touch,
                    "context": context,
                }
            )
        return {
            "limit": 48,
            "stale_ns": str(self._stale_ns),
            "rows": rows,
            "connections": self._connections,
            "subscriptions": sum(
                len(group.instruments) for group in self._desired.values()
            ),
            "attempts": self._attempts,
            "messages": self._messages,
            "payload_bytes": self._payload_bytes,
        }
