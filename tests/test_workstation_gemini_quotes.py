"""Authored native Gemini metadata and sockets; never provider observations."""

from dataclasses import replace
import json
from typing import Any

import pytest

from src.workstation.adapters.gemini import GeminiAdapter
from src.workstation.instruments import Instrument, InstrumentId, OrderConstraints
from src.workstation.quote_protocol import QuoteProtocol, validate_quote_instrument
from src.workstation.transport import PublicTransportError
from tests.test_workstation_quote_monitor import row, rows, running


WIRE_NS = 1_751_508_438_600_117_161


def instrument(base: str = "BTC") -> Instrument:
    # Decimal JSON numbers deliberately retain Gemini's native metadata schema.
    raw = (
        f'{{"symbol":"{base}USD","base_currency":"{base}",'
        '"quote_currency":"USD","tick_size":1e-8,'
        '"quote_increment":0.01,"min_order_size":"0.00001",'
        '"status":"open","wrap_enabled":false,"product_type":"spot",'
        '"contract_type":"vanilla","contract_price_currency":"USD"}'
    ).encode()
    return GeminiAdapter()._instrument(f"{base}USD", raw, 123)


def ticker(base: str = "BTC", sequence: int = 7, **fields: Any) -> dict[str, Any]:
    return {
        "u": sequence,
        "E": WIRE_NS,
        "s": f"{base.lower()}usd",
        "b": "100.00",
        "B": "0.12345678",
        "a": "102.00",
        "A": "2.00000000",
        **fields,
    }


def decode(protocol: QuoteProtocol, message: dict[str, Any]):
    return protocol.decode(json.dumps(message, separators=(",", ":")))


def test_native_spot_metadata_and_subscription_are_exact_and_bounded():
    members = tuple(instrument(base) for base in ("BTC", "ETH"))
    assert members[0].instrument_id == "gemini:ws-v1:spot:BTCUSD"
    assert all(validate_quote_instrument(item) for item in members)
    protocol = QuoteProtocol(members)
    (request,) = protocol.requests
    assert protocol.endpoint == request.endpoint_id == "wss://ws.gemini.com"
    assert request.method == "WS" and request.headers == ()
    assert json.loads(request.body) == {
        "id": "1",
        "method": "SUBSCRIBE",
        "params": ["btcusd@bookTicker", "ethusd@bookTicker"],
    }
    capacity = tuple(instrument(f"COIN{index}") for index in range(65))
    maximum = QuoteProtocol(capacity[:64])
    assert json.loads(maximum.requests[0].body)["params"] == [
        f"coin{index}usd@bookTicker" for index in range(64)
    ]
    with pytest.raises(ValueError, match="capacity"):
        QuoteProtocol(capacity)


def test_native_metadata_identity_cannot_admit_aliases_or_derivatives():
    item = instrument()
    invalid = (
        replace(
            item,
            metadata_status="streaming_only",
            tick_size=None,
            lot_size=None,
            constraints=OrderConstraints(
                price_rule="unconstrained", size_rule="unconstrained"
            ),
        ),
        replace(item, native_symbol="btcusd"),
        replace(item, instrument_id=InstrumentId("gemini:ws-v1:spot:ETHUSD")),
        replace(item, base=replace(item.base, ticker="ETH")),
        replace(item, quote=replace(item.quote, ticker="USDC")),
        replace(item, native_asset_id="ETHUSD"),
        replace(item, base=replace(item.base, native_token_id="wrapped-BTC")),
        replace(item, quote=replace(item.quote, native_token_id="USDC")),
        replace(
            item,
            market_type="perpetual",
            instrument_id=InstrumentId("gemini:ws-v1:perpetual:BTCUSD"),
        ),
        replace(item, api_family="derivatives"),
    )
    for candidate in invalid:
        with pytest.raises(ValueError):
            validate_quote_instrument(candidate)
    for candidate in (
        replace(item, status="suspended"),
        replace(item, data_access="blocked"),
        replace(item, data_access="unsupported"),
    ):
        assert not validate_quote_instrument(candidate)
        with pytest.raises(ValueError):
            QuoteProtocol((candidate,))


