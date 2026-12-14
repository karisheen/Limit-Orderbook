"""Authored application bytes exercise the display authority without network access."""

import asyncio
from collections import deque
from contextlib import asynccontextmanager
import json
import socket
import ssl

import httpx
import pytest
from websockets.datastructures import Headers
from websockets.exceptions import InvalidStatus
from websockets.http11 import Response

from src.workstation import display_transport as display_module
from src.workstation import transport as transport_module
from src.workstation.adapters.base import TransportRequest
from src.workstation.display_transport import DisplayTransport
from src.workstation.transport import PublicTransportError, fetch_public


VENUES = ("kraken", "coinbase", "binance-us", "hyperliquid")
WS = {
    "kraken": "wss://ws.kraken.com/v2",
    "coinbase": "wss://advanced-trade-ws.coinbase.com",
    "binance-us": "wss://stream.binance.us:9443/stream",
    "hyperliquid": "wss://api.hyperliquid.xyz/ws",
}
METADATA = {
    "kraken": TransportRequest("GET", "https://api.kraken.com/0/public/AssetPairs"),
    "coinbase": TransportRequest(
        "GET",
        "https://api.coinbase.com/api/v3/brokerage/market/products?limit=100&offset=0",
    ),
    "binance-us": TransportRequest("GET", "https://api.binance.us/api/v3/exchangeInfo"),
    "hyperliquid": TransportRequest(
        "POST", "https://api.hyperliquid.xyz/info", b'{"type":"meta"}'
    ),
}
SUBSCRIBE = (
    '{"method":"subscribe","params":{"channel":"book","symbol":["BTC/USD"],"depth":10}}'
)


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError(
            "display policy tests must never open a network connection"
        )

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)


class Clock:
    """Timer registration is observable; advancing never polls wall-clock time."""

    def __init__(self):
        self.now = 100.0
        self.sleepers = {}
        self.changed = asyncio.Event()

    def __call__(self):
        return self.now

    async def sleep(self, delay):
        future = asyncio.get_running_loop().create_future()
        self.sleepers[future] = self.now + max(0, delay)
        self.changed.set()
        try:
            await future
        finally:
            self.sleepers.pop(future, None)
            self.changed.set()

    async def deadlines(self, expected):
        async def ready():
            while sorted(self.sleepers.values()) != pytest.approx(sorted(expected)):
                self.changed.clear()
                await self.changed.wait()

        await asyncio.wait_for(ready(), 1)

    def advance(self, now):
        assert now >= self.now
        self.now = now
        for future, deadline in tuple(self.sleepers.items()):
            if deadline <= now and not future.done():
                future.set_result(None)


class Socket:
    def __init__(self, *payloads, enter_error=None):
        self.incoming = asyncio.Queue()
        for payload in payloads:
            self.incoming.put_nowait(payload)
        self.enter_error = enter_error
        self.entered = asyncio.Event()
        self.allow_enter = asyncio.Event()
        self.allow_enter.set()
        self.closing = asyncio.Event()
        self.closed = asyncio.Event()
        self.allow_close = asyncio.Event()
        self.allow_close.set()
        self.close_cancelled = asyncio.Event()
        self.sent = []

    async def __aenter__(self):
        self.entered.set()
        await self.allow_enter.wait()
        if self.enter_error is not None:
            raise self.enter_error
        return self

    async def __aexit__(self, *exc):
        await self.close()

    def __aiter__(self):
        return self

    async def __anext__(self):
        payload = await self.incoming.get()
        if payload is None:
            raise StopAsyncIteration
        if isinstance(payload, Exception):
            raise payload
        return payload

    async def send(self, payload):
        self.sent.append(payload)

    async def close(self, *args, **kwargs):
        self.closing.set()
        try:
            await self.allow_close.wait()
        except asyncio.CancelledError:
            self.close_cancelled.set()
            raise
        self.closed.set()
        self.incoming.put_nowait(None)


class Connector:
    def __init__(self, *sockets):
        self.planned = deque(sockets)
        self.calls = []
        self.sockets = []

    def __call__(self, endpoint, **options):
        self.calls.append((endpoint, options))
        result = self.planned.popleft() if self.planned else Socket()
        self.sockets.append(result)
        return result


@asynccontextmanager
async def authority(venues=VENUES, *, connector=None, clock=None, **bounds):
    connector = connector if connector is not None else Connector()
    clock = clock if clock is not None else Clock()
    bounds.setdefault("paced", False)
    policy = DisplayTransport(
        venues, connector=connector, clock=clock, sleep=clock.sleep, **bounds
    )
    try:
        yield policy, connector, clock
    finally:
        await asyncio.wait_for(policy.close(), 1)


def client_for(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False)


PERPFINDER = TransportRequest(
    "GET", "https://perpfinder.com/api/data/funding-rates?asset=BTC&limit=1"
)


@pytest.mark.asyncio
async def test_perpfinder_requires_separate_opt_in_without_native_or_ws_authority():
    calls = []
    async with (
        authority() as (policy, connector, _),
        client_for(
            lambda request: calls.append(request) or httpx.Response(200, content=b"{}")
        ) as client,
    ):
        with pytest.raises(PublicTransportError, match="^blocked$"):
            policy.check("perpfinder")
        with (
            policy.http_scope(),
            pytest.raises(PublicTransportError, match="^blocked$"),
        ):
            await fetch_public(PERPFINDER, client=client)
        assert calls == []
        assert policy.status()["http_requests"] == 0
        assert connector.calls == []

    async with authority(perpfinder=True) as (policy, connector, _):
        policy.check("perpfinder")
        assert policy.venues == VENUES
        for endpoint in (
            "wss://perpfinder.com",
            "wss://perpfinder.com/api/data/funding-rates?asset=BTC&limit=1",
        ):
            with pytest.raises(PublicTransportError, match="^blocked$"):
                async with policy.connect(endpoint):
                    pytest.fail("funding reference admitted a socket")
        assert connector.calls == []
        assert policy.status()["attempts"] == 0

    with pytest.raises(ValueError, match="unsupported display venues"):
        DisplayTransport(("perpfinder",), perpfinder=True, connector=Connector())


@pytest.mark.parametrize("enabled", [None, 0, 1, "true"])
def test_perpfinder_opt_in_requires_a_boolean(enabled):
    with pytest.raises(ValueError, match="invalid funding reference authority"):
        DisplayTransport(VENUES, perpfinder=enabled, connector=Connector())


