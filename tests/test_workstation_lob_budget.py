"""Offline receipts carry restrictions, never display access or market bytes."""

import asyncio
from copy import deepcopy
import json

import pytest

from src.workstation.display_transport import DisplayTransport
from src.workstation.transport import PublicTransportError
from tests.test_workstation_display_transport import (
    METADATA,
    PERPFINDER,
    SUBSCRIBE,
    WS,
    Clock,
    Connector,
    Socket,
    no_real_network,  # noqa: F401 -- reuse the autouse network prohibition
)


def policy(clock, **kwargs):
    kwargs.setdefault("paced", False)
    kwargs.setdefault("duration_seconds", 30)
    venues = kwargs.pop("venues", ("kraken",))
    return DisplayTransport(
        venues,
        connector=Connector(),
        clock=clock,
        sleep=clock.sleep,
        **kwargs,
    )


async def spend(owner, lane):
    if lane == "http":
        await owner.before_http(METADATA["kraken"])
    else:
        async with owner.connect(WS["kraken"]) as stream:
            if lane != "dial":
                await stream.send(SUBSCRIBE)


@pytest.mark.asyncio
@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("lane", ["http", "dial", "subscriptions", "bytes"])
async def test_repeated_short_sessions_cannot_manufacture_traffic(restart, lane):
    clock = Clock()
    bounds = {
        "http": {"max_http_requests": 2},
        "dial": {"max_attempts": 2},
        "subscriptions": {"max_subscriptions": 2},
        "bytes": {"max_payload_bytes": 2 * len(SUBSCRIBE.encode())},
    }[lane]
    owner = policy(clock, **bounds)
    receipt = None
    try:
        for second in (100, 101, 102):
            clock.advance(second)
            if receipt is not None:
                owner = policy(clock, **bounds)
                owner.inherit(receipt, restart=restart)
            if second < 102:
                await spend(owner, lane)
            else:
                with pytest.raises(PublicTransportError, match="exhausted"):
                    await spend(owner, lane)
            await owner.close()
            receipt = json.loads(json.dumps(owner.retirement(), allow_nan=False))
            expected: int | None = 130 if restart else second + 30
            if not restart and lane == "dial" and second == 102:
                expected = None
            assert receipt["deadline"] == expected
        assert receipt["state"] == "exhausted"
    finally:
        await owner.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("age,allowed", [(899.999, False), (900, False), (900.5, True)])
async def test_repeated_idle_retirement_preserves_original_traffic_age(age, allowed):
    clock = Clock()
    clock.advance(100.5)
    owner = policy(clock, max_http_requests=1)
    try:
        await owner.before_http(METADATA["kraken"])
        await owner.close()
        receipt = owner.retirement()
        for now in (200, 500):
            clock.advance(now)
            owner = policy(clock, max_http_requests=1)
            owner.inherit(receipt, restart=False)
            await owner.close()
            receipt = owner.retirement()
            assert receipt["deadline"] is None
            assert receipt["traffic"] == [[100, 0, 1, 0, 0]]
        clock.advance(100.5 + age)
        owner = policy(clock, max_http_requests=1)
        owner.inherit(receipt, restart=False)
        if allowed:
            await owner.before_http(METADATA["kraken"])
        else:
            with pytest.raises(PublicTransportError, match="exhausted"):
                await owner.before_http(METADATA["kraken"])
    finally:
        await owner.close()


@pytest.mark.asyncio
async def test_restart_timer_runs_during_startup_without_first_io():
    clock = Clock()
    owner = policy(clock, duration_seconds=10)
    try:
        await owner.before_http(METADATA["kraken"])
        await owner.close()
        receipt = owner.retirement()
        clock.advance(105)
        owner = policy(clock, duration_seconds=10)
        owner.inherit(receipt, restart=True)
        await clock.deadlines([110])
        clock.advance(110)
        await asyncio.sleep(0)
        with pytest.raises(PublicTransportError, match="expired"):
            await owner.before_http(METADATA["kraken"])
        await owner.close()
        assert owner.retirement()["state"] == "expired"
        assert owner.retirement()["deadline"] == 110
    finally:
        await owner.close()


@pytest.mark.asyncio
async def test_explicit_new_session_starts_duration_only_at_first_io():
    clock = Clock()
    owner = policy(clock, duration_seconds=10)
    try:
        await owner.before_http(METADATA["kraken"])
        clock.advance(110)
        await owner.close()
        receipt = owner.retirement()
        assert receipt["state"] == "expired"
        owner = policy(clock, duration_seconds=10)
        owner.inherit(receipt, restart=False)
        clock.advance(2000)
        await owner.before_http(METADATA["kraken"])
        await owner.close()
        receipt = owner.retirement()
        assert receipt["deadline"] == 2010
        assert receipt["traffic"] == [[2000, 0, 1, 0, 0]]
    finally:
        await owner.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("lane,interval", [("http", 1), ("connect", 5), ("send", 0.25)])