def test_native_nanoseconds_optional_ticker_last_and_per_symbol_monotonicity():
    btc, eth = instrument(), instrument("ETH")
    protocol = QuoteProtocol((btc, eth))
    assert decode(protocol, {"id": "1", "status": 200}) == ()
    (update,) = decode(protocol, ticker(c="101.25", C="0.00000001"))
    assert update.instrument_id == btc.instrument_id
    assert update.channel == "bookTicker" and update.lane == "touch"
    assert update.exchange_ns == WIRE_NS
    assert update.values == {
        "bid": "100.00",
        "ask": "102.00",
        "bid_size": "0.12345678",
        "ask_size": "2.00000000",
        "last": "101.25",
        "last_size": "0.00000001",
        "spread": "2.00",
        "mid": "101.00",
    }
    assert decode(protocol, ticker(sequence=7, b="99.00", E=WIRE_NS + 1)) == ()
    assert decode(protocol, ticker(sequence=6, b="98.00")) == ()
    # Update IDs are monotone per symbol, not contiguous or connection-wide.
    (other,) = decode(protocol, ticker("ETH", 1, b="200.00", a="202.00"))
    assert other.instrument_id == eth.instrument_id
    (newer,) = decode(protocol, ticker(sequence=900))
    assert "last" not in newer.values and "last_size" not in newer.values
    (price_only,) = decode(protocol, ticker(sequence=901, c="101.00"))
    assert price_only.values["last"] == "101.00"
    (size_only,) = decode(protocol, ticker(sequence=902, C="0.00000001"))
    assert size_only.values["last_size"] == "0.00000001"


@pytest.mark.parametrize(
    "fields",
    [
        {"s": "ethusd"},
        {"s": "BTCUSD"},
        {"s": "btcusdperp"},
        {"s": None},
        {"u": True},
        {"u": "8"},
        {"u": -1},
        {"E": None},
        {"E": True},
        {"E": "1751508438600117161"},
        {"E": -1},
        {"b": "102.00"},
        {"a": "99.00"},
        {"b": "100.001"},
        {"B": "0"},
        {"A": "0.000000001"},
        {"c": "NaN"},
        {"C": "-1"},
    ],
)
def test_invalid_quote_never_commits_sequence_or_observations(fields):
    protocol = QuoteProtocol((instrument(),))
    decode(protocol, ticker())
    with pytest.raises(ValueError):
        decode(protocol, ticker(sequence=8, **fields))
    (recovered,) = decode(protocol, ticker(sequence=8, b="99.00"))
    assert recovered.values["bid"] == "99.00"


@pytest.mark.parametrize(
    "message",
    [
        {"id": 1, "status": 200},
        {"id": "2", "status": 200},
        {"id": "1", "status": "200"},
        {"id": "1", "status": 200, "s": "ethusd"},
        {"stream": "btcusd@bookTicker", "data": ticker()},
        {"E": WIRE_NS, "s": "btcusd", "t": 5, "p": "101", "q": "1", "m": True},
        {"lastUpdateId": 7, "bids": [["100", "1"]], "asks": [["102", "1"]]},
    ],
)
def test_wrong_envelopes_and_individual_trades_are_not_quotes(message):
    with pytest.raises(ValueError):
        decode(QuoteProtocol((instrument(),)), message)


@pytest.mark.parametrize(
    "message",
    [
        {"id": "1", "status": 400},
        {"id": "1", "status": 429},
        {"id": "1", "status": 500},
        {"id": "1", "error": {"code": -1, "msg": "refused"}},
    ],
)
def test_native_subscription_rejections_are_terminal(message):
    with pytest.raises(PublicTransportError) as rejected:
        decode(QuoteProtocol((instrument(),)), message)
    assert rejected.value.reason == "blocked"