@pytest.mark.asyncio
@pytest.mark.parametrize("asset", ["BTC", "ETH", "bTc123", "A" * 32])
async def test_perpfinder_exact_get_preserves_bytes_and_charges_shared_budget(asset):
    calls = []
    payload = b'{"data":[{"rate":0.0001000}]}'
    request = TransportRequest(
        "GET", f"https://perpfinder.com/api/data/funding-rates?asset={asset}&limit=1"
    )

    def respond(actual):
        calls.append(actual)
        return httpx.Response(200, content=payload)

    async with (
        authority(perpfinder=True) as (policy, _, _),
        client_for(respond) as client,
    ):
        with policy.http_scope():
            assert await fetch_public(request, client=client, attempts=1) == payload
        assert len(calls) == policy.status()["http_requests"] == 1
        assert str(calls[0].url) == request.endpoint_id
        assert calls[0].method == "GET"
        assert calls[0].content == b""
        assert policy.status()["payload_bytes"] == len(payload)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "endpoint",
    [
        "http://perpfinder.com/api/data/funding-rates?asset=BTC&limit=1",
        "https://www.perpfinder.com/api/data/funding-rates?asset=BTC&limit=1",
        "https://perpfinder.com.evil.test/api/data/funding-rates?asset=BTC&limit=1",
        "https://PERPFINDER.com/api/data/funding-rates?asset=BTC&limit=1",
        "https://perpfinder.com./api/data/funding-rates?asset=BTC&limit=1",
        "https://perpfinder.com:443/api/data/funding-rates?asset=BTC&limit=1",
        "https://user@perpfinder.com/api/data/funding-rates?asset=BTC&limit=1",
        "https://perpfinder.com/api/data/funding-rates/?asset=BTC&limit=1",
        "https://perpfinder.com/api/data/../data/funding-rates?asset=BTC&limit=1",
        "https://perpfinder.com/api/data/%66unding-rates?asset=BTC&limit=1",
        "https://perpfinder.com/api/data/funding-rates",
        "https://perpfinder.com/api/data/funding-rates?limit=1",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC",
        "https://perpfinder.com/api/data/funding-rates?limit=1&asset=BTC",
        "https://perpfinder.com/api/data/funding-rates?asset=&limit=1",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC-USD&limit=1",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC_USD&limit=1",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC/USDC&limit=1",
        "https://perpfinder.com/api/data/funding-rates?asset=BTＣ&limit=1",
        "https://perpfinder.com/api/data/funding-rates?asset=%42TC&limit=1",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC+&limit=1",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC%0A&limit=1",
        "https://perpfinder.com/api/data/funding-rates?asset=" + "A" * 33 + "&limit=1",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC&limit=0",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC&limit=01",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC&limit=2",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC&limit=1&",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC&limit=1&asset=ETH",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC&limit=1&limit=1",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC&limit=1&symbol=BTC",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC&limit=1&api_key=secret",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC&limit=1#fragment",
        "https://perpfinder.com/api/data/funding-rates?asset=BTC&limit=1\n",
        "https://perpfinder.com/api/data/prices?asset=BTC&limit=1",
        "https://api.kraken.com/0/public/AssetPairs?asset=BTC&limit=1",
    ],
)
async def test_perpfinder_endpoint_variations_never_reach_io(endpoint):
    calls = []
    async with (
        authority(perpfinder=True) as (policy, _, _),
        client_for(
            lambda request: calls.append(request) or httpx.Response(200, content=b"{}")
        ) as client,
    ):
        with policy.http_scope(), pytest.raises((ValueError, PublicTransportError)):
            await fetch_public(TransportRequest("GET", endpoint), client=client)
        assert calls == []
        assert policy.status()["http_requests"] == policy.status()["payload_bytes"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method,body,headers",
    [
        ("POST", None, ()),
        ("POST", b"{}", ()),
        (
            "POST",
            b"asset=BTC&limit=1",
            (("content-type", "application/x-www-form-urlencoded"),),
        ),
        ("GET", b"{}", ()),
        ("GET", None, (("Authorization", "secret"),)),
        ("GET", None, (("X-API-Key", "secret"),)),
    ],
)
async def test_perpfinder_rejects_methods_bodies_and_credentials(method, body, headers):
    calls = []
    async with (
        authority(perpfinder=True) as (policy, _, _),
        client_for(
            lambda request: calls.append(request) or httpx.Response(200, content=b"{}")
        ) as client,
    ):
        with policy.http_scope(), pytest.raises((ValueError, PublicTransportError)):
            request = TransportRequest(method, PERPFINDER.endpoint_id, body, headers)
            await fetch_public(request, client=client)
        assert calls == []
        assert policy.status()["http_requests"] == policy.status()["payload_bytes"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status", [200, 301, 302, 307, 308, 401, 403, 404, 410, 429, 451]
)
async def test_perpfinder_refusal_is_terminal_without_redirect_or_native_revocation(
    status,
):
    calls = []
    payload = b'{"error":"authored-private-detail"}'

    def respond(request):
        calls.append(request)
        return httpx.Response(
            status,
            content=payload,
            headers={"Location": "https://api.kraken.com/0/public/AssetPairs"},
        )

    async with (
        authority(perpfinder=True) as (policy, connector, _),
        client_for(respond) as client,
    ):
        with policy.http_scope(), pytest.raises(PublicTransportError):
            await fetch_public(PERPFINDER, client=client)
        with pytest.raises(PublicTransportError, match="^blocked$"):
            policy.check("perpfinder")
        with (
            policy.http_scope(),
            pytest.raises(PublicTransportError, match="^blocked$"),
        ):
            await fetch_public(PERPFINDER, client=client)
        async with policy.connect(WS["hyperliquid"]):
            policy.check("hyperliquid")
        assert len(calls) == policy.status()["http_requests"] == 1
        assert len(connector.calls) == 1
        assert policy.status()["state"] == "open"
        assert policy.status()["blocked"] == {
            "perpfinder": "rate_limited" if status == 429 else "blocked"
        }
        assert policy.status()["payload_bytes"] == (
            len(payload) if status == 200 else 0
        )
        assert "authored-private-detail" not in json.dumps(policy.status())


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [b"null", b"1", b'{"broken":'])
async def test_perpfinder_invalid_envelope_latches_only_reference_denial(payload):
    async with (
        authority(perpfinder=True) as (policy, _, _),
        client_for(lambda request: httpx.Response(200, content=payload)) as client,
    ):
        with policy.http_scope(), pytest.raises(PublicTransportError):
            await fetch_public(PERPFINDER, client=client, attempts=1)
        with pytest.raises(PublicTransportError, match="^blocked$"):
            policy.check("perpfinder")
        policy.check("hyperliquid")
        assert policy.status()["blocked"] == {"perpfinder": "invalid_payload"}
        assert policy.status()["payload_bytes"] == len(payload)


@pytest.mark.asyncio
async def test_perpfinder_http_pacing_is_shared_across_assets():
    calls = []
    clock = Clock()

    def respond(request):
        calls.append(clock())
        return httpx.Response(200, content=b"{}")

    async with (
        authority(perpfinder=True, paced=True, clock=clock, duration_seconds=10) as (
            policy,
            _,
            _,
        ),
        client_for(respond) as client,
    ):
        with policy.http_scope():
            await fetch_public(PERPFINDER, client=client, attempts=1)
            pending = [
                asyncio.create_task(
                    fetch_public(
                        TransportRequest(
                            "GET",
                            f"https://perpfinder.com/api/data/funding-rates?asset={asset}&limit=1",
                        ),
                        client=client,
                        attempts=1,
                    )
                )
                for asset in ("ETH", "BTC")
            ]
            try:
                await clock.deadlines([101, 101, 110])
                assert calls == [100]
                clock.advance(101)
                await clock.deadlines([102, 110])
                assert calls == [100, 101]
                clock.advance(102)
                await asyncio.wait_for(asyncio.gather(*pending), 1)
                assert calls == [100, 101, 102]
            finally:
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)


@pytest.mark.asyncio
async def test_perpfinder_pacing_cannot_extend_the_native_display_deadline():
    calls = []
    async with (
        authority(perpfinder=True, paced=True, duration_seconds=1) as (
            policy,
            _,
            clock,
        ),
        client_for(
            lambda request: calls.append(request) or httpx.Response(200, content=b"{}")
        ) as client,
    ):
        async with policy.connect(WS["hyperliquid"]):
            with policy.http_scope():
                await fetch_public(PERPFINDER, client=client, attempts=1)
                pending = asyncio.create_task(
                    fetch_public(PERPFINDER, client=client, attempts=1)
                )
                try:
                    await clock.deadlines([101, 101])
                    clock.advance(101)
                    with pytest.raises(PublicTransportError, match="^expired$"):
                        await asyncio.wait_for(pending, 1)
                finally:
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
            assert len(calls) == policy.status()["http_requests"] == 1
            assert policy.status()["state"] == "expired"
            with pytest.raises(PublicTransportError, match="^expired$"):
                policy.check("perpfinder")


@pytest.mark.asyncio
@pytest.mark.parametrize("reference_first", [False, True])
async def test_perpfinder_and_native_http_share_request_exhaustion(reference_first):
    calls = []
    requests = (PERPFINDER, METADATA["hyperliquid"])
    if not reference_first:
        requests = requests[::-1]
    async with (
        authority(perpfinder=True, max_http_requests=1) as (policy, connector, _),
        client_for(
            lambda request: calls.append(request) or httpx.Response(200, content=b"{}")
        ) as client,
    ):
        with policy.http_scope():
            await fetch_public(requests[0], client=client, attempts=1)
            with pytest.raises(PublicTransportError, match="^exhausted$"):
                await fetch_public(requests[1], client=client, attempts=1)
        with pytest.raises(PublicTransportError, match="^exhausted$"):
            async with policy.connect(WS["hyperliquid"]):
                pytest.fail("shared HTTP exhaustion admitted a native socket")
        assert len(calls) == policy.status()["http_requests"] == 1
        assert connector.calls == []
        assert policy.status()["state"] == "exhausted"


@pytest.mark.asyncio
async def test_perpfinder_and_native_socket_share_application_byte_exhaustion():
    connector = Connector(Socket(b"{}"))
    async with (
        authority(perpfinder=True, max_payload_bytes=3, connector=connector) as (
            policy,
            _,
            _,
        ),
        client_for(lambda request: httpx.Response(200, content=b"{}")) as client,
    ):
        async with policy.connect(WS["hyperliquid"]) as ws:
            assert await anext(ws) == b"{}"
            with (
                policy.http_scope(),
                pytest.raises(PublicTransportError, match="^exhausted$"),
            ):
                await fetch_public(PERPFINDER, client=client, attempts=1)
            assert policy.status()["payload_bytes"] == 2
            assert policy.status()["http_requests"] == 1
            assert policy.status()["state"] == "exhausted"
            with pytest.raises(PublicTransportError, match="^exhausted$"):
                policy.check("perpfinder")


GEMINI_WS = "wss://ws.gemini.com"
GEMINI_SYMBOLS = TransportRequest("GET", "https://api.gemini.com/v1/symbols")
GEMINI_SUBSCRIBE = '{"id":"1","method":"SUBSCRIBE","params":["btcusd@bookTicker"]}'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path,payload",
    [
        ("/v1/symbols", b'["btcusd","ethusd"]'),
        ("/v1/symbols/details/BTCUSD", b'{"symbol":"BTCUSD","status":"open"}'),
        *[
            (f"/v2/candles/BTCUSD/{interval}", b"[[1700000000000,1,2,1,2,3]]")
            for interval in ("1m", "5m", "15m", "30m", "1h", "6h")
        ],
    ],
)
async def test_gemini_exact_public_get_preserves_arrays_and_charges(path, payload):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, content=payload)

    async with (
        authority(("gemini",)) as (policy, _, _),
        client_for(respond) as client,
    ):
        with policy.http_scope():
            result = await fetch_public(
                TransportRequest("GET", "https://api.gemini.com" + path),
                client=client,
            )
        assert result == payload
        assert len(calls) == policy.status()["http_requests"] == 1
        assert policy.status()["payload_bytes"] == len(payload)
        assert calls[0].method == "GET"
        assert not calls[0].url.query


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "endpoint",
    [
        "https://api.gemini.com/v1/symbols?",
        "https://api.gemini.com/v1/symbols?symbol=BTCUSD",
        "https://api.gemini.com/v1/symbols/details/BTCUSD?limit=1",
        "https://api.gemini.com/v1/symbols/details/btcusd",
        "https://api.gemini.com/v1/symbols/details/BTC-USD",
        "https://api.gemini.com/v1/symbols/details/" + "A" * 33,
        "https://api.gemini.com/v1/symbols/details/",
        "https://api.gemini.com/v1/symbols/details/%42TCUSD",
        "https://api.gemini.com/v1/symbols/details/../balances",
        "https://api.gemini.com/v1/symbols/details/BTCUSD/",
        "https://api.gemini.com/v2/candles/BTCUSD/1d",
        "https://api.gemini.com/v2/candles/BTCUSD/1m?limit=1",
        "https://api.gemini.com/v1/book/BTCUSD",
        "https://api.gemini.com/v1/trades/BTCUSD",
        "https://api.gemini.com/v1/balances",
        "https://api.gemini.com/v1/orders",
        "https://api.gemini.com:443/v1/symbols",
        "https://api.gemini.com.evil.example/v1/symbols",
        "https://api.sandbox.gemini.com/v1/symbols",
    ],
)
async def test_gemini_http_path_denial_precedes_io_and_charges(endpoint):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, content=b"[]")

    async with (
        authority(("gemini",)) as (policy, _, _),
        client_for(respond) as client,
    ):
        with policy.http_scope(), pytest.raises((ValueError, PublicTransportError)):
            await fetch_public(TransportRequest("GET", endpoint), client=client)
        assert calls == []
        assert policy.status()["http_requests"] == 0
        assert policy.status()["payload_bytes"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method,body", [("POST", None), ("POST", b"{}"), ("GET", b"{}")]
)
async def test_gemini_http_never_accepts_a_body_or_post(method, body):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, content=b"[]")

    async with (
        authority(("gemini",)) as (policy, _, _),
        client_for(respond) as client,
    ):
        with policy.http_scope(), pytest.raises((ValueError, PublicTransportError)):
            await fetch_public(
                TransportRequest(method, GEMINI_SYMBOLS.endpoint_id, body),
                client=client,
            )
        assert calls == []
        assert policy.status()["http_requests"] == 0
        assert policy.status()["payload_bytes"] == 0


