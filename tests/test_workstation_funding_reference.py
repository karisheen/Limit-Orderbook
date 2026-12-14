"""Authored-only reference evidence; no provider traffic or stored market values."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
import time

import httpx
import pytest

from src.workstation.api import create_app
from src.workstation.display_profile import DISPLAY_VENUES, DisplayProfile
from src.workstation.funding_reference import parse_funding
from src.workstation.runtime import TerminalRuntime
from tools.display_fixture import AuthoredMarkets
from tests.test_workstation_perp_profile import perp_app


HL = "hyperliquid:info:perpetual:BTC"
SPOT = "kraken:spot-v2:spot:BTC/USD"


def payload(*, stamp=None, asset="BTC", data_status="ok", exchanges=None):
    if stamp is None:
        stamp = (
            datetime.now(timezone.utc)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z")
        )
    if exchanges is None:
        exchanges = {
            "Example": {
                "rate1h": 0.0000125,
                "rawRate": 0.0001,
                "intervalHours": 8,
                "intervalSource": "reported",
                "intervalAgeMs": None,
            }
        }
    return json.dumps(
        {
            "updatedAt": stamp,
            "dataStatus": data_status,
            "rows": [{"asset": asset, "exchanges": exchanges}],
        },
        separators=(",", ":"),
    ).encode()


class FundingMarkets(AuthoredMarkets):
    def __init__(self):
        super().__init__()
        self.responses = [payload()]
        self.requests = []
        self.entered = None
        self.release = None

    async def funding_reference(self, asset):
        self.requests.append(asset)
        if self.entered is not None:
            self.entered.set()
            await self.release.wait()
        return self.responses.pop(0)


@asynccontextmanager
async def display(*, perpfinder=True):
    fixture = FundingMarkets()
    profile = DisplayProfile(DISPLAY_VENUES, HL, fixture=fixture, perpfinder=perpfinder)
    runtime = TerminalRuntime(display=profile)
    app = create_app(runtime)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8026"
        ) as client:
            yield fixture, profile, runtime, client


async def session(client, identity=HL):
    response = await client.post(
        "/api/v1/sessions",
        json={
            "mode": "live",
            "source_id": "live",
            "instrument_id": identity,
        },
    )
    assert response.status_code == 201, response.text
    frame = response.json()
    return {"session_id": frame["session_id"], "generation": frame["generation"]}


async def funding(client, action):
    return await client.post("/api/v1/display/funding", json=action)


def test_native_mixed_case_asset_is_not_aliased():
    now = 1_800_000_000
    stamp = datetime.fromtimestamp(now, timezone.utc).isoformat().replace("+00:00", "Z")
    document = payload(stamp=stamp, asset="kPEPE")
    exact = parse_funding(document, "kPEPE", received_at=now)
    assert exact["asset"] == "kPEPE"
    assert exact["rows"][0]["rate_1h"] == "0.0000125"
    for alias in ("KPEPE", "PEPE"):
        unmatched = parse_funding(document, alias, received_at=now)
        assert unmatched["quality"] == "unavailable"
        assert unmatched["rows"] == []


def test_exact_source_asset_and_numeric_bounds():
    now = 1_800_000_000
    stamp = datetime.fromtimestamp(now, timezone.utc).isoformat().replace("+00:00", "Z")
    document = json.loads(payload(stamp=stamp))
    document["rows"].insert(
        0, {"asset": "ETH", "exchanges": {"Other": {"rate1h": 0.5}}}
    )
    result = parse_funding(json.dumps(document).encode(), "BTC", received_at=now)
    assert result == {
        "asset": "BTC",
        "updated_at": stamp,
        "quality": "fresh",
        "rows": [
            {
                "venue": "Example",
                "rate_1h": "0.0000125",
                "raw_rate": "0.0001",
                "interval_hours": "8",
                "interval_source": "reported",
                "interval_age_ms": None,
            }
        ],
    }
    document["rows"][1]["exchanges"]["Example"]["rate1h"] = 2
    with pytest.raises(ValueError):
        parse_funding(json.dumps(document).encode(), "BTC", received_at=now)
    document["rows"][1]["exchanges"]["Example"]["rate1h"] = "NaN"
    with pytest.raises(ValueError):
        parse_funding(json.dumps(document).encode(), "BTC", received_at=now)
    document["rows"][1]["exchanges"]["Example"]["rate1h"] = None
    document["rows"].append(document["rows"][1])
    with pytest.raises(ValueError):
        parse_funding(json.dumps(document).encode(), "BTC", received_at=now)


def test_reference_freshness_and_interval_independent_quality():
    now = 1_800_000_000
    stamp = (
        datetime.fromtimestamp(now - 301, timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )
    result = parse_funding(payload(stamp=stamp), "BTC", received_at=now)
    assert result["quality"] == "stale" and result["rows"] == []
    fresh = datetime.fromtimestamp(now, timezone.utc).isoformat().replace("+00:00", "Z")
    result = parse_funding(
        payload(
            stamp=fresh,
            exchanges={
                "Example": {
                    "rate1h": "0.00001",
                    "rawRate": "0.00008",
                    "intervalHours": 8,
                    "intervalSource": "last-known",
                    "intervalAgeMs": 1000,
                }
            },
        ),
        "BTC",
        received_at=now,
    )
    assert result["quality"] == "partial"
    assert result["rows"][0]["interval_age_ms"] == "1000"
    assert result["rows"][0]["rate_1h"] == "0.00001"
    assert (
        parse_funding(payload(stamp=fresh, asset="ETH"), "BTC", received_at=now)["rows"]
        == []
    )
    assert (
        parse_funding(payload(stamp="invalid"), "BTC", received_at=now)["quality"]
        == "unavailable"
    )
    with pytest.raises(ValueError):
        parse_funding(b'{"updatedAt":1,"updatedAt":2}', "BTC", received_at=now)
    with pytest.raises(ValueError):
        parse_funding(
            payload(
                stamp=fresh,
                exchanges={
                    "Example": {
                        "rate1h": 0.1,
                        "intervalHours": 8,
                        "intervalAgeMs": 1,
                    }
                },
            ),
            "BTC",
            received_at=now,
        )
    with pytest.raises(ValueError):
        parse_funding(
            payload(
                stamp=fresh,
                exchanges={
                    "<img>": {
                        "rate1h": 0.1,
                        "intervalHours": 8,
                    }
                },
            ),
            "BTC",
            received_at=now,
        )
    with pytest.raises(ValueError):
        parse_funding(
            b'{"updatedAt":"2027-01-01T00:00:00Z","rows":[],"error":"denied"}',
            "BTC",
            received_at=now,
        )
    partial = parse_funding(
        payload(stamp=fresh, data_status="partial"), "BTC", received_at=now
    )
    assert partial["quality"] == "partial"


@pytest.mark.asyncio
async def test_manual_funding_is_pinned_and_global_single_flight():
    async with display() as (fixture, profile, runtime, client):
        discovery = await client.get("/api/v1/discovery")
        assert discovery.json()["perpfinder"] is True
        assert fixture.requests == []
        primary = await session(client)
        expected_stamp = json.loads(fixture.responses[0])["updatedAt"]
        fixture.entered, fixture.release = asyncio.Event(), asyncio.Event()
        task = asyncio.create_task(funding(client, primary))
        try:
            await asyncio.wait_for(fixture.entered.wait(), 3)
            other = await session(client)
            refused = await funding(client, other)
            assert refused.status_code == 429
            assert fixture.requests == ["BTC"]
        finally:
            fixture.release.set()
        result = await task
        assert result.status_code == 200, result.text
        assert result.json() == {
            "session_id": primary["session_id"],
            "generation": primary["generation"],
            "asset": "BTC",
            "updated_at": expected_stamp,
            "quality": "fresh",
            "rows": [
                {
                    "venue": "Example",
                    "rate_1h": "0.0000125",
                    "raw_rate": "0.0001",
                    "interval_hours": "8",
                    "interval_source": "reported",
                    "interval_age_ms": None,
                }
            ],
        }
        assert (await funding(client, other)).status_code == 429
        assert fixture.requests == ["BTC"]
        assert profile.transport.status()["http_requests"] == 0


@pytest.mark.asyncio
async def test_nondefault_perpetual_fixture_supplies_manual_ui_reference_only():
    async with perp_app() as (profile, runtime, client):
        created = await client.post(
            "/api/v1/sessions",
            json={
                "mode": "live",
                "source_id": "live",
                "instrument_id": HL,
            },
        )
        assert created.status_code == 201, created.text
        frame = created.json()
        assert frame["source"]["perpfinder"] is True
        assert profile.transport.status()["http_requests"] == 0
        result = await funding(
            client,
            {
                "session_id": frame["session_id"],
                "generation": frame["generation"],
            },
        )
        assert result.status_code == 200, result.text
        assert result.json()["rows"][0]["venue"] == "Authored Venue"
        assert result.json()["asset"] == "BTC"
        assert profile.transport.status()["http_requests"] == 0


@pytest.mark.asyncio
async def test_wrong_owner_obsolete_generation_and_expired_permission_do_not_fetch():
    async with display() as (fixture, profile, runtime, client):
        spot = await session(client, SPOT)
        assert (await funding(client, spot)).status_code == 403
        primary = await session(client)
        assert (
            await funding(client, {**primary, "generation": "0"})
        ).status_code == 409
        assert fixture.requests == []
        profile.transport._deadline = time.monotonic() - 1
        assert (await funding(client, primary)).status_code == 403
        assert fixture.requests == []
    async with display(perpfinder=False) as (fixture, profile, runtime, client):
        primary = await session(client)
        assert (await funding(client, primary)).status_code == 404
        assert fixture.requests == []


@pytest.mark.asyncio
async def test_malformed_reference_is_not_published_or_retried():
    async with display() as (fixture, profile, runtime, client):
        primary = await session(client)
        stamp = (
            datetime.now(timezone.utc)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z")
        )
        fixture.responses = [
            json.dumps(
                {
                    "updatedAt": stamp,
                    "rows": [
                        {
                            "asset": "BTC",
                            "exchanges": {
                                "bad": {"rate1h": "NaN", "intervalHours": 8},
                            },
                        }
                    ],
                }
            ).encode()
        ]
        response = await funding(client, primary)
        assert response.status_code == 503
        assert "NaN" not in response.text
        assert fixture.requests == ["BTC"]
        assert (await funding(client, primary)).status_code == 429
        assert fixture.requests == ["BTC"]


@pytest.mark.asyncio
async def test_expiry_while_fetching_drops_reference():
    async with display() as (fixture, profile, runtime, client):
        primary = await session(client)
        fixture.entered, fixture.release = asyncio.Event(), asyncio.Event()
        task = asyncio.create_task(funding(client, primary))
        try:
            await asyncio.wait_for(fixture.entered.wait(), 3)
            profile.transport._deadline = time.monotonic() - 1
        finally:
            fixture.release.set()
        assert (await task).status_code == 403
        assert fixture.requests == ["BTC"]


@pytest.mark.asyncio
async def test_generation_change_during_reference_drops_response():
    async with display() as (fixture, profile, runtime, client):
        primary = await session(client)
        fixture.entered, fixture.release = asyncio.Event(), asyncio.Event()
        task = asyncio.create_task(funding(client, primary))
        try:
            await asyncio.wait_for(fixture.entered.wait(), 3)
            runtime.get(primary["session_id"]).generation += 1
        finally:
            fixture.release.set()
        assert (await task).status_code == 409
        assert fixture.requests == ["BTC"]