@pytest.mark.asyncio
async def test_monitor_shared_members_keep_native_clocks_sequences_and_idle_age():
    btc, eth = instrument(), instrument("ETH")
    async with running() as (monitor, factory, clock):
        assert monitor.snapshot("desk")["attempts"] == 0
        assert factory.sockets == []
        await monitor.replace("desk", (btc, eth))
        socket = await factory.ready()
        assert [json.loads(payload) for payload in socket.sent] == [
            {
                "id": "1",
                "method": "SUBSCRIBE",
                "params": ["btcusd@bookTicker", "ethusd@bookTicker"],
            }
        ]
        await socket.publish({"id": "1", "status": 200})
        assert all(item["state"] == "waiting" for item in rows(monitor))
        await socket.publish(ticker(c="101.00", C="0.00000001"))
        await socket.publish(ticker("ETH", 1, b="200.00", a="202.00"))
        await monitor.replace("peer", (eth, btc))
        assert monitor.snapshot("peer")["connections"] == 1
        assert monitor.snapshot("peer")["subscriptions"] == 2
        assert len(factory.sockets) == 1
        assert [item["instrument_id"] for item in rows(monitor, "peer")] == [
            eth.instrument_id,
            btc.instrument_id,
        ]
        first, second = rows(monitor)
        assert first["touch"]["exchange_ns"] == str(WIRE_NS)
        assert first["touch"]["last"] == "101.00"
        assert first["context"] is None and second["context"] is None
        assert second["touch"]["bid"] == "200.00"
        clock.now += 99
        await socket.publish(ticker(sequence=7, E=WIRE_NS + 1))
        await socket.publish(ticker("ETH", 0))
        await socket.publish({"id": "1", "status": 200})
        assert all(item["touch"]["age_ns"] == "99" for item in rows(monitor))
        clock.now += 1
        assert all(item["state"] == "stale" for item in rows(monitor))
        assert all(item["touch"] is None for item in rows(monitor))
        await socket.publish(ticker(sequence=1000, b="99.00"))
        current, quiet = rows(monitor)
        assert current["state"] == "current" and current["touch"]["age_ns"] == "0"
        assert "last" not in current["touch"] and "last_size" not in current["touch"]
        assert quiet["state"] == "stale" and quiet["touch"] is None
        await monitor.release("peer")
        assert not socket.closed.is_set()
        await monitor.release("desk")
        assert socket.closed.is_set()
        assert monitor.snapshot("desk")["connections"] == 0
        assert monitor.snapshot("desk")["subscriptions"] == 0
        await monitor.replace("desk", (btc,))
        fresh = await factory.ready()
        assert row(monitor)["touch"] is None
        await fresh.publish(ticker(sequence=1))
        assert row(monitor)["state"] == "current"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message",
    [
        ticker(b="103.00"),
        ticker("ETH", a="99.00"),
        ticker(s="solusd"),
        ticker(E=None),
        "{broken",
    ],
)
async def test_monitor_malformed_or_crossed_member_invalidates_whole_epoch(message):
    btc, eth = instrument(), instrument("ETH")
    async with running() as (monitor, factory, clock):
        await monitor.replace("desk", (btc, eth))
        socket = await factory.ready()
        await socket.publish(ticker(sequence=1))
        await socket.publish(ticker("ETH", 1))
        epoch = rows(monitor)[0]["epoch"]
        clock.now += 99
        socket.allow_close.clear()
        await socket.fault(message)
        assert all(item["state"] == "recovering" for item in rows(monitor))
        assert all(item["reason"] == "invalid_payload" for item in rows(monitor))
        assert all(item["touch"] is None for item in rows(monitor))
        assert monitor.snapshot("desk")["attempts"] == 1
        socket.allow_close.set()
        fresh = await factory.ready()
        assert socket.closed.is_set()
        assert rows(monitor)[0]["epoch"] != epoch
        assert all(item["touch"] is None for item in rows(monitor))
        await fresh.publish(ticker(sequence=1))
        assert rows(monitor)[0]["state"] == "current"
        assert rows(monitor)[1]["state"] == "waiting"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 429, 500])
async def test_monitor_refusal_clears_quotes_and_cannot_retry_by_changing_members(
    status,
):
    btc, eth = instrument(), instrument("ETH")
    async with running() as (monitor, factory, _):
        await monitor.replace("desk", (btc, eth))
        socket = await factory.ready()
        await socket.publish(ticker())
        await socket.fault({"id": "1", "status": status})
        await socket.closed.wait()
        assert all(item["state"] == "blocked" for item in rows(monitor))
        assert all(item["touch"] is None for item in rows(monitor))
        await monitor.replace("desk", (eth,))
        assert row(monitor)["state"] == "blocked"
        assert monitor.snapshot("desk")["attempts"] == 1
        assert len(factory.sockets) == 1
        await monitor.release("desk")
        await monitor.replace("desk", (btc,))
        fresh = await factory.ready()
        await fresh.publish(ticker(sequence=1))
        assert row(monitor)["state"] == "current"