@pytest.mark.asyncio
async def test_gemini_requires_explicit_venue_authority_for_both_transports():
    async with authority() as (policy, connector, _):
        with pytest.raises(PublicTransportError, match="^blocked$"):
            await policy.before_http(GEMINI_SYMBOLS)
        with pytest.raises(PublicTransportError, match="^blocked$"):
            async with policy.connect(GEMINI_WS):
                pytest.fail("Gemini was implicitly authorized")
        assert connector.calls == []
        assert policy.status()["attempts"] == policy.status()["http_requests"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "endpoint",
    [
        GEMINI_WS + "/",
        GEMINI_WS + "?",
        GEMINI_WS + "?streams=btcusd@bookTicker",
        GEMINI_WS + "/v1/marketdata/btcusd",
        GEMINI_WS + ":443",
        "wss://ws.gemini.com.evil.example",
        "wss://api.gemini.com",
    ],
)
async def test_gemini_ws_endpoint_is_exact_before_dial(endpoint):
    async with authority(("gemini",)) as (policy, connector, _):
        with pytest.raises(PublicTransportError, match="^blocked$"):
            async with policy.connect(endpoint):
                pytest.fail("noncanonical Gemini endpoint opened")
        assert connector.calls == []
        assert policy.status()["attempts"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message",
    [
        {
            "id": "1",
            "method": "SUBSCRIBE",
            "params": ["btcusd@bookTicker", "ethusd@bookTicker"],
        },
        {"id": "1", "method": "SUBSCRIBE", "params": ["btcusd@depth20"]},
        {"id": "1", "method": "SUBSCRIBE", "params": ["btcusd@trade"]},
    ],
)
async def test_gemini_public_ws_topics_preserve_ack_and_shared_charges(message):
    payload = json.dumps(message)
    acknowledgement = b'{"id":"1","status":200}'
    connector = Connector(Socket(acknowledgement))
    async with authority(("gemini",), connector=connector) as (policy, _, _):
        async with policy.connect(GEMINI_WS) as ws:
            await ws.send(payload)
            assert await anext(ws) == acknowledgement
            assert connector.sockets[0].sent == [payload]
            assert policy.status()["subscriptions"] == 1
            assert policy.status()["payload_bytes"] == (
                len(payload) + len(acknowledgement)
            )
            assert connector.calls[0][1]["ping_interval"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        '{"method":"ping"}',
        '{"method":"pong"}',
        '{"id":"1","method":"UNSUBSCRIBE","params":["btcusd@trade"]}',
        '{"id":"1","method":"subscribe","params":["btcusd@trade"]}',
        '{"id":1,"method":"SUBSCRIBE","params":["btcusd@trade"]}',
        '{"id":"1","type":"subscribe","params":["btcusd@trade"]}',
        '{"id":"1","method":"SUBSCRIBE","params":[]}',
        '{"id":"1","method":"SUBSCRIBE","params":"btcusd@trade"}',
        '{"id":"1","method":"SUBSCRIBE","params":[null]}',
        '{"id":"1","method":"SUBSCRIBE","params":["BTCUSD@trade"]}',
        '{"id":"1","method":"SUBSCRIBE","params":["btc-usd@trade"]}',
        '{"id":"1","method":"SUBSCRIBE","params":["btcusd@depth"]}',
        '{"id":"1","method":"SUBSCRIBE","params":["btcusd@depth20@100ms"]}',
        '{"id":"1","method":"SUBSCRIBE","params":["btcusd@bookTicker","orders"]}',
        '{"id":"1","method":"SUBSCRIBE","params":["btcusd@trade"],"type":"subscribe"}',
        '{"id":"1","method":"SUBSCRIBE","params":["btcusd@trade"],'
        '"subscription":{"type":"l2Book"}}',
        '{"id":"1","method":"SUBSCRIBE","params":["' + "a" * 33 + '@trade"]}',
        '{"id":"1","method":"SUBSCRIBE","params":["btcusd@trade"],'
        '"params":["balances"]}',
    ],
)
async def test_gemini_ws_rejects_unsafe_envelopes_without_writes_or_charges(payload):
    async with authority(("gemini",)) as (policy, connector, _):
        async with policy.connect(GEMINI_WS) as ws:
            before = policy.status()
            with pytest.raises(PublicTransportError, match="^blocked$"):
                await ws.send(payload)
            assert connector.sockets[0].sent == []
            assert policy.status()["subscriptions"] == before["subscriptions"] == 0
            assert policy.status()["payload_bytes"] == before["payload_bytes"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload,reason",
    [
        (b'{"result":"error","reason":"authored-private-detail"}', "blocked"),
        (b'{"id":"1","status":403}', "blocked"),
        (b'{"id":"1","status":429}', "rate_limited"),
        (b'{"id":"1","status":500}', "blocked"),
        (b'{"id":"1","status":"200"}', "blocked"),
        (b'{"id":"1","status":200.0}', "blocked"),
        (b'{"type":"error"}', "blocked"),
        (b'{"error":"authored-private-detail"}', "blocked"),
        (b"[]", "invalid_payload"),
    ],
)
async def test_gemini_ws_refusal_is_terminal_only_for_gemini(payload, reason):
    connector = Connector(Socket(payload), Socket(b"{}"))
    async with authority(("gemini", "kraken"), connector=connector) as (policy, _, _):
        async with (
            policy.connect(GEMINI_WS) as gemini,
            policy.connect(WS["kraken"]) as kraken,
        ):
            with pytest.raises(PublicTransportError, match="^blocked$"):
                await anext(gemini)
            assert await anext(kraken) == b"{}"
            with pytest.raises(PublicTransportError, match="^blocked$"):
                await policy.before_http(GEMINI_SYMBOLS)
            with pytest.raises(PublicTransportError, match="^blocked$"):
                async with policy.connect(GEMINI_WS):
                    pytest.fail("Gemini refusal was retried")
            assert policy.status()["state"] == "open"
            assert policy.status()["blocked"] == {"gemini": reason}
            assert policy.status()["attempts"] == len(connector.calls) == 2
            assert policy.status()["payload_bytes"] == len(payload) + 2
            assert "authored-private-detail" not in json.dumps(policy.status())


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 301, 302, 307, 401, 403, 404, 410, 429, 451])
async def test_gemini_http_refusal_never_retries_or_redirects(status):
    calls = []
    payload = b'{"result":"error","reason":"authored-private-detail"}'

    def respond(request):
        calls.append(request)
        return httpx.Response(
            status,
            content=payload,
            headers={"Location": "https://api.gemini.com/v1/symbols/details/BTCUSD"},
        )

    async with (
        authority(("gemini", "kraken")) as (policy, connector, _),
        client_for(respond) as client,
    ):
        with policy.http_scope(), pytest.raises(PublicTransportError):
            await fetch_public(GEMINI_SYMBOLS, client=client)
        with policy.http_scope(), pytest.raises(PublicTransportError):
            await fetch_public(GEMINI_SYMBOLS, client=client)
        with pytest.raises(PublicTransportError):
            async with policy.connect(GEMINI_WS):
                pytest.fail("HTTP refusal admitted a Gemini socket")
        async with policy.connect(WS["kraken"]):
            policy.check("kraken")
        assert len(calls) == policy.status()["http_requests"] == 1
        assert len(connector.calls) == policy.status()["attempts"] == 1
        assert policy.status()["payload_bytes"] == (
            len(payload) if status == 200 else 0
        )
        assert policy.status()["blocked"] == {
            "gemini": "rate_limited" if status == 429 else "blocked"
        }
        assert "authored-private-detail" not in json.dumps(policy.status())


