"""Authored CDE ticker frames; never provider observations or contract-size conversion."""

from dataclasses import replace
import json

import pytest

from src.workstation.adapters.coinbase import CoinbaseAdapter
from src.workstation.instruments import Instrument, InstrumentId, synthetic_instrument
from src.workstation.quote_protocol import QuoteProtocol, validate_quote_instrument


WIRE_TIME = "2023-11-14T22:13:20.123456789Z"
CDE_ID = "BIP-20DEC30-CDE"


def _cde() -> Instrument:
    row = {
        "product_id": CDE_ID,
        "product_type": "FUTURE",
        "product_venue": "FCM",
        "base_currency_id": "BTC",
        "quote_currency_id": "USD",
        "status": "online",
        "price_increment": "5",
        "base_increment": "1",
        "future_product_details": {
            "contract_code": "BIP",
            "contract_root_unit": "BTC",
            "contract_size": "0.01",
            "contract_expiry_type": "PERPETUAL",
            "contract_expiry": "2089-12-30T16:00:00Z",
        },
    }
    (item,) = (
        CoinbaseAdapter(include_us_perps=True)
        ._metadata_snapshot("authored-digest", [row], 1, True)
        .instruments
    )
    return item


def _spot() -> Instrument:
    item = synthetic_instrument(
        venue="coinbase",
        base="BTC",
        quote="USD",
        tick_size="0.01",
        lot_size="0.00000001",
        api_family="advanced-trade",
        native_symbol="BTC-USD",
        native_asset_id="BTC-USD",
        instrument_id=InstrumentId("coinbase:advanced-trade:spot:BTC-USD"),
    )
    return replace(
        item,
        base=replace(item.base, native_token_id="BTC"),
        quote=replace(item.quote, native_token_id="USD"),
    )


def _row(product_id: str = CDE_ID, **overrides):
    return {
        "product_id": product_id,
        "best_bid": "100000",
        "best_ask": "100005",
        "price": "100005",
        **overrides,
    }


def _frame(sequence: int, *rows: dict, channel: str = "ticker", timestamp=WIRE_TIME):
    return json.dumps(
        {
            "channel": channel,
            "sequence_num": sequence,
            "timestamp": timestamp,
            "events": [{"type": "update", "tickers": list(rows)}] if rows else [],
        },
        separators=(",", ":"),
    )


def test_cde_mixed_public_ticker_scope_keeps_exact_ids_and_distinct_size_units():
    cde, spot = _cde(), _spot()
    assert cde.instrument_id == "coinbase:advanced-cde:perpetual:BIP-20DEC30-CDE"
    assert cde.contract_value_currency == cde.base.asset_id
    assert cde.execution_access == "unsupported"
    protocol = QuoteProtocol((spot, cde))
    assert protocol.endpoint == "wss://advanced-trade-ws.coinbase.com"
    assert [json.loads(request.body) for request in protocol.requests] == [
        {"type": "subscribe", "channel": channel, "product_ids": ["BTC-USD", CDE_ID]}
        for channel in ("ticker", "heartbeats")
    ]
    updates = protocol.decode(
        _frame(
            0,
            _row(
                "BTC-USD",
                best_bid="100",
                best_ask="102",
                price="101.25",
                best_bid_quantity="0.12345",
                best_ask_quantity="2.5",
            ),
            _row(best_bid_quantity="not-a-contract", best_ask_quantity=None),
        )
    )
    assert [update.instrument_id for update in updates] == [
        spot.instrument_id,
        cde.instrument_id,
    ]
    assert updates[0].values == {
        "bid": "100",
        "ask": "102",
        "last": "101.25",
        "bid_size": "0.12345",
        "ask_size": "2.5",
        "spread": "2",
        "mid": "101",
    }
    assert updates[1].lane == "touch"
    assert updates[1].channel == "ticker"
    assert updates[1].exchange_ns == 1700000000123456789
    assert updates[1].values == {
        "bid": "100000",
        "ask": "100005",
        "last": "100005",
        "spread": "5",
        "mid": "100002.5",
    }
    assert (
        protocol.decode(
            _frame(1, channel="heartbeats", timestamp="2030-01-01T00:00:00Z")
        )
        == ()
    )
    (next_quote,) = protocol.decode(
        _frame(
            2,
            _row(
                best_bid="100005",
                best_ask="100010",
                price="100010",
                best_bid_quantity="5",
            ),
        )
    )
    assert next_quote.values == {
        "bid": "100005",
        "ask": "100010",
        "last": "100010",
        "spread": "5",
        "mid": "100007.5",
    }
    assert next_quote.exchange_ns == 1700000000123456789
    spot_without_last = _row(
        "BTC-USD",
        best_bid="101",
        best_ask="102",
        best_bid_quantity="0.12345",
        best_ask_quantity="2.5",
    )
    del spot_without_last["price"]
    (spot_update,) = protocol.decode(_frame(3, spot_without_last))
    assert spot_update.instrument_id == spot.instrument_id
    assert "last" not in spot_update.values
    assert spot_update.values["bid_size"] == "0.12345"