async def test_pacing_deadlines_survive_repeated_restart(lane, interval):
    clock = Clock()
    owner = policy(clock, paced=True)
    pending = None
    try:
        await owner._pace("kraken", lane)
        await owner.close()
        receipt = owner.retirement()
        for _ in range(2):
            owner = policy(clock, paced=True)
            owner.inherit(receipt, restart=True)
            await owner.close()
            receipt = owner.retirement()
        owner = policy(clock, paced=True)
        owner.inherit(receipt, restart=True)
        pending = asyncio.create_task(owner._pace("kraken", lane))
        await clock.deadlines([100 + interval, 130])
        clock.advance(100 + interval)
        await pending
        await owner.close()
        assert owner.retirement()["pacing"] == [["kraken", lane, 100 + 2 * interval]]
    finally:
        await owner.close()
        if pending is not None and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("restart", [False, True])
async def test_retry_after_survives_stop_and_cannot_extend_original_deadline(restart):
    clock = Clock()
    owner = policy(clock, duration_seconds=10)
    pending = None
    try:
        await owner.before_http(METADATA["kraken"])
        owner.http_retry_after(METADATA["kraken"], 20)
        await owner.close()
        receipt = owner.retirement()
        clock.advance(105)
        owner = policy(clock, duration_seconds=10 if restart else 30)
        owner.inherit(receipt, restart=restart)
        if not restart:
            await owner.close()
            receipt = owner.retirement()
            assert receipt["deadline"] is None
            owner = policy(clock, duration_seconds=30)
            owner.inherit(receipt, restart=False)
        pending = asyncio.create_task(owner.before_http(METADATA["kraken"]))
        await clock.deadlines([110, 110] if restart else [120, 135])
        clock.advance(110 if restart else 120)
        if restart:
            with pytest.raises(PublicTransportError, match="expired"):
                await pending
        else:
            await pending
        await owner.close()
        assert owner.retirement()["deadline"] == (110 if restart else 135)
    finally:
        await owner.close()
        if pending is not None and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("venue", ["kraken", "perpfinder"])
@pytest.mark.parametrize("status,reason", [(401, "blocked"), (429, "rate_limited")])
async def test_denied_venue_stays_denied_across_exclusion_and_mode_change(
    venue, status, reason
):
    clock = Clock()
    request = PERPFINDER if venue == "perpfinder" else METADATA[venue]
    owner = policy(clock, perpfinder=True)
    try:
        await owner.before_http(request)
        with pytest.raises(PublicTransportError, match=reason):
            owner.http_status(request, status)
        await owner.close()
        receipt = owner.retirement()
        owner = policy(clock, venues=("coinbase",))
        owner.inherit(receipt, restart=False)
        await owner.before_http(METADATA["coinbase"])
        await owner.close()
        receipt = owner.retirement()
        owner = policy(clock, perpfinder=True)
        owner.inherit(receipt, restart=False)
        with pytest.raises(PublicTransportError, match="blocked"):
            await owner.before_http(request)
        await owner.close()
        assert owner.retirement()["blocked"] == {venue: reason}
        assert owner.retirement()["deadline"] is None
    finally:
        await owner.close()


@pytest.mark.asyncio
async def test_invalid_payload_retains_only_safe_reason_not_provider_bytes():
    clock = Clock()
    owner = policy(clock)
    try:
        await owner.before_http(METADATA["kraken"])
        with pytest.raises(PublicTransportError, match="invalid_payload"):
            await owner.http_complete(
                METADATA["kraken"], bytearray(b"private-shaped payload")
            )
        await owner.close()
        receipt = owner.retirement()
        assert receipt["blocked"] == {"kraken": "invalid_payload"}
        assert "private-shaped" not in json.dumps(receipt)
        owner = policy(clock)
        owner.inherit(receipt, restart=True)
        with pytest.raises(PublicTransportError, match="blocked"):
            await owner.before_http(METADATA["kraken"])
    finally:
        await owner.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    ["unused", "expired", "exhausted", "elapsed", "venues", "duration", "funding"],
)
async def test_restart_rejects_nonrenewable_or_changed_authority(case):
    clock = Clock()
    owner = policy(clock, max_http_requests=1)
    try:
        if case != "unused":
            await owner.before_http(METADATA["kraken"])
        if case == "expired":
            clock.advance(130)
        elif case == "exhausted":
            with pytest.raises(PublicTransportError, match="exhausted"):
                await owner.before_http(METADATA["kraken"])
        await owner.close()
        receipt = owner.retirement()
        if case == "elapsed":
            clock.advance(130)
        kwargs = {
            "venues": {"venues": ("coinbase",)},
            "duration": {"duration_seconds": 31},
            "funding": {"perpfinder": True},
        }.get(case, {})
        owner = policy(clock, **kwargs)
        with pytest.raises(ValueError, match="cannot be restarted"):
            owner.inherit(receipt, restart=True)
    finally:
        await owner.close()