@pytest.mark.asyncio
async def test_gemini_http_pacing_is_one_second_across_catalog_and_candles():
    calls = []
    clock = Clock()

    def respond(request):
        calls.append((str(request.url), clock()))
        return httpx.Response(200, content=b"[]")

    async with (
        authority(("gemini",), paced=True, clock=clock, duration_seconds=10) as (
            policy,
            _,
            _,
        ),
        client_for(respond) as client,
    ):
        with policy.http_scope():
            await fetch_public(GEMINI_SYMBOLS, client=client)
            pending = [
                asyncio.create_task(
                    fetch_public(
                        TransportRequest("GET", "https://api.gemini.com" + path),
                        client=client,
                    )
                )
                for path in ("/v1/symbols/details/BTCUSD", "/v2/candles/BTCUSD/1m")
            ]
            try:
                await clock.deadlines([101, 101, 110])
                assert len(calls) == 1
                clock.advance(101)
                await clock.deadlines([102, 110])
                assert len(calls) == 2
                clock.advance(102)
                await asyncio.wait_for(asyncio.gather(*pending), 1)
                assert [started for _, started in calls] == [100, 101, 102]
                assert policy.status()["http_requests"] == 3
                assert policy.status()["payload_bytes"] == 6
            finally:
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("budget", ["bytes", "subscriptions"])
async def test_gemini_uses_existing_shared_byte_and_subscription_ceilings(budget):
    acknowledgement = b'{"id":"1","status":200}'
    bounds = (
        {
            "max_payload_bytes": len(acknowledgement)
            + len(GEMINI_SUBSCRIBE)
            + len(SUBSCRIBE)
        }
        if budget == "bytes"
        else {"max_subscriptions": 2}
    )
    async with authority(
        ("gemini", "kraken"),
        connector=Connector(Socket(acknowledgement), Socket()),
        **bounds,
    ) as (policy, connector, _):
        async with (
            policy.connect(GEMINI_WS) as gemini,
            policy.connect(WS["kraken"]) as kraken,
        ):
            await gemini.send(GEMINI_SUBSCRIBE)
            assert await anext(gemini) == acknowledgement
            await kraken.send(SUBSCRIBE)
            before = policy.status()
            with pytest.raises(PublicTransportError, match="^exhausted$"):
                await gemini.send(GEMINI_SUBSCRIBE)
            assert connector.sockets[0].sent == [GEMINI_SUBSCRIBE]
            assert connector.sockets[1].sent == [SUBSCRIBE]
            assert policy.status()["state"] == "exhausted"
            assert policy.status()["subscriptions"] == before["subscriptions"] == 2
            assert policy.status()["payload_bytes"] == before["payload_bytes"]


@pytest.mark.asyncio
async def test_gemini_refusal_fields_do_not_expand_other_venue_envelopes():
    payload = b'{"result":"error","status":403}'
    async with authority(("kraken",), connector=Connector(Socket(payload))) as (
        policy,
        _,
        _,
    ):
        async with policy.connect(WS["kraken"]) as ws:
            assert await anext(ws) == payload
            assert policy.status()["blocked"] == {}
            assert policy.status()["payload_bytes"] == len(payload)


@pytest.mark.parametrize("venues", [(), ("kraken", "kraken"), ("bybit",), ("Kraken",)])
def test_venue_scope_is_validated_before_io(venues):
    connector = Connector()
    with pytest.raises(ValueError):
        DisplayTransport(venues, connector=connector)
    assert connector.calls == []


@pytest.mark.parametrize("duration", [0, -1, 28801])
def test_duration_cannot_disable_or_extend_the_window(duration):
    with pytest.raises(ValueError):
        DisplayTransport(("kraken",), duration_seconds=duration, connector=Connector())


@pytest.mark.parametrize(
    "bounds",
    [
        {"max_connections": 11},
        {"max_attempts": 121},
        {"max_subscriptions": 961},
        {"max_subscriptions": 0},
        {"max_subscriptions": True},
        {"max_http_requests": 241},
        {"max_payload_bytes": 268435457},
        {"max_message_bytes": 8388609},
        {"max_connections": 0},
    ],
)
def test_test_bounds_cannot_relax_production_ceilings(bounds):
    with pytest.raises(ValueError):
        DisplayTransport(("kraken",), connector=Connector(), **bounds)


def test_unpaced_public_transport_is_not_an_operator_escape():
    with pytest.raises(ValueError):
        DisplayTransport(("kraken",), paced=False)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "endpoint",
    [
        WS["coinbase"],
        "wss://ws.kraken.com.evil.example/v2",
        "wss://ws.kraken.com/v1",
        "wss://ws.kraken.com:444/v2",
        "wss://ws.kraken.com/v2?redirect=https://evil.example",
        "wss://stream.binance.com:9443/stream",
    ],
)
async def test_ws_scope_rejection_precedes_connector(endpoint):
    async with authority(("kraken",)) as (policy, connector, _):
        with pytest.raises((PublicTransportError, ValueError)):
            async with policy.connect(endpoint):
                pytest.fail("unapproved endpoint opened")
        assert connector.calls == []
        assert policy.status()["attempts"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "public_request",
    [
        METADATA["coinbase"],
        TransportRequest(
            "GET", "https://api.kraken.com.evil.example/0/public/AssetPairs"
        ),
        TransportRequest(
            "GET", "https://api.kraken.com/0/public/Depth?pair=XBTUSD&count=10"
        ),
        TransportRequest("GET", "https://api.kraken.com/0/public/Trades?pair=XBTUSD"),
        TransportRequest("GET", "https://api.kraken.com/0/private/Balance"),
        TransportRequest("POST", "https://api.kraken.com/0/public/AssetPairs", b"{}"),
    ],
)
async def test_http_scope_rejection_precedes_request_and_forbids_rest_fallback(
    public_request,
):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, content=b"{}")

    async with authority(("kraken",)) as (policy, _, _), client_for(respond) as client:
        with policy.http_scope(), pytest.raises((PublicTransportError, ValueError)):
            await fetch_public(public_request, client=client)
        assert calls == []
        assert policy.status()["http_requests"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("venue", VENUES)
async def test_named_native_metadata_and_ws_endpoints_are_usable(venue):
    calls = []
    raw = b' {"authored":1.2300}\n'

    def respond(request):
        calls.append(request)
        return httpx.Response(200, content=raw)

    async with (
        authority((venue,)) as (policy, connector, _),
        client_for(respond) as client,
    ):
        with policy.http_scope():
            assert await fetch_public(METADATA[venue], client=client) == raw
        async with policy.connect(WS[venue]):
            assert policy.status()["connections"] == 1
        assert len(calls) == len(connector.calls) == 1
        assert connector.calls[0][0] == WS[venue]
        assert policy.status()["connections"] == 0


@pytest.mark.asyncio
async def test_http_and_multiple_sockets_share_bytes_and_counters():
    raw = b'{"value":1.0000}'
    text = '{"symbol":"\u00e9"}'
    binary = b'{"price":"2.50"}'
    connector = Connector(Socket(text), Socket(binary))
    async with (
        authority(connector=connector) as (policy, _, _),
        client_for(lambda request: httpx.Response(200, content=raw)) as client,
    ):
        with policy.http_scope():
            assert await fetch_public(METADATA["kraken"], client=client) == raw
        async with (
            policy.connect(WS["kraken"]) as book,
            policy.connect(WS["coinbase"]) as quote,
        ):
            assert await anext(aiter(book)) == text
            assert await anext(aiter(quote)) == binary
            status = policy.status()
            assert status["payload_bytes"] == len(raw) + len(text.encode()) + len(
                binary
            )
            assert status["connections"] == status["attempts"] == 2
            assert status["http_requests"] == 1
            await book.send(SUBSCRIBE)
            await book.send(SUBSCRIBE.replace('"book"', '"trade"'))
            assert policy.status()["subscriptions"] == 2
            assert connector.sockets[0].sent == [
                SUBSCRIBE,
                SUBSCRIBE.replace('"book"', '"trade"'),
            ]
            status_text = json.dumps(policy.status(), ensure_ascii=False)
            assert all(
                detail not in status_text
                for detail in ("1.0000", "\u00e9", "2.50", "subscribe")
            )
        assert policy.status()["connections"] == 0
        assert policy.status()["attempts"] == 2


@pytest.mark.asyncio
async def test_pending_handshake_reserves_the_shared_connection_slot():
    socket = Socket()
    socket.allow_enter.clear()
    connector = Connector(socket)
    established = asyncio.Event()
    release = asyncio.Event()

    async with authority(connector=connector, max_connections=1) as (policy, _, _):

        async def hold():
            async with policy.connect(WS["kraken"]) as ws:
                await ws.send(SUBSCRIBE)
                established.set()
                await release.wait()

        first = asyncio.create_task(hold())
        try:
            await asyncio.wait_for(socket.entered.wait(), 1)
            assert policy.status()["opening"] == 1
            assert policy.status()["connections"] == 0
            assert len(connector.calls) == policy.status()["attempts"] == 1
            with pytest.raises(PublicTransportError, match="^exhausted$"):
                async with policy.connect(WS["coinbase"]):
                    pytest.fail("concurrent handshake exceeded connection cap")
            assert len(connector.calls) == policy.status()["attempts"] == 1
            assert policy.status()["opening"] == 1
            assert policy.status()["connections"] == 0
            assert policy.status()["state"] == "open"
            assert policy.status()["blocked"] == {}
            assert not socket.closing.is_set()
            socket.allow_enter.set()
            await asyncio.wait_for(established.wait(), 1)
            assert policy.status()["opening"] == 0
            assert policy.status()["connections"] == 1
            assert len(connector.calls) == policy.status()["attempts"] == 1
            assert not socket.closing.is_set()
        finally:
            socket.allow_enter.set()
            release.set()
            results = await asyncio.wait_for(
                asyncio.gather(first, return_exceptions=True), 1
            )
        assert results == [None]
        assert socket.sent == [SUBSCRIBE]
        assert socket.closed.is_set()
        assert policy.status()["opening"] == 0
        assert policy.status()["connections"] == 0
        assert len(connector.calls) == policy.status()["attempts"] == 1


@pytest.mark.asyncio
async def test_connection_capacity_refusal_preserves_owners_and_reusable_slots():
    book_payload = b'{"book":1}'
    quote_payload = b'{"quote":2}'
    connector = Connector(Socket(book_payload), Socket(quote_payload), Socket())
    async with authority(connector=connector, max_connections=2) as (policy, _, _):
        async with policy.connect(WS["kraken"]) as book:
            async with policy.connect(WS["coinbase"]) as quote:
                with pytest.raises(PublicTransportError, match="^exhausted$"):
                    async with policy.connect(WS["binance-us"]):
                        pytest.fail("active owners exceeded connection cap")
                assert policy.status()["state"] == "open"
                assert policy.status()["connections"] == 2
                assert policy.status()["attempts"] == len(connector.calls) == 2
                assert policy.status()["blocked"] == {}
                assert all(not socket.closing.is_set() for socket in connector.sockets)
                assert await anext(aiter(book)) == book_payload
                assert await anext(aiter(quote)) == quote_payload
                await book.send(SUBSCRIBE)
                assert connector.sockets[0].sent == [SUBSCRIBE]
            assert policy.status()["connections"] == 1
            async with policy.connect(WS["binance-us"]):
                assert policy.status()["connections"] == 2
                assert policy.status()["attempts"] == len(connector.calls) == 3
                assert policy.status()["state"] == "open"
                assert not connector.sockets[0].closing.is_set()
        assert policy.status()["connections"] == 0


@pytest.mark.asyncio
async def test_failed_concurrent_dials_are_charged_without_refund_or_fallback():
    connector = Connector(
        *(Socket(enter_error=OSError("authored dial failure")) for _ in range(3))
    )
    async with authority(connector=connector, max_attempts=2) as (policy, _, _):

        async def dial(venue):
            async with policy.connect(WS[venue]):
                pytest.fail("failed dial yielded a socket")

        results = await asyncio.gather(
            *(dial(venue) for venue in VENUES), return_exceptions=True
        )
        assert all(isinstance(result, PublicTransportError) for result in results)
        assert len(connector.calls) == policy.status()["attempts"] == 2
        assert policy.status()["opening"] == 0
        assert policy.status()["connections"] == 0
        assert policy.status()["state"] == "exhausted"
        assert policy.status()["http_requests"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("rejected_venue", ["coinbase", "hyperliquid"])
async def test_http_count_exhaustion_is_shared_with_websocket_authority(rejected_venue):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, content=b"{}")

    async with (
        authority(max_http_requests=1) as (policy, connector, _),
        client_for(respond) as client,
    ):
        with policy.http_scope():
            assert await fetch_public(METADATA["kraken"], client=client) == b"{}"
            with pytest.raises(PublicTransportError):
                await fetch_public(METADATA[rejected_venue], client=client)
        with pytest.raises(PublicTransportError):
            async with policy.connect(WS["hyperliquid"]):
                pytest.fail("exhausted authority opened a socket")
        assert len(calls) == policy.status()["http_requests"] == 1
        assert connector.calls == []
        assert policy.status()["state"] == "exhausted"
        assert policy.status()["payload_bytes"] == 2
        assert policy.status()["attempts"] == policy.status()["subscriptions"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403, 404, 410, 429, 451])
