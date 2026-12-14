"""Offline witnesses for rolling traffic credit and its fixed session deadline."""

import asyncio
from collections import deque

import httpx
import pytest

from src.workstation.transport import PublicTransportError, fetch_public
from tests.test_workstation_display_transport import (
    METADATA,
    SUBSCRIBE,
    WS,
    Clock,
    Connector,
    authority,
    client_for,
    no_real_network,  # noqa: F401 -- reuse the autouse network prohibition
)


@pytest.mark.asyncio
@pytest.mark.parametrize("lane", ["http", "dial", "subscriptions", "bytes"])
@pytest.mark.parametrize("age,admitted", [(899.999, 0), (900, 0), (900.5, 1)])
async def test_concurrent_admission_keeps_fractional_boundary_credit(
    lane, age, admitted
):
    clock = Clock()
    clock.advance(100.5)
    bounds = {
        "http": {"max_http_requests": 1},
        "dial": {"max_attempts": 1},
        "subscriptions": {"max_subscriptions": 1},
        "bytes": {"max_payload_bytes": len(SUBSCRIBE.encode())},
    }[lane]
    async with authority(duration_seconds=3600, clock=clock, **bounds) as (
        policy,
        connector,
        _,
    ):
        async with policy.connect(WS["kraken"]) as ws:

            async def attempt():
                if lane == "http":
                    await policy.before_http(METADATA["kraken"])
                elif lane == "dial":
                    async with policy.connect(WS["kraken"]):
                        pass
                else:
                    await ws.send(SUBSCRIBE)

            if lane != "dial":
                await attempt()
            clock.advance(100.5 + age)
            results = await asyncio.gather(attempt(), attempt(), return_exceptions=True)
            if lane == "dial":
                # A losing admission may terminate a winning handshake before
                # it completes; connector starts, not handshakes, spend credit.
                assert sum(result is None for result in results) <= admitted
                assert len(connector.calls) == 1 + admitted
            else:
                assert sum(result is None for result in results) == admitted
            failures = [result for result in results if result is not None]
            assert all(
                isinstance(result, PublicTransportError)
                and result.reason == "exhausted"
                for result in failures
            )
            status = policy.status()
            assert status["state"] == "exhausted"
            if lane == "http":
                assert status["http_requests"] == 1 + admitted
            elif lane == "dial":
                assert status["attempts"] == 1 + admitted
            else:
                assert len(connector.sockets[0].sent) == 1 + admitted
                assert status["subscriptions"] == 1 + admitted
                assert status["payload_bytes"] == (1 + admitted) * len(
                    SUBSCRIBE.encode()
                )


@pytest.mark.asyncio
async def test_eight_hour_ledger_retains_active_seconds_not_message_events():
    # Thirty-one eligible seconds at this sparse cadence, including the exact
    # 900-second boundary. Bursts must not become individual retained records.
    eligible = deque()
    messages = 0
    clock = Clock()
    connector = Connector()
    async with authority(
        duration_seconds=28800,
        clock=clock,
        connector=connector,
        max_attempts=1,
        max_http_requests=31,
        max_subscriptions=248,
        max_payload_bytes=248 * len(SUBSCRIBE.encode()),
    ) as (policy, _, _):
        async with policy.connect(WS["kraken"]) as ws:
            for index, elapsed in enumerate(range(0, 28800, 30)):
                now = 100 + elapsed
                clock.advance(now)
                eligible.append(now)
                while now - eligible[0] > 900:
                    eligible.popleft()
                await policy.before_http(METADATA["kraken"])
                for _ in range(1 if index % 2 else 8):
                    await ws.send(SUBSCRIBE)
                    messages += 1
                    # Resource assertion only: no dependency on checkpoint
                    # fields, ordering, or the representation of running totals.
                    assert len(policy._checkpoints) <= len(eligible)
            status = policy.status()
            assert status["state"] == "open"
            assert status["attempts"] == len(connector.calls) == 1
            assert status["http_requests"] == 960
            assert status["subscriptions"] == len(connector.sockets[0].sent) == messages
            assert status["payload_bytes"] == messages * len(SUBSCRIBE.encode())
            assert status["remaining_seconds"] == 30
            clock.advance(28900)
            with pytest.raises(PublicTransportError, match="expired"):
                await ws.send(SUBSCRIBE)
            assert len(connector.sockets[0].sent) == messages


