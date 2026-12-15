"""One time-bounded, fail-closed authority for human display network I/O."""

import asyncio
from collections import deque
from contextlib import asynccontextmanager, contextmanager
import json
import logging
import math
import re
import time
from typing import NoReturn
from urllib.parse import urlsplit

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.frames import DATA_OPCODES, Frame
from websockets.protocol import Event

from .adapters.base import (
    TransportRequest,
    _PERPFINDER_FUNDING_ENDPOINT,
    validate_public_endpoint,
)
from .ownership import join_owned
from .transport import PublicTransportError, _DISPLAY_POLICY, _display_ssl_context


MAX_DISPLAY_SECONDS = 8 * 60 * 60
_TRAFFIC_WINDOW_SECONDS = 15 * 60

_WS = {
    "wss://ws.kraken.com/v2": "kraken",
    "wss://advanced-trade-ws.coinbase.com": "coinbase",
    "wss://stream.binance.us:9443/stream": "binance-us",
    "wss://api.hyperliquid.xyz/ws": "hyperliquid",
    "wss://ws.gemini.com": "gemini",
}
_HTTP = {
    ("api.kraken.com", "/0/public/AssetPairs"): "kraken",
    ("api.kraken.com", "/0/public/OHLC"): "kraken",
    ("api.coinbase.com", "/api/v3/brokerage/market/products"): "coinbase",
    ("api.binance.us", "/api/v3/exchangeInfo"): "binance-us",
    ("api.binance.us", "/api/v3/klines"): "binance-us",
    ("api.hyperliquid.xyz", "/info"): "hyperliquid",
    ("api.gemini.com", "/v1/symbols"): "gemini",
}
_GEMINI_HTTP_PATH = re.compile(
    r"/(?:v1/symbols/details/[A-Z0-9]{1,32}"
    r"|v2/candles/[A-Z0-9]{1,32}/(?:1m|5m|15m|30m|1h|6h))"
)
_GEMINI_TOPIC = re.compile(r"[a-z0-9]{1,32}@(?:bookTicker|depth20|trade)")
_LOGGER = logging.Logger("workstation.display.transport", level=logging.CRITICAL + 1)
_LOGGER.addHandler(logging.NullHandler())
_LOGGER.propagate = False


class _DirectConnect(connect):
    def process_redirect(self, exc):
        # websockets otherwise follows redirects inside a single charged dial.
        return exc


class _DisplayClientConnection(ClientConnection):
    _intake_closed = False

    def process_event(self, event: Event) -> None:
        if (
            self._intake_closed
            and isinstance(event, Frame)
            and event.opcode in DATA_OPCODES
        ):
            return
        super().process_event(event)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        if not self._intake_closed:
            self._intake_closed = True
            # Retirement ends application intake, not the protocol handshake.
            # max_queue=1 may have paused reads with no remaining consumer.
            # Preserve buffered frames, but admit no more while reading CLOSE.
            self.recv_messages.close()
            self.transport.resume_reading()
        await super().close(code, reason)


def _size(payload: str | bytes) -> int:
    if isinstance(payload, bytes) or payload.isascii():
        return len(payload)
    return len(payload.encode("utf-8"))


def _refused(message) -> bool:
    return isinstance(message, dict) and (
        message.get("type") == "error"
        or message.get("channel") == "error"
        or message.get("success") is False
        or message.get("error") not in (None, [], "")
        or "code" in message
        and "msg" in message
    )


def _payload_rejection(
    payload: str | bytes | bytearray, venue: str, *, stream: bool
) -> str | None:
    # Inspect the envelope only; never substitute this lossy JSON parse for the
    # native decoder's exact numeric/schema validation of the original payload.
    message = json.loads(payload)
    if not isinstance(message, dict if stream else (dict, list)):
        return "invalid_payload"
    if venue == "gemini" and isinstance(message, dict):
        if message.get("result") == "error":
            return "blocked"
        if (
            stream
            and "status" in message
            and (type(message["status"]) is not int or message["status"] != 200)
        ):
            return "rate_limited" if message["status"] == 429 else "blocked"
    if _refused(message) or (
        stream
        and venue == "binance-us"
        and isinstance(message, dict)
        and "result" in message
        and message["result"] is not None
    ):
        return "blocked"
    return None