async def test_http_refusal_latches_across_http_and_ws_without_retries(status):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(
            status, headers={"Retry-After": "0"}, content=b"private-provider-detail"
        )

    async with authority() as (policy, connector, _), client_for(respond) as client:
        with policy.http_scope():
            for _ in range(2):
                with pytest.raises(PublicTransportError):
                    await fetch_public(METADATA["kraken"], client=client, attempts=3)
        with pytest.raises(PublicTransportError):
            async with policy.connect(WS["kraken"]):
                pytest.fail("provider denial was forgotten across channels")
        assert len(calls) == policy.status()["http_requests"] == 1
        assert connector.calls == []
        assert "kraken" in policy.status()["blocked"]
        assert "private-provider-detail" not in json.dumps(policy.status())
        async with policy.connect(WS["coinbase"]):
            assert policy.status()["connections"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403, 404, 410, 429, 451])
async def test_ws_handshake_refusal_latches_before_other_channel_attempts(status):
    refusal = InvalidStatus(
        Response(status, "private-status", Headers(), b"private-body")
    )
    connector = Connector(Socket(enter_error=refusal))
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, content=b"{}")

    async with (
        authority(connector=connector) as (policy, _, _),
        client_for(respond) as client,
    ):
        for _ in range(2):
            with pytest.raises(PublicTransportError):
                async with policy.connect(WS["kraken"]):
                    pytest.fail("refused connection yielded")
        with policy.http_scope(), pytest.raises(PublicTransportError):
            await fetch_public(METADATA["kraken"], client=client)
        assert len(connector.calls) == policy.status()["attempts"] == 1
        assert calls == []
        assert "kraken" in policy.status()["blocked"]
        assert "private" not in json.dumps(policy.status())


@pytest.mark.asyncio
async def test_application_byte_ceiling_is_one_budget_across_channels():
    ws_payload = b" {} "
    http_payload = b"{}\r\n"
    connector = Connector(Socket(ws_payload), Socket())
    async with (
        authority(connector=connector, max_payload_bytes=7) as (policy, _, _),
        client_for(lambda request: httpx.Response(200, content=http_payload)) as client,
    ):
        async with (
            policy.connect(WS["kraken"]) as ws,
            policy.connect(WS["coinbase"]) as idle,
        ):
            assert await anext(aiter(ws)) == ws_payload
            assert policy.status()["payload_bytes"] == 4
            assert policy.status()["state"] == "open"
            with (
                policy.http_scope(),
                pytest.raises(PublicTransportError, match="^exhausted$"),
            ):
                await fetch_public(METADATA["coinbase"], client=client)
            assert policy.status()["state"] == "exhausted"
            assert policy.status()["payload_bytes"] == 4
            assert policy.status()["http_requests"] == 1
            assert policy.status()["blocked"] == {}
            for socket in connector.sockets:
                await asyncio.wait_for(socket.closed.wait(), 1)
            for owner in (ws, idle):
                with pytest.raises(PublicTransportError, match="^exhausted$"):
                    await owner.send(SUBSCRIBE)
            assert policy.status()["payload_bytes"] == 4
            assert policy.status()["subscriptions"] == 0
        assert policy.status()["connections"] == 0
        assert all(socket.sent == [] for socket in connector.sockets)


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [b"1234", b"null", b"true", b'"authored"'])
async def test_scalar_ws_envelope_is_rejected_before_any_update(payload):
    connector = Connector(Socket(payload, b'{"price":"2.50"}'))
    async with authority(connector=connector) as (policy, _, _):
        async with policy.connect(WS["kraken"]) as ws:
            with pytest.raises(PublicTransportError, match="^blocked$"):
                await asyncio.wait_for(anext(aiter(ws)), 1)
        assert policy.status()["blocked"]["kraken"] == "invalid_payload"
        assert connector.sockets[0].closed.is_set()
        with pytest.raises(PublicTransportError):
            async with policy.connect(WS["kraken"]):
                pytest.fail("scalar envelope rejection was forgotten")
        assert len(connector.calls) == policy.status()["attempts"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [b"12345", "\u00e9\u00e9\u00e9"])
async def test_ws_application_message_limit_uses_bytes_not_characters(payload):
    connector = Connector(Socket(payload))
    async with authority(connector=connector, max_message_bytes=4) as (policy, _, _):
        async with policy.connect(WS["kraken"]) as ws:
            with pytest.raises(PublicTransportError):
                await anext(aiter(ws))
        assert policy.status()["payload_bytes"] <= 4
        assert connector.sockets[0].closed.is_set()


class Chunks(httpx.AsyncByteStream):
    def __init__(self, *chunks):
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk

    async def aclose(self):
        self.closed = True


@pytest.mark.asyncio
async def test_http_stream_overrun_is_bounded_without_trusting_content_length():
    stream = Chunks(b"1234", b"5678", b"unconsumed")
    async with (
        authority(max_message_bytes=6) as (policy, _, _),
        client_for(
            lambda request: httpx.Response(
                200, headers={"Content-Length": "1"}, stream=stream
            )
        ) as client,
    ):
        with policy.http_scope(), pytest.raises(PublicTransportError):
            await fetch_public(METADATA["kraken"], client=client)
        assert stream.closed
        assert policy.status()["payload_bytes"] <= 6
        assert policy.status()["http_requests"] == 1
        assert not client.is_closed


@pytest.mark.asyncio
async def test_hour_of_five_second_candle_polls_keeps_native_socket_until_deadline():
    async with authority(duration_seconds=3600) as (policy, connector, clock):
        async with policy.connect(WS["coinbase"]):
            await clock.deadlines([3700])
            candles = TransportRequest(
                "GET",
                METADATA["coinbase"].endpoint_id.split("?")[0] + "/BTC-USD/candles",
            )
            for tick in range(100, 3700, 5):
                clock.advance(tick)
                await policy.before_http(candles)
                policy.http_chunk(candles, 4096, 0)
            status = policy.status()
            assert status["http_requests"] == 720
            assert status["connections"] == 1
            assert status["remaining_seconds"] == 5
            clock.advance(3700)
            await asyncio.wait_for(connector.sockets[0].closed.wait(), 1)
            assert policy.status()["state"] == "expired"