_BAD_FIELDS = [
    ("version", True),
    ("state", "open"),
    ("state", []),
    ("venues", ["kraken", "kraken"]),
    ("venues", [["kraken"]]),
    ("perpfinder", 1),
    ("duration_seconds", True),
    ("retired_at", 101),
    ("retired_at", -1),
    ("retired_at", float("nan")),
    ("deadline", float("inf")),
    ("deadline", True),
    ("deadline", -1),
    ("blocked", {"kraken": "provider payload"}),
    ("blocked", {"unknown": "blocked"}),
    ("traffic", [[100, 0, True, 0, 0]]),
    ("traffic", [[100, 0, -1, 0, 0]]),
    ("traffic", [[100, 0, 241, 0, 0]]),
    ("traffic", [[101, 0, 1, 0, 0]]),
    ("traffic", [[100.0, 0, 1, 0, 0]]),
    ("traffic", [[100, 0, 1, 0]]),
    ("traffic", [[100, 0, 1, 0, 0]] * 2),
    ("traffic", [[100, 0, 0, 0, 0]]),
    ("pacing", [["kraken", "http", float("nan")]]),
    ("pacing", [["kraken", "http", 100]]),
    ("pacing", [["kraken", "private", 101]]),
    ("pacing", [["unknown", "http", 101]]),
    ("pacing", [["kraken", "http", 101]] * 2),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("field,value", _BAD_FIELDS)
async def test_malformed_receipt_fails_safely_and_atomically(field, value):
    clock = Clock()
    owner = policy(clock, paced=True)
    try:
        await owner.before_http(METADATA["kraken"])
        await owner.close()
        receipt = owner.retirement()
        malformed = deepcopy(receipt)
        malformed[field] = value
        owner = policy(clock)
        with pytest.raises(ValueError, match="invalid display retirement receipt"):
            owner.inherit(malformed, restart=True)
        owner.inherit(receipt, restart=True)
        await owner.close()
        assert owner.retirement() == receipt
    finally:
        await owner.close()


@pytest.mark.asyncio
async def test_timed_out_dial_retains_charge_after_restart():
    clock = Clock()
    connector = Connector(Socket(enter_error=TimeoutError()))
    owner = DisplayTransport(
        ("kraken",),
        duration_seconds=30,
        max_attempts=1,
        connector=connector,
        paced=False,
        clock=clock,
        sleep=clock.sleep,
    )
    try:
        with pytest.raises(PublicTransportError, match="network_error"):
            async with owner.connect(WS["kraken"]):
                pytest.fail("timed out dial must not connect")
        await owner.close()
        receipt = owner.retirement()
        assert receipt["traffic"] == [[100, 1, 0, 0, 0]]
        owner = policy(clock, max_attempts=1)
        owner.inherit(receipt, restart=True)
        with pytest.raises(PublicTransportError, match="exhausted"):
            async with owner.connect(WS["kraken"]):
                pytest.fail("restart must not refund a failed dial")
        await owner.close()
        assert owner.retirement()["state"] == "exhausted"
        assert owner.retirement()["deadline"] == 130
    finally:
        await owner.close()


@pytest.mark.asyncio
async def test_long_session_receipt_bounds_retained_traffic_and_roundtrips():
    clock = Clock()
    owner = policy(clock, duration_seconds=3600)
    try:
        async with owner.connect(WS["kraken"]) as stream:
            for second in range(100, 1100):
                clock.advance(second)
                await stream.send(SUBSCRIBE)
        await owner.close()
        receipt = owner.retirement()
        assert len(receipt["traffic"]) == 901
        assert sum(row[4] for row in receipt["traffic"]) == 901
        assert sum(row[1] for row in receipt["traffic"]) == 0
        serialized = json.dumps(receipt, allow_nan=False)
        assert len(serialized) < 65536
        assert "BTC/USD" not in serialized
        owner = policy(clock, duration_seconds=3600)
        owner.inherit(json.loads(serialized), restart=True)
        await owner.close()
        assert owner.retirement() == receipt
    finally:
        await owner.close()


@pytest.mark.asyncio
async def test_retirement_requires_completed_shutdown_and_no_http_scope():
    clock = Clock()
    owner = policy(clock)
    try:
        with pytest.raises(ValueError, match="not retired"):
            owner.retirement()
        with owner.http_scope():
            await owner.before_http(METADATA["kraken"])
            await owner.close()
            with pytest.raises(ValueError, match="not retired"):
                owner.retirement()
        receipt = owner.retirement()
        owner = policy(clock)
        owner.inherit(receipt, restart=False)
        with pytest.raises(ValueError, match="not unused"):
            owner.inherit(receipt, restart=False)
        await owner.before_http(METADATA["kraken"])
        with pytest.raises(ValueError, match="not unused"):
            owner.inherit(receipt, restart=False)
    finally:
        await owner.close()