def test_cde_missing_ticker_last_and_sizes_never_infer_trade_or_contract_amount():
    cde = _cde()
    protocol = QuoteProtocol((cde,))
    (first,) = protocol.decode(_frame(0, _row()))
    assert first.values["last"] == "100005"
    row = _row(best_bid="100005", best_ask="100010")
    del row["price"]
    (changed,) = protocol.decode(_frame(1, row, timestamp=None))
    assert changed.exchange_ns is None
    assert changed.values == {
        "bid": "100005",
        "ask": "100010",
        "spread": "5",
        "mid": "100007.5",
    }
    assert "last" not in changed.values
    assert all("size" not in field for field in changed.values)


@pytest.mark.parametrize(
    "overrides",
    [
        {"best_bid": None},
        {"best_ask": "NaN"},
        {"best_bid": "0"},
        {"best_ask": "99995"},
        {"best_bid": "100001"},
        {"price": "100001"},
        {"price": None},
    ],
)
def test_cde_bad_prices_withdraw_only_affected_quote_not_spot(overrides):
    cde, spot = _cde(), _spot()
    protocol = QuoteProtocol((spot, cde))
    protocol.consume(
        _frame(
            0,
            _row("BTC-USD", best_bid="100", best_ask="102", price="101"),
            _row(),
        )
    )
    (withdrawal,) = protocol.consume(_frame(1, _row(**overrides)))
    assert withdrawal.instrument_id == cde.instrument_id
    assert withdrawal.values == {}
    (recovered,) = protocol.consume(
        _frame(2, _row("BTC-USD", best_bid="101", best_ask="102", price="101"))
    )
    assert recovered.instrument_id == spot.instrument_id
    assert recovered.values["bid"] == "101"
    (fresh,) = protocol.consume(_frame(3, _row(best_bid="100005", best_ask="100010")))
    assert fresh.instrument_id == cde.instrument_id
    assert fresh.values["mid"] == "100007.5"


@pytest.mark.parametrize("symbol", ["BTC-USD", "BIP-USD", "BIP-20DEC30-CDE-ALIAS"])
def test_cde_rejects_unknown_or_alias_ticker_without_consuming_sequence(symbol):
    protocol = QuoteProtocol((_cde(),))
    with pytest.raises(ValueError, match="outside scope"):
        protocol.consume(_frame(0, _row(symbol)))
    (valid,) = protocol.consume(_frame(0, _row()))
    assert valid.instrument_id == "coinbase:advanced-cde:perpetual:BIP-20DEC30-CDE"


def test_cde_requires_active_verified_native_metadata_and_no_alias_identity():
    item = _cde()
    for unavailable in (
        replace(item, status="suspended"),
        replace(item, status="unavailable"),
        replace(item, status="delisted"),
        replace(item, status="unknown"),
        replace(item, data_access="blocked"),
        replace(item, data_access="unsupported"),
    ):
        assert validate_quote_instrument(unavailable) is False
        with pytest.raises(ValueError):
            QuoteProtocol((unavailable,))
    for invalid in (
        replace(
            item,
            metadata_status="streaming_only",
            tick_size=None,
            lot_size=None,
            constraints=replace(
                item.constraints, price_rule="unconstrained", size_rule="unconstrained"
            ),
        ),
        replace(item, native_symbol="BTC-USD"),
        replace(
            item, instrument_id=InstrumentId("coinbase:advanced-trade:spot:BTC-USD")
        ),
        replace(item, native_asset_id="BIP-USD"),
        replace(item, contract_multiplier=item.contract_multiplier * 2),
        replace(item, contract_value_currency=item.quote.asset_id),
        replace(item, execution_access="unknown"),
        replace(item, execution_access="available"),
    ):
        with pytest.raises(ValueError):
            QuoteProtocol((invalid,))


def test_cde_refuses_analytical_channels_and_control_clocks_do_not_refresh_ticker():
    protocol = QuoteProtocol((_cde(),))
    for channel in ("level2", "market_trades", "candles"):
        with pytest.raises(ValueError):
            protocol.decode(_frame(0, _row(), channel=channel))
    (first,) = protocol.decode(_frame(0, _row()))
    assert first.lane == "touch" and first.channel == "ticker"
    assert (
        protocol.decode(
            _frame(1, channel="heartbeats", timestamp="2030-01-01T00:00:00Z")
        )
        == ()
    )
    assert protocol.decode(_frame(2, channel="subscriptions")) == ()
    (next_quote,) = protocol.decode(_frame(3, _row(), timestamp=None))
    assert next_quote.exchange_ns is None
    assert next_quote.values == first.values
