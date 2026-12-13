"""Real numeric-loopback close handshakes with an unread, paused receive queue."""

import asyncio
from contextlib import asynccontextmanager
import socket

import pytest
from websockets.asyncio.client import ClientConnection, connect
from websockets.asyncio.server import serve

from src.workstation.display_transport import DisplayTransport
from src.workstation.transport import PublicTransportError
from tools.display_fixture import AuthoredMarkets


_ENDPOINT = "wss://ws.kraken.com/v2"
_ACCEPTED = (
    b'{"channel":"ticker","type":"snapshot","data":[{"symbol":"BTC/USD",'
    b'"bid":"100.00","bid_qty":"2.000","ask":"101.00","ask_qty":"3.000"}]}'
)
_BUFFERED = _ACCEPTED.replace(b'"100.00"', b'"99.00"')


@pytest.fixture(autouse=True)
def numeric_loopback_only(monkeypatch):
    """Keep a failed external dial observable even if a caller catches it."""
    attempts = []
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_getaddrinfo = socket.getaddrinfo

    def check(host):
        if host != "127.0.0.1":
            attempts.append(host)
            raise AssertionError(
                "retirement witness permits numeric IPv4 loopback only"
            )

    def guarded_connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            check(address[0])
        return original_connect(sock, address)

    def guarded_connect_ex(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            check(address[0])
        return original_connect_ex(sock, address)

    def guarded_getaddrinfo(host, *args, **kwargs):
        check(host)
        return original_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)
    yield
    assert attempts == []


class _Peer:
    def __init__(self):
        self.socket = None
        self.connected = asyncio.Event()
        self.closed = asyncio.Event()

    def entered(self, websocket):
        self.socket = websocket
        self.connected.set()

    async def serve(self, websocket):
        self.entered(websocket)
        try:
            await websocket.wait_closed()
        finally:
            self.closed.set()


class _ObservedMarkets(AuthoredMarkets):
    def __init__(self, peer):
        super().__init__()
        self.peer = peer

    async def _serve(self, websocket):
        self.peer.entered(websocket)
        try:
            await super()._serve(websocket)
        finally:
            self.peer.closed.set()


@asynccontextmanager
async def _listener(authored):
    peer = _Peer()
    if authored:
        markets = _ObservedMarkets(peer)
        await markets.start()
        try:
            yield peer, markets.connect
        finally:
            async with asyncio.timeout(2):
                await markets.close()
        assert not any(markets._sockets.values())
    else:
        async with serve(
            peer.serve,
            "127.0.0.1",
            0,
            compression=None,
            ping_interval=None,
            close_timeout=0.4,
        ) as server:
            port = server.sockets[0].getsockname()[1]

            def local_connect(endpoint, **options):
                assert endpoint == _ENDPOINT
                return connect(
                    f"ws://127.0.0.1:{port}",
                    proxy=None,
                    compression=None,
                    **options,
                )

            yield peer, local_connect


@pytest.mark.asyncio
@pytest.mark.parametrize("authored", [False, True], ids=["loopback", "authored"])
@pytest.mark.parametrize("release", ["context", "authority"])
async def test_owner_release_closes_paused_buffer_without_delivering_or_erasing_it(
    authored, release
):
    paused = asyncio.Event()
    async with _listener(authored) as (peer, connector):

        def observed_connect(endpoint, **options):
            # Observe the production connection's actual flow control; do not
            # replace its receive, close, transport, or handshake implementation.
            connection_type = options.pop("create_connection", ClientConnection)

            class ObservedConnection(connection_type):
                def data_received(self, data):
                    super().data_received(data)
                    if self.recv_messages.paused:
                        paused.set()

            return connector(endpoint, create_connection=ObservedConnection, **options)

        policy = DisplayTransport(
            ("kraken",), connector=observed_connect, paced=False, close_timeout=0.4
        )
        try:
            async with asyncio.timeout(2):
                async with policy.connect(_ENDPOINT) as owned:
                    await peer.connected.wait()
                    raw = owned.raw
                    await peer.socket.send(_ACCEPTED)
                    accepted = await anext(owned)
                    assert accepted == _ACCEPTED
                    charged = policy.status()["payload_bytes"]

                    # No application reader remains after the accepted message.
                    # A callback signals actual backpressure, not elapsed time.
                    for _ in range(12):
                        await peer.socket.send(_BUFFERED)
                    await paused.wait()
                    assert raw.max_queue_high == 1
                    assert raw.recv_messages.paused
                    assert not raw.transport.is_reading()
                    buffered = tuple(
                        frame.data for frame in raw.recv_messages.frames.queue
                    )
                    assert len(buffered) > 1
                    assert all(payload == _BUFFERED for payload in buffered)
                    if release == "authority":
                        await policy.close()

                await peer.closed.wait()
                assert raw.close_code == peer.socket.close_code == 1000
                assert (
                    raw.protocol.close_sent.code == raw.protocol.close_rcvd.code == 1000
                )
                assert raw.connection_lost_waiter.done()
                assert policy.status()["connections"] == policy.status()["opening"] == 0
                assert not policy._sockets and not policy._dials
                assert owned._closing.done()
                assert (
                    tuple(frame.data for frame in raw.recv_messages.frames.queue)
                    == buffered
                )
                with pytest.raises(PublicTransportError, match="closed"):
                    await anext(owned)
                with pytest.raises(PublicTransportError, match="closed"):
                    await owned.send('{"method":"ping"}')
                assert policy.status()["payload_bytes"] == charged == len(_ACCEPTED)
                assert policy.status()["attempts"] == 1
        finally:
            async with asyncio.timeout(2):
                await policy.close()
        assert policy._timer.done()