async def _inspect_payload(
    payload: str | bytes | bytearray, venue: str, *, stream: bool
) -> str | None:
    # A complete parse distinguishes top-level refusals from nested data and
    # rejects malformed envelopes. Keep large/deep-frame work, including freeing
    # the temporary parse tree, off the event loop. Only the reason comes back.
    if len(payload) <= 16384:
        return _payload_rejection(payload, venue, stream=stream)
    worker = asyncio.create_task(
        asyncio.to_thread(_payload_rejection, payload, venue, stream=stream)
    )
    return await join_owned(worker)


class DisplayTransport:
    def __init__(
        self,
        venues: tuple[str, ...],
        *,
        duration_seconds: int = 900,
        perpfinder: bool = False,
        connector=None,
        max_connections: int = 10,
        max_attempts: int = 120,
        max_subscriptions: int = 960,
        max_http_requests: int = 240,
        max_payload_bytes: int = 256 * 1024 * 1024,
        max_message_bytes: int = 8 * 1024 * 1024,
        paced: bool = True,
        clock=time.monotonic,
        sleep=asyncio.sleep,
        close_timeout: float = 5,
    ):
        if (
            not venues
            or len(set(venues)) != len(venues)
            or set(venues) - set(_WS.values())
        ):
            raise ValueError("unsupported display venues")
        if type(perpfinder) is not bool:
            raise ValueError("invalid funding reference authority")
        if (
            type(duration_seconds) is not int
            or not 1 <= duration_seconds <= MAX_DISPLAY_SECONDS
        ):
            raise ValueError("invalid display duration")
        for value, ceiling in (
            (max_connections, 10),
            (max_attempts, 120),
            (max_subscriptions, 960),
            (max_http_requests, 240),
            (max_payload_bytes, 256 * 1024 * 1024),
            (max_message_bytes, 8 * 1024 * 1024),
        ):
            if type(value) is not int or not 1 <= value <= ceiling:
                raise ValueError("invalid display bound")
        if connector is None and (
            not paced or clock is not time.monotonic or sleep is not asyncio.sleep
        ):
            raise ValueError("timing overrides require an injected connector")
        if not 0 < close_timeout <= 5:
            raise ValueError("invalid display close timeout")
        self.venues = venues
        self._perpfinder = perpfinder
        self.duration_seconds = duration_seconds
        self._connector = connector
        self._paced = paced
        self._clock, self._sleep = clock, sleep
        self._close_timeout = close_timeout
        self._max_connections, self._max_attempts = max_connections, max_attempts
        self._max_subscriptions = max_subscriptions
        self._max_http_requests = max_http_requests
        self._max_payload_bytes, self._max_message_bytes = (
            max_payload_bytes,
            max_message_bytes,
        )
        self._state = "open"
        self._deadline: float | None = None
        self._timer: asyncio.Task | None = None
        self._cleanup: asyncio.Task | None = None
        self._sockets: set[_Socket] = set()
        self._dials: set[asyncio.Task] = set()
        self._opening = 0
        self._attempts = self._http_requests = self._subscriptions = 0
        self._payload_bytes = 0
        self._usage_second: int | None = None
        self._checkpoints: deque[tuple[int, int, int, int, int]] = deque()
        self._past_attempts = self._past_requests = self._past_bytes = 0
        self._past_subscriptions = 0
        self._blocked: dict[str, str] = {}
        self._next: dict[tuple[str, str], float] = {}
        self._retired = False
        self._inherited = False
        self._http_scopes = 0

    def retirement(self) -> dict:
        """Return bounded, non-market restrictions after owner shutdown.

        Traffic is recorded as per-second deltas, rounded outwards exactly as
        the live ledger. Neither retirement nor repeated inheritance ages a
        charge forward, so idle time earns credit without renewing authority.
        """
        if (
            not self._retired
            or self._state == "open"
            or self._opening
            or self._dials
            or self._sockets
            or self._http_scopes
        ):
            raise ValueError("display transport is not retired")
        self._advance_window()
        previous = [
            self._past_attempts,
            self._past_requests,
            self._past_bytes,
            self._past_subscriptions,
        ]
        traffic: list[list[int | None]] = []
        for second, *totals in self._checkpoints:
            delta = [total - prior for total, prior in zip(totals, previous)]
            if any(delta):
                traffic.append([second, *delta])
            previous = totals
        totals = [
            self._attempts,
            self._http_requests,
            self._payload_bytes,
            self._subscriptions,
        ]
        delta = [total - prior for total, prior in zip(totals, previous)]
        if any(delta):
            traffic.append([self._usage_second, *delta])
        now = self._clock()
        return {
            "version": 1,
            "venues": list(self.venues),
            "perpfinder": self._perpfinder,
            "duration_seconds": self.duration_seconds,
            "retired_at": now,
            "deadline": (float(self._deadline) if self._deadline is not None else None),
            "state": (
                "expired"
                if self._state == "closed"
                and self._deadline is not None
                and now >= self._deadline
                else self._state
            ),
            "blocked": dict(self._blocked),
            "traffic": traffic,
            "pacing": [
                [venue, lane, until]
                for (venue, lane), until in self._next.items()
                if until > now
            ],
        }

    def inherit(self, receipt: dict, *, restart: bool) -> None:
        """Apply restrictions once to an unused transport; never grant access."""
        if (
            type(restart) is not bool
            or self._state != "open"
            or self._deadline is not None
            or self._inherited
            or self._http_scopes
            or self._attempts
            or self._http_requests
            or self._payload_bytes
            or self._subscriptions
            or self._blocked
            or self._next
        ):
            raise ValueError("display transport is not unused")

        def timestamp(value) -> bool:
            return type(value) in (int, float) and 0 <= value <= 2**53

        def invalid() -> NoReturn:
            raise ValueError("invalid display retirement receipt")

        now = self._clock()
        known_venues = {*_WS.values(), "perpfinder"}
        if type(receipt) is not dict or set(receipt) != {
            "version",
            "venues",
            "perpfinder",
            "duration_seconds",
            "retired_at",
            "deadline",
            "state",
            "blocked",
            "traffic",
            "pacing",
        }:
            invalid()
        venues = receipt["venues"]
        duration = receipt["duration_seconds"]
        retired_at = receipt["retired_at"]
        deadline = receipt["deadline"]
        state = receipt["state"]
        blocked = receipt["blocked"]
        traffic = receipt["traffic"]
        pacing = receipt["pacing"]
        if (
            type(receipt["version"]) is not int
            or receipt["version"] != 1
            or type(venues) is not list
            or not 1 <= len(venues) <= len(_WS)
            or any(
                type(venue) is not str or venue not in _WS.values() for venue in venues
            )
            or len(set(venues)) != len(venues)
            or type(receipt["perpfinder"]) is not bool
            or type(duration) is not int
            or not 1 <= duration <= MAX_DISPLAY_SECONDS
            or not timestamp(retired_at)
            or retired_at > now
            or deadline is not None
            and (not timestamp(deadline) or deadline > retired_at + duration)
            or type(state) is not str
            or state not in ("closed", "expired", "exhausted")
            or state == "expired"
            and (deadline is None or deadline > retired_at)
            or type(blocked) is not dict
            or len(blocked) > len(known_venues)
            or any(
                venue not in known_venues
                or type(reason) is not str
                or reason not in ("blocked", "rate_limited", "invalid_payload")
                for venue, reason in blocked.items()
            )
            or type(traffic) is not list
            or len(traffic) > _TRAFFIC_WINDOW_SECONDS + 1
            or type(pacing) is not list
            or len(pacing) > len(known_venues) * 3
        ):
            invalid()
        totals = [0, 0, 0, 0]
        checkpoints: deque[tuple[int, int, int, int, int]] = deque()
        previous_second = -1
        for row in traffic:
            if (
                type(row) is not list
                or len(row) != 5
                or type(row[0]) is not int
                or not max(0, int(retired_at) - _TRAFFIC_WINDOW_SECONDS)
                <= row[0]
                <= int(retired_at)
                or row[0] <= previous_second
                or any(
                    type(count) is not int or not 0 <= count <= limit
                    for count, limit in zip(row[1:], (120, 240, 256 * 1024 * 1024, 960))
                )
                or not any(row[1:])
            ):
                invalid()
            previous_second = row[0]
            for index, count in enumerate(row[1:]):
                totals[index] += count
            checkpoints.append((row[0], totals[0], totals[1], totals[2], totals[3]))
        if any(
            total > limit
            for total, limit in zip(totals, (120, 240, 256 * 1024 * 1024, 960))
        ):
            invalid()
        next_slots = {}
        for row in pacing:
            if (
                type(row) is not list
                or len(row) != 3
                or type(row[0]) is not str
                or row[0] not in known_venues
                or type(row[1]) is not str
                or row[1] not in ("http", "connect", "send")
                or not timestamp(row[2])
                or row[2] <= retired_at
                or (row[0], row[1]) in next_slots
            ):
                invalid()
            next_slots[row[0], row[1]] = row[2]
        if restart and (
            state != "closed"
            or deadline is None
            or deadline <= now
            or set(venues) != set(self.venues)
            or duration != self.duration_seconds
            or receipt["perpfinder"] != self._perpfinder
        ):
            raise ValueError("display retirement cannot be restarted")

        # Rebuild the existing ledger, then age it on the same absolute clock.
        self._checkpoints = checkpoints
        (
            self._attempts,
            self._http_requests,
            self._payload_bytes,
            self._subscriptions,
        ) = totals
        if checkpoints:
            self._usage_second = checkpoints.pop()[0]
        self._advance_window()
        self._blocked = dict(blocked)
        self._next = {key: until for key, until in next_slots.items() if until > now}
        self._inherited = True
        if restart:
            self._deadline = deadline
            self._timer = asyncio.create_task(self._expire())

    def _terminate(self, state: str) -> None:
        if self._state == "open":
            self._state = state
            if self._sockets or self._dials:
                self._cleanup = asyncio.create_task(self._close_sockets())

    def check(self, venue: str | None = None) -> None:
        if self._deadline is not None and self._clock() >= self._deadline:
            self._terminate("expired")
        if self._state != "open":
            raise PublicTransportError(self._state) from None
        if venue is not None and (
            venue in self._blocked
            or venue not in self.venues
            and not (venue == "perpfinder" and self._perpfinder)
        ):
            raise PublicTransportError("blocked") from None

    def _start(self) -> None:
        self.check()
        if self._deadline is None:
            self._deadline = self._clock() + self.duration_seconds
            self._timer = asyncio.create_task(self._expire())

    async def _expire(self) -> None:
        while self._state == "open":
            remaining = self.remaining_time()
            if remaining <= 0:
                self._terminate("expired")
                return
            await self._sleep(remaining)

    def remaining_time(self) -> float:
        return (
            self.duration_seconds
            if self._deadline is None
            else max(0, self._deadline - self._clock())
        )

    def status(self) -> dict:
        if self._deadline is not None and self._clock() >= self._deadline:
            self._terminate("expired")
        return {
            "state": self._state,
            "remaining_seconds": math.ceil(self.remaining_time())
            if self._state == "open"
            else 0,
            "connections": len(self._sockets),
            "opening": self._opening,
            "attempts": self._attempts,
            "subscriptions": self._subscriptions,
            "http_requests": self._http_requests,
            "payload_bytes": self._payload_bytes,
            "blocked": dict(self._blocked),
        }

    def _block(self, venue: str, reason: str = "blocked") -> NoReturn:
        self._blocked[venue] = reason
        for socket in self._sockets:
            if socket.venue == venue:
                socket.start_close()
        raise PublicTransportError(reason) from None

    def _advance_window(self) -> None:
        """Deduct only whole seconds older than the rolling 15-minute window.

        One cumulative checkpoint per active second, never per message. Rounding
        charges outwards keeps at most 900 checkpoints and grants no early credit.
        Short sessions also retain ages for retirement into a new process.
        The lifetime totals, deadline, pacing and venue refusals never reset.
        """
        second = int(self._clock())
        if second == self._usage_second:
            return
        if self._usage_second is not None:
            self._checkpoints.append(
                (
                    self._usage_second,
                    self._attempts,
                    self._http_requests,
                    self._payload_bytes,
                    self._subscriptions,
                )
            )
        self._usage_second = second
        cutoff = second - _TRAFFIC_WINDOW_SECONDS
        while self._checkpoints and self._checkpoints[0][0] < cutoff:
            (
                _,
                self._past_attempts,
                self._past_requests,
                self._past_bytes,
                self._past_subscriptions,
            ) = self._checkpoints.popleft()

    def _charge(self, count: int, *, subscription: bool = False) -> None:
        self.check()
        self._advance_window()
        if (
            self._payload_bytes - self._past_bytes + count > self._max_payload_bytes
            or subscription
            and self._subscriptions - self._past_subscriptions
            >= self._max_subscriptions
        ):
            self._terminate("exhausted")
            raise PublicTransportError("exhausted")
        # Reserve both budgets without yielding; failed writes retain their charge.
        self._payload_bytes += count
        if subscription:
            self._subscriptions += 1

    async def _pace(self, venue: str, lane: str) -> None:
        self._start()
        interval = 0.0
        if self._paced:
            interval = {
                "http": 2 if venue == "hyperliquid" else 1,
                "connect": 5 if venue == "kraken" else 2,
                "send": 0.25,
            }[lane]
        key = (venue, lane)
        while True:
            self.check(venue)
            now = self._clock()
            delay = self._next.get(key, 0) - now
            if delay <= 0:
                self._next[key] = now + interval
                return
            await self._sleep(min(delay, self.remaining_time()))
            # Recheck both pacing and any Retry-After extension before taking
            # a slot; another waiter may have reserved the next start.

    async def pause(self, delay: float) -> None:
        self.check()
        await self._sleep(min(delay, self.remaining_time()))
        self.check()

    def validate_http_client(self, client: httpx.AsyncClient) -> None:
        # MockTransport has no network backend; arbitrary injected clients could
        # silently re-enable proxies, redirects, credentials or insecure TLS.
        if not isinstance(client._transport, httpx.MockTransport) or client._mounts:
            raise PublicTransportError("blocked") from None

    @contextmanager
    def http_scope(self):
        token = _DISPLAY_POLICY.set(self)
        self._http_scopes += 1
        try:
            yield
        finally:
            self._http_scopes -= 1
            _DISPLAY_POLICY.reset(token)

    def validate_http(self, request: TransportRequest) -> str:
        self.check()
        try:
            validate_public_endpoint(request.endpoint_id)
            parsed = urlsplit(request.endpoint_id)
            venue = _HTTP.get((parsed.netloc, parsed.path))
            if _PERPFINDER_FUNDING_ENDPOINT.fullmatch(request.endpoint_id):
                venue = "perpfinder"
            if (
                venue is None
                and parsed.netloc == "api.coinbase.com"
                and re.fullmatch(
                    r"/api/v3/brokerage/market/products/[A-Za-z0-9-]+/candles",
                    parsed.path,
                )
            ):
                venue = "coinbase"
            if (
                venue is None
                and parsed.netloc == "api.gemini.com"
                and _GEMINI_HTTP_PATH.fullmatch(parsed.path)
            ):
                venue = "gemini"
            if venue is None:
                raise ValueError
            if venue == "gemini" and (
                not request.endpoint_id.startswith("https://api.gemini.com/")
                or "?" in request.endpoint_id
            ):
                raise ValueError
            if venue == "hyperliquid":
                if (
                    request.method != "POST"
                    or parsed.query
                    or not request.body
                    or len(request.body) > 16384
                ):
                    raise ValueError
                body = json.loads(request.body)
                kind = body.get("type")
                if kind not in (
                    "meta",
                    "spotMeta",
                    "metaAndAssetCtxs",
                    "candleSnapshot",
                ):
                    raise ValueError
                if kind == "candleSnapshot":
                    if (
                        set(body) != {"type", "req"}
                        or not isinstance(body["req"], dict)
                        or set(body["req"])
                        != {"coin", "interval", "startTime", "endTime"}
                    ):
                        raise ValueError
                elif set(body) - {"type", "dex"} or body.get("dex", ""):
                    raise ValueError
            elif request.method != "GET" or request.body is not None:
                raise ValueError
        except (ValueError, TypeError, AttributeError, UnicodeError, RecursionError):
            raise PublicTransportError("blocked") from None
        self.check(venue)
        return venue

    async def before_http(self, request: TransportRequest) -> None:
        venue = self.validate_http(request)
        await self._pace(venue, "http")
        self._advance_window()
        if self._http_requests - self._past_requests >= self._max_http_requests:
            self._terminate("exhausted")
            raise PublicTransportError("exhausted")
        self._charge(len(request.body or b""))
        self._http_requests += 1

    def http_status(self, request: TransportRequest, status: int) -> None:
        venue = self.validate_http(request)
        if status in (401, 403, 404, 410, 429, 451) or 300 <= status < 400:
            self._block(venue, "rate_limited" if status == 429 else "blocked")
        if not 200 <= status < 300 and not 500 <= status < 600:
            self._block(venue)

    def http_retry_after(self, request: TransportRequest, delay: float) -> None:
        venue = self.validate_http(request)
        key = (venue, "http")
        # Share cooldowns across catalog/candle calls for the policy's lifetime.
        # The pacing loop rechecks this deadline after every wait, even when
        # pacing is disabled by an injected transport.
        self._next[key] = max(self._next.get(key, 0), self._clock() + delay)

    def reject_http(self, request: TransportRequest) -> None:
        self._block(self.validate_http(request))

    async def http_complete(
        self, request: TransportRequest, payload: bytearray
    ) -> None:
        venue = self.validate_http(request)
        try:
            rejection = await _inspect_payload(payload, venue, stream=False)
        except (ValueError, UnicodeError, RecursionError):
            self._block(venue, "invalid_payload")
        self.check(venue)
        if rejection is not None:
            self._block(venue, rejection)

    def http_chunk(self, request: TransportRequest, count: int, accepted: int) -> None:
        self.validate_http(request)
        if count + accepted > self._max_message_bytes:
            self._terminate("exhausted")
            raise PublicTransportError("response_too_large")
        self._charge(count)

    def _check_connect_budget(self) -> None:
        self._advance_window()
        if self._attempts - self._past_attempts >= self._max_attempts:
            self._terminate("exhausted")
            raise PublicTransportError("exhausted")
        if self._opening + len(self._sockets) >= self._max_connections:
            # Capacity is temporary: reject only this admission, without
            # spending an attempt or revoking unrelated healthy owners.
            raise PublicTransportError("exhausted")

    @asynccontextmanager
    async def connect(self, endpoint: str, **kwargs):
        venue = _WS.get(endpoint)
        if venue is None:
            raise PublicTransportError("blocked") from None
        self.check(venue)
        allowed = {
            "max_size",
            "max_queue",
            "open_timeout",
            "close_timeout",
            "ping_interval",
            "ping_timeout",
        }
        if kwargs.keys() - allowed:
            raise PublicTransportError("blocked") from None
        limit = kwargs.get("max_size", self._max_message_bytes)
        if type(limit) is not int or limit <= 0:
            raise PublicTransportError("blocked") from None
        limit = min(limit, self._max_message_bytes)
        self._check_connect_budget()
        await self._pace(venue, "connect")
        self._check_connect_budget()
        self._attempts += 1
        self._opening += 1
        socket = dial = entered_context = None
        try:
            try:
                options = dict(kwargs)
                options.update(
                    max_size=limit,
                    max_queue=1,
                    close_timeout=self._close_timeout,
                    open_timeout=min(10, self.remaining_time()),
                    ping_interval=None,
                    create_connection=_DisplayClientConnection,
                )
                factory = self._connector
                if factory is None:
                    factory = _DirectConnect
                    options.update(
                        proxy=None,
                        ssl=_display_ssl_context(),
                        logger=_LOGGER,
                        compression=None,
                    )
                context = factory(endpoint, **options)
                dial = asyncio.create_task(context.__aenter__())
                self._dials.add(dial)
                async with asyncio.timeout(self.remaining_time()):
                    raw = await dial
                entered_context = context
                self.check(venue)
                socket = _Socket(self, venue, endpoint, raw, limit)
                self._sockets.add(socket)
            except asyncio.CancelledError:
                self.check(venue)
                raise
            except Exception as exc:
                self._socket_failure(venue, exc)
            finally:
                self._opening -= 1
                if dial is not None:
                    self._dials.discard(dial)
            try:
                yield socket
            except PublicTransportError as exc:
                if exc.reason in ("blocked", "rate_limited"):
                    self._block(venue, exc.reason)
                raise
        finally:
            if socket is not None:
                await socket.close()
                self._sockets.discard(socket)
            if entered_context is not None:
                try:
                    async with asyncio.timeout(self._close_timeout):
                        await entered_context.__aexit__(None, None, None)
                except Exception:
                    pass

    def _socket_failure(self, venue: str, exc: Exception) -> NoReturn:
        self.check(venue)
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
        code = getattr(getattr(exc, "rcvd", None), "code", None)
        sent_code = getattr(getattr(exc, "sent", None), "code", None)
        if code == 1009 or sent_code == 1009:
            self._terminate("exhausted")
            self.check()
        if (
            status is not None
            or code in (1002, 1003, 1008, 1013)
            or (isinstance(code, int) and 4000 <= code <= 4999)
        ):
            self._block(
                venue, "rate_limited" if status == 429 or code == 1013 else "blocked"
            )
        if isinstance(exc, PublicTransportError) and exc.reason in (
            "blocked",
            "rate_limited",
            "invalid_payload",
        ):
            self._block(venue, exc.reason)
        if isinstance(exc, PublicTransportError) and exc.reason in (
            "blocked",
            "rate_limited",
            "expired",
            "exhausted",
            "closed",
            "response_too_large",
            "invalid_payload",
            "network_error",
        ):
            raise PublicTransportError(exc.reason) from None
        raise PublicTransportError("network_error") from None

    async def _close_sockets(self) -> None:
        dials = tuple(self._dials)
        for dial in dials:
            dial.cancel()
        await asyncio.gather(*dials, return_exceptions=True)
        await asyncio.gather(*(socket.close() for socket in tuple(self._sockets)))

    async def close(self) -> None:
        if self._state == "open":
            self._state = "closed"
        if self._timer is not None:
            self._timer.cancel()
            await asyncio.gather(self._timer, return_exceptions=True)
        await self._close_sockets()
        if self._cleanup is not None:
            await self._cleanup
        self._retired = True


