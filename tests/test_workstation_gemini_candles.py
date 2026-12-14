"""Gemini's verified spot candles are exact recent-only public history."""

import asyncio
from dataclasses import replace
from decimal import Decimal
import json

import pytest

from src.workstation import candles as module
from src.workstation.candles import (
    CandleService,
    GEMINI_INTERVALS,
    SECOND,
    native_request,
    parse_native,
    supported_intervals,
)
from src.workstation.instruments import AssetIdentity, Instrument

HOUR = 3600 * SECOND
START = 1700002800 * SECOND  # 2023-11-14 23:00 UTC
PRICE = "100.12345678901234567890123456789012345"
VOLUME = "0.00000000000000000000000000000000000001"


def product(symbol="BTCUSD"):
    return Instrument(
        instrument_id=f"gemini:ws-v1:spot:{symbol}",
        metadata_version="verified-gemini-fixture",
        venue="gemini",
        api_family="ws-v1",
        native_symbol=symbol,
        base=AssetIdentity("BTC", "BTC"),
        quote=AssetIdentity("USD", "USD"),
        tick_size=Decimal("0.01"),
        lot_size=Decimal("0.000001"),
    )


def row(start=START):
    return [start // 1_000_000, PRICE, "101", "99", "100.5", VOLUME]


@pytest.mark.parametrize("interval", GEMINI_INTERVALS)
def test_exact_public_spot_request_and_utc_intervals(interval):
    item = product()
    assert supported_intervals(item) == GEMINI_INTERVALS
    request = native_request(item, interval, 500, START + HOUR)
    assert request.method == "GET"
    assert request.endpoint_id == f"https://api.gemini.com/v2/candles/BTCUSD/{interval}"
    assert request.body is None
    assert not request.headers
    width = module.FIXED_SECONDS[interval] * SECOND
    start = START // width * width
    parsed = parse_native(
        json.dumps([row(start)]).encode(), item, interval, 1, start + width // 2
    )
    assert parsed[0].start_ns == start
    assert parsed[0].end_ns == start + width
    assert not parsed[0].wire(start + width // 2)["closed"]
    assert parsed[0].wire(start + width)["closed"]


def test_newest_first_rows_exact_decimals_gaps_limit_and_symbol_path():
    item = product("ETHUSD")
    assert native_request(item, "1h", 1, START).endpoint_id.endswith("/ETHUSD/1h")
    rows = [row(START), row(START - 2 * HOUR), row(START - 3 * HOUR)]
    raw = json.dumps(rows).replace('"' + PRICE + '"', PRICE).encode()
    parsed = parse_native(raw, item, "1h", 2, START + HOUR // 2)
    assert [bar.start_ns for bar in parsed] == [START - 2 * HOUR, START]
    assert parsed[-1].open == Decimal(PRICE)
    assert parsed[-1].volume == Decimal("1e-38")
    assert parsed[0].wire(START)["closed"] is True
    assert parsed[-1].wire(START + HOUR // 2)["closed"] is False
    assert parsed[-1].wire(START)["volume"] == VOLUME


@pytest.mark.parametrize(
    "bad, reason",
    (
        ([*row()[:-1]], "schema"),
        ([*row(), "extra"], "schema"),
        ([True, *row()[1:]], "timestamp"),
        ([row()[0] + 1, *row()[1:]], "unaligned"),
        ([*row()[:2], "98", *row()[3:]], "envelope"),
        ([*row()[:5], "-1"], "sign"),
        ([*row()[:1], "NaN", *row()[2:]], "decimal"),
    ),
)
def test_malformed_native_rows_are_rejected(bad, reason):
    with pytest.raises(ValueError, match=reason):
        parse_native(json.dumps([bad]).encode(), product(), "1h", 300, START + HOUR)


def test_duplicate_future_wrong_root_and_row_count_bounds():
    item = product()
    with pytest.raises(ValueError, match="duplicate"):
        parse_native(json.dumps([row(), row()]).encode(), item, "1h", 300, START)
    with pytest.raises(ValueError, match="future"):
        parse_native(json.dumps([row()]).encode(), item, "1h", 300, START - 1)
    for raw in (json.dumps({"candles": [row()]}), json.dumps([row()] * 1501)):
        with pytest.raises(ValueError, match="bound"):
            parse_native(raw.encode(), item, "1h", 300, START)


def test_unsupported_intervals_unverified_and_wrong_symbol_family():
    item = product()
    for interval in ("1d", "1w", "3m", "1M", "1D"):
        assert interval not in supported_intervals(item)
        with pytest.raises(ValueError, match="unsupported"):
            native_request(item, interval, 300, START)
        with pytest.raises(ValueError, match="unsupported"):
            parse_native(b"[]", item, interval, 300, START)
    for wrong in (
        replace(item, market_type="perpetual"),
        replace(item, api_family="artemis"),
        replace(item, native_symbol="btcusd"),
        replace(item, native_symbol="BTC/USD"),
        replace(item, native_symbol="ETHUSD"),
        replace(
            item,
            metadata_status="streaming_only",
            tick_size=None,
            lot_size=None,
            constraints=replace(
                item.constraints,
                price_rule="unconstrained",
                size_rule="unconstrained",
            ),
        ),
    ):
        assert supported_intervals(wrong) == ()
        with pytest.raises(ValueError, match="unsupported"):
            native_request(wrong, "1h", 300, START)
        with pytest.raises(ValueError, match="unsupported"):
            parse_native(b"[]", wrong, "1h", 300, START)


def test_recent_only_service_never_paginates_or_invents_history(monkeypatch):
    async def scenario():
        calls = []

        async def fetch(request, **kwargs):
            calls.append(request)
            return json.dumps([row()]).encode()

        monkeypatch.setattr(module, "fetch_public", fetch)
        monkeypatch.setattr(module.time, "time_ns", lambda: START + HOUR // 2)
        service = CandleService()
        item = product()
        latest = await service.query(item, "1h", 1)
        assert latest["status"] == "ready"
        assert latest["history"]["state"] == "limited"
        assert latest["history"]["pagination"] == "recent_only"
        assert latest["history"]["next_before_ns"] is None
        assert latest["history"]["max_bars"] == 500
        assert "gemini_recent_only" in latest["reasons"]
        assert latest["candles"][0]["closed"] is False
        older = await service.query(item, "1h", before_ns=str(START))
        assert older["history"]["state"] == "limited"
        assert older["history"]["pagination"] == "recent_only"
        assert older["history"]["next_before_ns"] is None
        assert older["reasons"] == ["gemini_recent_only"]
        assert older["candles"] == []
        unsupported = await service.query(item, "1d")
        assert unsupported["history"]["state"] == "unsupported"
        assert unsupported["reasons"] == ["unsupported_interval"]
        assert len(calls) == 1
        with pytest.raises(ValueError, match="recent-only"):
            native_request(item, "1h", 1, START, START)
        with pytest.raises(ValueError, match="recent-only"):
            parse_native(b"[]", item, "1h", 1, START, START)
        with pytest.raises(ValueError, match="limit"):
            await service.query(item, "1h", 501)

    asyncio.run(scenario())