@pytest.mark.asyncio
async def test_long_display_releases_old_traffic_not_deadline_or_denials():
    charge = len(SUBSCRIBE.encode()) + 2
    async with (
        authority(
            duration_seconds=28800,
            max_http_requests=1,
            max_attempts=1,
            max_subscriptions=1,
            max_payload_bytes=charge,
        ) as (policy, connector, clock),
        client_for(lambda request: httpx.Response(200, content=b"{}")) as client,
    ):
        with pytest.raises(PublicTransportError, match="blocked"):
            policy.http_status(METADATA["coinbase"], 403)
        with policy.http_scope():
            for start in (100, 1001, 1902, 28899):
                clock.advance(start)
                async with policy.connect(WS["kraken"]) as ws:
                    await ws.send(SUBSCRIBE)
                    assert (
                        await fetch_public(METADATA["kraken"], client=client) == b"{}"
                    )
                with pytest.raises(PublicTransportError, match="blocked"):
                    await policy.before_http(METADATA["coinbase"])
        status = policy.status()
        assert status["attempts"] == status["http_requests"] == 4
        assert status["subscriptions"] == 4
        assert status["payload_bytes"] == charge * 4
        assert status["remaining_seconds"] == 1
        clock.advance(28900)
        with pytest.raises(PublicTransportError, match="expired"):
            async with policy.connect(WS["kraken"]):
                pytest.fail("a traffic window renewed the operator deadline")
        assert len(connector.calls) == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("lane", ["http", "dial", "bytes", "subscriptions"])
async def test_rolling_limits_do_not_reset_on_a_window_boundary(lane):
    async with authority(
        duration_seconds=3600,
        max_attempts=2,
        max_http_requests=2,
        max_subscriptions=2 if lane == "subscriptions" else 960,
        max_payload_bytes=(3 if lane == "subscriptions" else 2)
        * len(SUBSCRIBE.encode()),
    ) as (policy, connector, clock):
        async with policy.connect(WS["kraken"]) as ws:
            for when in (999.5, 1000.5):
                clock.advance(when)
                await policy.before_http(METADATA["coinbase"])
                await ws.send(SUBSCRIBE)
            async with policy.connect(WS["coinbase"]):
                pass
            # The original dial ages out; the two recent HTTP and WS charges do not.
            clock.advance(1001)
            async with policy.connect(WS["kraken"]):
                pass
            with pytest.raises(PublicTransportError, match="exhausted"):
                if lane == "http":
                    await policy.before_http(METADATA["kraken"])
                elif lane == "dial":
                    async with policy.connect(WS["kraken"]):
                        pytest.fail("extra dial")
                else:
                    await ws.send(SUBSCRIBE)
            assert len(connector.calls) == 3
            assert len(connector.sockets[0].sent) == 2
            assert policy.status()["http_requests"] == 2
            assert policy.status()["subscriptions"] == 2
            assert policy.status()["payload_bytes"] == 2 * len(SUBSCRIBE.encode())
            clock.advance(2100)
            with pytest.raises(PublicTransportError, match="exhausted"):
                await policy.before_http(METADATA["coinbase"])


@pytest.mark.asyncio
async def test_window_starts_at_first_io_and_expires_an_idle_socket():
    connector = Connector(Socket())
    async with authority(connector=connector, duration_seconds=2) as (policy, _, clock):
        clock.advance(1000)
        assert policy.status()["state"] == "open"
        assert policy.status()["remaining_seconds"] == 2
        async with policy.connect(WS["kraken"]) as ws:
            await clock.deadlines([1002])
            clock.advance(1002)
            await asyncio.wait_for(connector.sockets[0].closed.wait(), 1)
            assert policy.status()["state"] == "expired"
            assert policy.status()["remaining_seconds"] == 0
            with pytest.raises(PublicTransportError):
                await ws.send(SUBSCRIBE)
        assert connector.sockets[0].sent == []
        assert policy.status()["connections"] == 0


@pytest.mark.asyncio
async def test_expiry_during_connection_pacing_cannot_start_a_late_dial():
    async with authority(("kraken",), duration_seconds=2, paced=True) as (
        policy,
        connector,
        clock,
    ):
        async with policy.connect(WS["kraken"]):
            pass

        async def second():
            async with policy.connect(WS["kraken"]):
                pytest.fail("paced attempt escaped the policy window")

        pending = asyncio.create_task(second())
        try:
            await clock.deadlines([102, 102])
            clock.advance(102)
            with pytest.raises(PublicTransportError):
                await asyncio.wait_for(pending, 1)
            assert policy.status()["state"] == "expired"
            assert len(connector.calls) == policy.status()["attempts"] == 1
        finally:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


@pytest.mark.asyncio
async def test_expiry_during_http_pacing_does_not_issue_a_second_request():
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, content=b"{}")

    async with (
        authority(("hyperliquid",), duration_seconds=1, paced=True) as (
            policy,
            _,
            clock,
        ),
        client_for(respond) as client,
    ):
        with policy.http_scope():
            assert await fetch_public(METADATA["hyperliquid"], client=client) == b"{}"
            pending = asyncio.create_task(
                fetch_public(METADATA["hyperliquid"], client=client)
            )
            try:
                await clock.deadlines([101, 101])
                clock.advance(101)
                with pytest.raises(PublicTransportError):
                    await asyncio.wait_for(pending, 1)
            finally:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
        assert len(calls) == policy.status()["http_requests"] == 1
        assert policy.status()["state"] == "expired"


@pytest.mark.asyncio
async def test_close_is_bounded_and_idempotent_when_socket_close_stalls():
    socket = Socket()
    socket.allow_close.clear()
    async with authority(connector=Connector(socket), close_timeout=0.01) as (
        policy,
        _,
        _,
    ):
        cm = policy.connect(WS["kraken"])
        await cm.__aenter__()
        try:
            await asyncio.wait_for(policy.close(), 1)
            assert socket.closing.is_set()
            assert socket.close_cancelled.is_set()
            assert policy.status()["state"] == "closed"
            assert policy.status()["connections"] == 0
            await asyncio.wait_for(policy.close(), 1)
        finally:
            socket.allow_close.set()
            await asyncio.wait_for(cm.__aexit__(None, None, None), 1)


@pytest.mark.asyncio
async def test_cancellation_during_handshake_releases_reserved_capacity():
    first = Socket()
    first.allow_enter.clear()
    connector = Connector(first, Socket())
    async with authority(connector=connector, max_connections=1) as (policy, _, _):

        async def connect():
            async with policy.connect(WS["kraken"]):
                pytest.fail("cancelled handshake yielded")

        task = asyncio.create_task(connect())
        await asyncio.wait_for(first.entered.wait(), 1)
        assert policy.status()["opening"] == 1
        assert policy.status()["connections"] == 0
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert policy.status()["opening"] == 0
        assert policy.status()["connections"] == 0
        async with policy.connect(WS["coinbase"]):
            assert policy.status()["opening"] == 0
            assert policy.status()["connections"] == 1
        assert policy.status()["attempts"] == 2


@pytest.mark.asyncio
async def test_http_scope_is_task_local_and_restores_nested_context_on_error():
    calls = []

    def respond(request):
        calls.append(str(request.url))
        return httpx.Response(200, content=b"{}")

    async with (
        authority(("kraken",)) as (kraken, _, _),
        authority(("coinbase",)) as (coinbase, _, _),
        client_for(respond) as client,
    ):
        release = asyncio.Event()
        ready = asyncio.Queue()

        async def scoped(policy, own, other):
            with policy.http_scope():
                ready.put_nowait(None)
                await release.wait()
                assert await fetch_public(METADATA[own], client=client) == b"{}"
                with pytest.raises(PublicTransportError):
                    await fetch_public(METADATA[other], client=client)

        tasks = [
            asyncio.create_task(scoped(kraken, "kraken", "coinbase")),
            asyncio.create_task(scoped(coinbase, "coinbase", "kraken")),
        ]
        try:
            await asyncio.wait_for(ready.get(), 1)
            await asyncio.wait_for(ready.get(), 1)
            release.set()
            await asyncio.wait_for(asyncio.gather(*tasks), 1)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        assert (
            kraken.status()["http_requests"] == coinbase.status()["http_requests"] == 1
        )
        with kraken.http_scope():
            with pytest.raises(LookupError), coinbase.http_scope():
                raise LookupError("authored context unwind")
            with pytest.raises(PublicTransportError):
                await fetch_public(METADATA["coinbase"], client=client)
        # An unrelated caller outside either display scope keeps the old public path.
        assert (
            await fetch_public(
                TransportRequest("GET", "https://unscoped.example/public"),
                client=client,
            )
            == b"{}"
        )
        assert len(calls) == 3
        assert (
            kraken.status()["http_requests"] == coinbase.status()["http_requests"] == 1
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [302, 307])
async def test_http_redirect_never_reaches_a_second_host(status):
    calls = []

    def respond(request):
        calls.append(str(request.url))
        return httpx.Response(
            status, headers={"Location": "https://unapproved.example/data"}
        )

    async with (
        authority(("kraken",)) as (policy, _, _),
        httpx.AsyncClient(
            transport=httpx.MockTransport(respond),
            follow_redirects=True,
            trust_env=False,
        ) as client,
    ):
        with policy.http_scope(), pytest.raises(PublicTransportError):
            await fetch_public(METADATA["kraken"], client=client)
        assert calls == [METADATA["kraken"].endpoint_id]
        assert policy.status()["http_requests"] == 1