class _Socket:
    def __init__(
        self, owner: DisplayTransport, venue: str, endpoint: str, raw, limit: int
    ):
        self.owner, self.venue, self.endpoint = owner, venue, endpoint
        self.raw, self.limit = raw, limit
        self._iterator = raw.__aiter__()
        self._closing: asyncio.Task | None = None

    def __aiter__(self):
        return self

    def _check_open(self) -> None:
        self.owner.check(self.venue)
        if self._closing is not None:
            raise PublicTransportError("closed") from None

    async def __anext__(self):
        self._check_open()
        try:
            async with asyncio.timeout(self.owner.remaining_time()):
                payload = await anext(self._iterator)
            self._check_open()
            if not isinstance(payload, (str, bytes)) or len(payload) > self.limit:
                self.owner._terminate("exhausted")
                raise PublicTransportError("response_too_large")
            size = _size(payload)
            if size > self.limit:
                self.owner._terminate("exhausted")
                raise PublicTransportError("response_too_large")
            self.owner._charge(size)
            try:
                rejection = await _inspect_payload(payload, self.venue, stream=True)
            except (ValueError, UnicodeError, RecursionError):
                raise PublicTransportError("invalid_payload") from None
            self._check_open()
            if rejection is not None:
                self.owner._block(self.venue, rejection)
            return payload
        except StopAsyncIteration:
            self._check_open()
            raise
        except Exception as exc:
            self.owner._socket_failure(self.venue, exc)

    async def send(self, payload: str) -> None:
        self._check_open()
        if not isinstance(payload, str) or len(payload) > self.limit:
            raise PublicTransportError("blocked") from None
        try:
            body = payload.encode("utf-8")
            if len(body) > self.limit:
                raise ValueError
            TransportRequest("WS", self.endpoint, body)
            message = json.loads(body)
            if self.venue == "gemini":
                if (
                    set(message) != {"id", "method", "params"}
                    or message["id"] != "1"
                    or message["method"] != "SUBSCRIBE"
                    or not isinstance(message["params"], list)
                    or not message["params"]
                    or any(
                        not isinstance(topic, str)
                        or _GEMINI_TOPIC.fullmatch(topic) is None
                        for topic in message["params"]
                    )
                ):
                    raise ValueError
            else:
                operation = message.get("method", message.get("type", "")).lower()
                if operation not in ("subscribe", "unsubscribe", "ping", "pong"):
                    raise ValueError
        except (ValueError, AttributeError, TypeError, UnicodeError, RecursionError):
            raise PublicTransportError("blocked") from None
        await self.owner._pace(self.venue, "send")
        self._check_open()
        # Every outgoing application message spends the shared subscription budget,
        # including heartbeats, unsubscriptions and messages after reconnecting.
        self.owner._charge(len(body), subscription=True)
        try:
            async with asyncio.timeout(self.owner.remaining_time()):
                await self.raw.send(payload)
        except Exception as exc:
            self.owner._socket_failure(self.venue, exc)

    def start_close(self) -> asyncio.Task:
        if self._closing is None:
            self._closing = asyncio.create_task(self._close())
        return self._closing

    async def _close(self) -> None:
        try:
            async with asyncio.timeout(self.owner._close_timeout):
                await self.raw.close()
        except Exception:
            transport = getattr(self.raw, "transport", None)
            if transport is not None:
                transport.abort()
        finally:
            self.owner._sockets.discard(self)

    async def close(self) -> None:
        await join_owned(self.start_close())