@pytest.mark.asyncio
@pytest.mark.parametrize("lane,interval", [("http", 1), ("dial", 5), ("send", 0.25)])
async def test_paced_waiters_recheck_the_shared_quota_after_waking(lane, interval):
    bounds = {
        "http": {"max_http_requests": 2},
        "dial": {"max_attempts": 2},
        "send": {"max_subscriptions": 2},
    }[lane]
    async with authority(duration_seconds=3600, paced=True, **bounds) as (
        policy,
        connector,
        clock,
    ):
        async with policy.connect(WS["kraken"]) as ws:

            async def attempt():
                if lane == "http":
                    await policy.before_http(METADATA["kraken"])
                elif lane == "dial":
                    async with policy.connect(WS["kraken"]):
                        pass
                else:
                    await ws.send(SUBSCRIBE)

            if lane != "dial":
                await attempt()
            pending = [asyncio.create_task(attempt()) for _ in range(2)]
            try:
                await clock.deadlines([100 + interval, 100 + interval, 3700])
                clock.advance(100 + interval)
                done, waiting = await asyncio.wait(
                    pending, timeout=1, return_when=asyncio.FIRST_COMPLETED
                )
                assert len(done) == len(waiting) == 1
                assert next(iter(done)).result() is None
                await clock.deadlines([100 + 2 * interval, 3700])
                clock.advance(100 + 2 * interval)
                results = await asyncio.wait_for(
                    asyncio.gather(*pending, return_exceptions=True), 1
                )
                assert sum(result is None for result in results) == 1
                assert (
                    sum(
                        isinstance(result, PublicTransportError)
                        and result.reason == "exhausted"
                        for result in results
                    )
                    == 1
                )
                status = policy.status()
                assert status["state"] == "exhausted"
                counter = {
                    "http": "http_requests",
                    "dial": "attempts",
                    "send": "subscriptions",
                }[lane]
                assert status[counter] == 2
                assert len(connector.calls) == (2 if lane == "dial" else 1)
                assert len(connector.sockets[0].sent) == (2 if lane == "send" else 0)
            finally:
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["blocked", "expired", "exhausted"])
async def test_aged_credit_and_new_scopes_cannot_renew_a_latched_authority(reason):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, content=b"{}")

    async with (
        authority(duration_seconds=3600, max_http_requests=1) as (
            policy,
            connector,
            clock,
        ),
        client_for(respond) as client,
    ):
        async with policy.connect(WS["kraken"]) as ws:
            await ws.send(SUBSCRIBE)
            with policy.http_scope():
                assert await fetch_public(METADATA["kraken"], client=client) == b"{}"
            with pytest.raises(PublicTransportError, match=reason):
                if reason == "blocked":
                    policy.http_status(METADATA["kraken"], 403)
                else:
                    if reason == "expired":
                        clock.advance(3700)
                    await policy.before_http(METADATA["kraken"])
            before = policy.status()
            for _ in range(2):
                clock.advance(clock() + 901)
                with policy.http_scope(), policy.http_scope():
                    with pytest.raises(PublicTransportError, match=reason):
                        await fetch_public(METADATA["kraken"], client=client)
                    with pytest.raises(PublicTransportError, match=reason):
                        async with policy.connect(WS["kraken"]):
                            pytest.fail("aged credit reopened a refused authority")
                    with pytest.raises(PublicTransportError, match=reason):
                        await ws.send(SUBSCRIBE)
                after = policy.status()
                for key in (
                    "attempts",
                    "subscriptions",
                    "http_requests",
                    "payload_bytes",
                ):
                    assert after[key] == before[key]
                assert after["state"] == before["state"]
                if reason == "blocked":
                    assert after["remaining_seconds"] == 3700 - clock()
                else:
                    assert after["remaining_seconds"] == 0
            assert len(calls) == len(connector.calls) == 1
            assert connector.sockets[0].sent == [SUBSCRIBE]


@pytest.mark.asyncio
@pytest.mark.parametrize("quota", ["dials", "subscriptions"])
async def test_reconnects_and_scope_changes_preserve_dials_and_all_sent_messages(quota):
    heartbeat = '{"method":"ping"}'
    async with (
        authority(
            duration_seconds=3600,
            max_attempts=2 if quota == "dials" else 3,
            max_subscriptions=2,
            max_http_requests=3,
        ) as (policy, connector, _),
        client_for(lambda request: httpx.Response(200, content=b"{}")) as client,
    ):
        with policy.http_scope():
            for payload in (SUBSCRIBE, heartbeat):
                with policy.http_scope():
                    assert (
                        await fetch_public(METADATA["kraken"], client=client) == b"{}"
                    )
                    async with policy.connect(WS["kraken"]) as ws:
                        await ws.send(payload)
        with policy.http_scope():
            assert await fetch_public(METADATA["coinbase"], client=client) == b"{}"
            with pytest.raises(PublicTransportError, match="exhausted"):
                async with policy.connect(WS["kraken"]) as ws:
                    assert quota == "subscriptions"
                    await ws.send(SUBSCRIBE)
        status = policy.status()
        assert status["state"] == "exhausted"
        assert (
            status["attempts"] == len(connector.calls) == (2 if quota == "dials" else 3)
        )
        assert status["subscriptions"] == 2
        assert status["http_requests"] == 3
        assert [payload for socket in connector.sockets for payload in socket.sent] == [
            SUBSCRIBE,
            heartbeat,
        ]
        assert (
            status["payload_bytes"]
            == len(SUBSCRIBE.encode()) + len(heartbeat.encode()) + 6
        )