@pytest.mark.asyncio
async def test_http_network_error_is_counted_and_scope_is_unwound():
    calls = []

    def fail(request):
        calls.append(request)
        raise httpx.ConnectError("authored offline failure", request=request)

    async with authority(("kraken",)) as (policy, _, _), client_for(fail) as client:
        with policy.http_scope(), pytest.raises(PublicTransportError):
            await fetch_public(METADATA["kraken"], client=client, attempts=1)
        assert policy.status()["http_requests"] == len(calls) == 1
        assert not client.is_closed
        assert policy.status()["connections"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "public_request",
    [
        TransportRequest(
            "GET", "https://api.kraken.com/0/public/OHLC?pair=XBTUSD&interval=1&since=1"
        ),
        TransportRequest(
            "GET",
            "https://api.coinbase.com/api/v3/brokerage/market/products/BTC-USD/candles?granularity=ONE_MINUTE&limit=10&start=1&end=601",
        ),
        TransportRequest(
            "GET",
            "https://api.binance.us/api/v3/klines?symbol=BTCUSDT&interval=1m&limit=10",
        ),
        TransportRequest(
            "POST", "https://api.hyperliquid.xyz/info", b'{"type":"spotMeta"}'
        ),
        TransportRequest(
            "POST", "https://api.hyperliquid.xyz/info", b'{"type":"metaAndAssetCtxs"}'
        ),
        TransportRequest(
            "POST",
            "https://api.hyperliquid.xyz/info",
            b'{"type":"candleSnapshot","req":{"coin":"BTC","interval":"1m","startTime":1,"endTime":600001}}',
        ),
    ],
)
async def test_native_candle_and_metadata_shapes_share_the_http_budget(public_request):
    calls = []

    def respond(incoming):
        calls.append(incoming)
        return httpx.Response(200, content=b'{"authored":true}')

    async with authority() as (policy, _, _), client_for(respond) as client:
        with policy.http_scope():
            assert (
                await fetch_public(public_request, client=client)
                == b'{"authored":true}'
            )
        assert len(calls) == policy.status()["http_requests"] == 1
        assert calls[0].content == (public_request.body or b"")
        assert policy.status()["payload_bytes"] == len(
            public_request.body or b""
        ) + len(b'{"authored":true}')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "public_request",
    [
        TransportRequest(
            "GET",
            "https://api.coinbase.com/api/v3/brokerage/market/product_book?product_id=BTC-USD&limit=10",
        ),
        TransportRequest(
            "GET", "https://api.binance.us/api/v3/depth?symbol=BTCUSDT&limit=10"
        ),
        TransportRequest("GET", "https://api.binance.us/api/v3/trades?symbol=BTCUSDT"),
        TransportRequest(
            "POST",
            "https://api.hyperliquid.xyz/info",
            b'{"type":"l2Book","coin":"BTC"}',
        ),
        TransportRequest(
            "POST",
            "https://api.hyperliquid.xyz/info",
            b'{"type":"trades","coin":"BTC"}',
        ),
        TransportRequest(
            "POST",
            "https://api.hyperliquid.xyz/info",
            b'{"type":"meta","dex":"unapproved"}',
        ),
    ],
)
async def test_all_approved_venues_still_cannot_request_books_trades_or_other_dexes(
    public_request,
):
    calls = []

    def respond(incoming):
        calls.append(incoming)
        return httpx.Response(200, content=b"{}")

    async with authority() as (policy, _, _), client_for(respond) as client:
        with policy.http_scope(), pytest.raises(PublicTransportError):
            await fetch_public(public_request, client=client)
        assert calls == []
        assert policy.status()["http_requests"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "options",
    [
        {"proxy": "http://unapproved.example"},
        {"ssl": False},
        {"additional_headers": {"Authorization": "private"}},
        {"host": "unapproved.example"},
        {"server_hostname": "unapproved.example"},
        {"max_size": None},
    ],
)
async def test_connection_options_cannot_override_security_or_bounds(options):
    async with authority(("kraken",)) as (policy, connector, _):
        with pytest.raises(PublicTransportError):
            async with policy.connect(WS["kraken"], **options):
                pytest.fail("unsafe connector option was accepted")
        assert connector.calls == []
        assert policy.status()["attempts"] == 0


@pytest.mark.asyncio
async def test_synchronous_connector_failure_cannot_leak_a_reserved_slot():
    calls = []

    def fail(endpoint, **options):
        calls.append(endpoint)
        raise OSError("authored synchronous factory failure")

    async with authority(connector=fail, max_connections=1, max_attempts=2) as (
        policy,
        _,
        _,
    ):
        for venue in ("kraken", "coinbase"):
            with pytest.raises(PublicTransportError):
                async with policy.connect(WS[venue]):
                    pytest.fail("failed factory yielded")
        assert calls == [WS["kraken"], WS["coinbase"]]
        assert policy.status()["attempts"] == 2
        assert policy.status()["opening"] == 0
        assert policy.status()["connections"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        '{"type":"error","message":"private-provider-detail"}',
        '{"success":false,"error":"private-provider-detail"}',
    ],
)
async def test_application_refusal_is_permanent_and_sanitized(payload):
    connector = Connector(Socket(payload))
    async with authority(connector=connector) as (policy, _, _):
        async with policy.connect(WS["kraken"]) as ws:
            with pytest.raises(PublicTransportError):
                await anext(aiter(ws))
        with pytest.raises(PublicTransportError):
            async with policy.connect(WS["kraken"]):
                pytest.fail("application refusal was forgotten")
        assert policy.status()["blocked"]["kraken"]
        assert "private-provider-detail" not in json.dumps(policy.status())
        assert len(connector.calls) == 1


@pytest.mark.asyncio
async def test_outgoing_subscription_bytes_are_charged_before_send():
    async with authority(max_payload_bytes=len(SUBSCRIBE.encode()) - 1) as (
        policy,
        connector,
        _,
    ):
        async with policy.connect(WS["kraken"]) as ws:
            with pytest.raises(PublicTransportError):
                await ws.send(SUBSCRIBE)
        assert connector.sockets[0].sent == []
        assert policy.status()["payload_bytes"] == 0
        assert policy.status()["subscriptions"] == 0
        assert policy.status()["state"] == "exhausted"
        assert policy.status()["attempts"] == len(connector.calls) == 1
        assert policy.status()["http_requests"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [2, 960])
async def test_outgoing_message_cap_is_shared_and_rejects_without_charges(limit):
    messages = (
        SUBSCRIBE,
        SUBSCRIBE.replace('"subscribe"', '"unsubscribe"'),
        '{"method":"ping"}',
        '{"method":"pong"}',
    )
    async with authority(max_subscriptions=limit) as (policy, connector, clock):
        async with (
            policy.connect(WS["kraken"]) as book,
            policy.connect(WS["coinbase"]) as quote,
        ):
            owners = (book, quote)
            expected_bytes = 0
            for index in range(limit):
                payload = messages[index % len(messages)]
                await owners[index % len(owners)].send(payload)
                expected_bytes += len(payload.encode())
            before = policy.status()
            assert before["state"] == "open"
            assert before["subscriptions"] == limit
            assert before["payload_bytes"] == expected_bytes
            with pytest.raises(PublicTransportError, match="^exhausted$"):
                await quote.send(SUBSCRIBE)
            after = policy.status()
            assert after["state"] == "exhausted"
            for key in ("attempts", "subscriptions", "http_requests", "payload_bytes"):
                assert after[key] == before[key]
            assert sum(len(raw.sent) for raw in connector.sockets) == limit
            assert len(connector.calls) == after["attempts"] == 2
            for raw in connector.sockets:
                await asyncio.wait_for(raw.closed.wait(), 1)
            assert policy.status()["connections"] == 0
            with pytest.raises(PublicTransportError, match="^exhausted$"):
                await policy.before_http(METADATA["hyperliquid"])
            with pytest.raises(PublicTransportError, match="^exhausted$"):
                async with policy.connect(WS["binance-us"]):
                    pytest.fail("subscription exhaustion admitted another dial")
            clock.advance(1001)
            with pytest.raises(PublicTransportError, match="^exhausted$"):
                await book.send(SUBSCRIBE)
            for key in ("attempts", "subscriptions", "http_requests", "payload_bytes"):
                assert policy.status()[key] == before[key]


@pytest.mark.asyncio
async def test_failed_subscription_write_stays_charged_across_reconnect():
    class FailedSend(Socket):
        async def send(self, payload):
            await super().send(payload)
            raise OSError("authored write failure")

    first = FailedSend()
    second = Socket()
    heartbeat = '{"method":"ping"}'
    async with authority(connector=Connector(first, second), max_subscriptions=2) as (
        policy,
        connector,
        _,
    ):
        async with policy.connect(WS["kraken"]) as ws:
            with pytest.raises(PublicTransportError, match="^network_error$"):
                await ws.send(SUBSCRIBE)
            assert policy.status()["subscriptions"] == 1
            assert policy.status()["payload_bytes"] == len(SUBSCRIBE.encode())
            assert policy.status()["state"] == "open"
        assert first.closed.is_set()
        async with policy.connect(WS["kraken"]) as ws:
            await ws.send(heartbeat)
            assert policy.status()["subscriptions"] == 2
            with pytest.raises(PublicTransportError, match="^exhausted$"):
                await ws.send(SUBSCRIBE)
            assert policy.status()["subscriptions"] == 2
            assert policy.status()["payload_bytes"] == len(SUBSCRIBE.encode()) + len(
                heartbeat.encode()
            )
            assert policy.status()["attempts"] == len(connector.calls) == 2
            assert policy.status()["http_requests"] == 0
        assert first.sent == [SUBSCRIBE]
        assert second.sent == [heartbeat]
        assert second.closed.is_set()


@pytest.mark.asyncio
async def test_http_body_over_budget_does_not_charge_a_request_or_write():
    calls = []
    request = METADATA["hyperliquid"]

    def respond(incoming):
        calls.append(incoming)
        return httpx.Response(200, content=b"{}")

    async with (
        authority(max_payload_bytes=len(request.body) - 1) as (policy, connector, _),
        client_for(respond) as client,
    ):
        with (
            policy.http_scope(),
            pytest.raises(PublicTransportError, match="^exhausted$"),
        ):
            await fetch_public(request, client=client)
        assert calls == connector.calls == []
        assert policy.status()["state"] == "exhausted"
        assert policy.status()["http_requests"] == policy.status()["payload_bytes"] == 0
        assert policy.status()["subscriptions"] == policy.status()["attempts"] == 0


@pytest.mark.asyncio
async def test_subscription_pacing_is_shared_and_waiters_cannot_take_one_slot():
    async with authority(("kraken",), paced=True, duration_seconds=10) as (
        policy,
        connector,
        clock,
    ):
        async with policy.connect(WS["kraken"]) as ws:
            await ws.send(SUBSCRIBE)
            pending = [asyncio.create_task(ws.send(SUBSCRIBE)) for _ in range(2)]
            try:
                await clock.deadlines([100.25, 100.25, 110])
                assert len(connector.sockets[0].sent) == 1
                clock.advance(100.25)
                await clock.deadlines([100.5, 110])
                assert len(connector.sockets[0].sent) == 2
                clock.advance(100.5)
                await asyncio.wait_for(asyncio.gather(*pending), 1)
                assert (
                    len(connector.sockets[0].sent)
                    == policy.status()["subscriptions"]
                    == 3
                )
                assert policy.status()["payload_bytes"] == len(SUBSCRIBE.encode()) * 3
            finally:
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "options",
    [
        {"auth": ("name", "secret")},
        {"cookies": {"session": "secret"}},
        {"headers": {"Authorization": "secret"}},
    ],
)
@pytest.mark.parametrize("public_request", [METADATA["kraken"], PERPFINDER])
async def test_http_injected_credentials_are_rejected_before_attempt(
    options, public_request
):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, content=b"{}")

    async with (
        authority(("kraken",), perpfinder=True) as (policy, _, _),
        httpx.AsyncClient(
            transport=httpx.MockTransport(respond), trust_env=False, **options
        ) as client,
    ):
        with policy.http_scope(), pytest.raises((PublicTransportError, ValueError)):
            await fetch_public(public_request, client=client)
        assert calls == []
        assert policy.status()["http_requests"] == 0


@pytest.mark.asyncio
async def test_http_body_read_error_closes_response_and_charges_attempt_once():
    class FailedBody(httpx.AsyncByteStream):
        def __init__(self):
            self.closed = False

        async def __aiter__(self):
            yield b'{"partial":'
            raise httpx.ReadError("authored interrupted body")

        async def aclose(self):
            self.closed = True

    body = FailedBody()
    async with (
        authority(("kraken",)) as (policy, _, _),
        client_for(lambda request: httpx.Response(200, stream=body)) as client,
    ):
        with policy.http_scope(), pytest.raises(PublicTransportError):
            await fetch_public(METADATA["kraken"], client=client, attempts=1)
        assert body.closed
        assert policy.status()["http_requests"] == 1
        assert not client.is_closed


def test_display_tls_ignores_secret_logging_environment(monkeypatch, tmp_path):
    keylog = tmp_path / "must-not-exist.keys"
    monkeypatch.setenv("SSLKEYLOGFILE", str(keylog))
    context = transport_module._display_ssl_context.__wrapped__()
    assert context.check_hostname
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.keylog_filename is None
    assert not keylog.exists()


@pytest.mark.asyncio
async def test_default_ws_connector_is_direct_verified_and_bounded(monkeypatch):
    connector = Connector()
    monkeypatch.setattr(display_module, "_DirectConnect", connector)
    policy = DisplayTransport(("kraken",))
    try:
        async with policy.connect(WS["kraken"], max_size=1024):
            endpoint, options = connector.calls[0]
            assert endpoint == WS["kraken"]
            assert options["proxy"] is None
            assert options["ssl"].check_hostname
            assert options["ssl"].verify_mode == ssl.CERT_REQUIRED
            assert options["ssl"].keylog_filename is None
            assert options["max_size"] == 1024
            assert options["max_queue"] == 1
            assert options["compression"] is None
    finally:
        await policy.close()


@pytest.mark.asyncio
async def test_owned_http_client_is_closed_and_cannot_follow_redirects_or_environment(
    monkeypatch,
):
    create_client = httpx.AsyncClient
    options_seen = []
    clients = []

    def factory(**options):
        options_seen.append(options)
        client = create_client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, content=b"{}")
            ),
            **options,
        )
        clients.append(client)
        return client

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    async with authority(("kraken",)) as (policy, _, _):
        with policy.http_scope():
            assert await fetch_public(METADATA["kraken"]) == b"{}"
        assert len(clients) == 1 and clients[0].is_closed
        assert options_seen[0]["trust_env"] is False
        assert options_seen[0]["follow_redirects"] is False
        assert options_seen[0]["verify"].check_hostname
        assert options_seen[0]["verify"].verify_mode == ssl.CERT_REQUIRED
        assert policy.status()["http_requests"] == 1


@pytest.mark.asyncio
async def test_closed_authority_cannot_be_reopened_by_either_channel():
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, content=b"{}")

    async with authority() as (policy, connector, _), client_for(respond) as client:
        await policy.close()
        with policy.http_scope(), pytest.raises(PublicTransportError):
            await fetch_public(METADATA["kraken"], client=client)
        with pytest.raises(PublicTransportError):
            async with policy.connect(WS["kraken"]):
                pytest.fail("closed authority reopened")
        assert calls == connector.calls == []
        assert policy.status()["state"] == "closed"
        assert policy.status()["http_requests"] == policy.status()["attempts"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("duration", [2, 10])
async def test_http_retry_after_survives_single_attempt_across_shared_callers(duration):
    calls = []
    clock = Clock()

    def respond(request):
        calls.append(clock.now)
        if len(calls) == 1:
            return httpx.Response(503, headers={"Retry-After": "3"})
        return httpx.Response(200, content=b"{}")

    async with (
        authority(("kraken",), duration_seconds=duration, paced=True, clock=clock) as (
            policy,
            _,
            _,
        ),
        client_for(respond) as client,
    ):
        with policy.http_scope():
            with pytest.raises(PublicTransportError) as failure:
                await fetch_public(METADATA["kraken"], client=client, attempts=1)
            assert failure.value.reason == "server_error"
            assert failure.value.status == 503
            assert failure.value.retry_after == 3
            assert calls == [100]

            # The ordinary one-second spacing has elapsed, but Retry-After has not.
            clock.advance(101)
            pending = [
                asyncio.create_task(
                    fetch_public(METADATA["kraken"], client=client, attempts=1)
                )
                for _ in range(2)
            ]
            try:
                wake = min(103, 100 + duration)
                await clock.deadlines([wake, wake, 100 + duration])
                assert calls == [100]
                assert policy.status()["http_requests"] == 1
                assert policy.status()["payload_bytes"] == 0
                assert policy.status()["blocked"] == {}
                assert all(not task.done() for task in pending)

                if duration == 2:
                    clock.advance(102)
                    results = await asyncio.wait_for(
                        asyncio.gather(*pending, return_exceptions=True), 1
                    )
                    assert all(
                        isinstance(result, PublicTransportError)
                        and result.reason == "expired"
                        for result in results
                    )
                    assert calls == [100]
                    assert policy.status()["http_requests"] == 1
                    assert policy.status()["payload_bytes"] == 0
                    assert policy.status()["state"] == "expired"
                else:
                    clock.advance(102)
                    await clock.deadlines([103, 103, 110])
                    assert calls == [100]
                    assert policy.status()["http_requests"] == 1
                    assert policy.status()["payload_bytes"] == 0

                    clock.advance(103)
                    done, waiting = await asyncio.wait_for(
                        asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED), 1
                    )
                    assert len(done) == len(waiting) == 1
                    assert next(iter(done)).result() == b"{}"
                    await clock.deadlines([104, 110])
                    assert calls == [100, 103]
                    assert policy.status()["http_requests"] == 2
                    assert policy.status()["payload_bytes"] == len(b"{}")

                    clock.advance(104)
                    assert await asyncio.wait_for(asyncio.gather(*pending), 1) == [
                        b"{}",
                        b"{}",
                    ]
                    assert calls == [100, 103, 104]
                    assert policy.status()["http_requests"] == 3
                    assert policy.status()["payload_bytes"] == len(b"{}") * 2
                    assert policy.status()["state"] == "open"
            finally:
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("duration", [1, 10])
async def test_http_retry_is_charged_and_cannot_outlive_the_shared_window(duration):
    calls = []
    clock = Clock()

    def respond(request):
        calls.append(clock.now)
        if len(calls) == 1:
            return httpx.Response(503, headers={"Retry-After": "2"})
        return httpx.Response(200, content=b"{}")

    async with (
        authority(("kraken",), duration_seconds=duration, paced=True, clock=clock) as (
            policy,
            _,
            _,
        ),
        client_for(respond) as client,
    ):
        with policy.http_scope():
            pending = asyncio.create_task(
                fetch_public(METADATA["kraken"], client=client, attempts=2)
            )
            try:
                wake = 100 + min(2, duration)
                await clock.deadlines([100 + duration, wake])
                assert calls == [100]
                assert policy.status()["http_requests"] == 1
                clock.advance(wake)
                if duration == 1:
                    with pytest.raises(PublicTransportError):
                        await asyncio.wait_for(pending, 1)
                    assert calls == [100]
                    assert policy.status()["state"] == "expired"
                else:
                    assert await asyncio.wait_for(pending, 1) == b"{}"
                    assert calls == [100, 102]
                assert policy.status()["http_requests"] == len(calls)
            finally:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
