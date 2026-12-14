"""Authored offline quote messages, not provider observations or a tape fixture."""

from dataclasses import replace
from decimal import Decimal, localcontext
import json
from typing import Any

import pytest

from src.workstation.adapters.coinbase import CoinbaseAdapter
from src.workstation.adapters.hyperliquid import HyperliquidAdapter
from src.workstation.instruments import (
    Instrument,
    InstrumentId,
    OrderConstraints,
    synthetic_instrument,
)
from src.workstation.quote_protocol import QuoteProtocol, QuoteUpdate
from src.workstation.transport import PublicTransportError


VENUES = ("kraken", "coinbase", "binance-us", "hyperliquid")
WIRE_TIME = "2023-11-14T22:13:20.123456789Z"


def _instrument(venue: str, base: str = "BTC", quote: str = "USD") -> Instrument:
    if venue == "hyperliquid":
        metadata = HyperliquidAdapter().parse_metadata(
            {
                "collateralToken": 0,
                "universe": [
                    {"name": "BTC", "szDecimals": 5},
                    {"name": "ETH", "szDecimals": 4},
                ],
            },
            {
                "tokens": [
                    {"name": "USDC", "index": 0, "tokenId": "0x01", "szDecimals": 8},
                    {"name": "UBTC", "index": 1, "tokenId": "0x02", "szDecimals": 5},
                ],
                "universe": [{"name": "@1", "index": 1, "tokens": [1, 0]}],
            },
            fetch_wall_ns=1,
            payload_hash="authored-quote-metadata",
        )
        return replace(
            next(item for item in metadata.instruments if item.native_symbol == base),
            data_access="available",
        )
    family = {
        "kraken": "spot-v2",
        "coinbase": "advanced-trade",
        "binance-us": "spot-v3",
    }[venue]
    symbol = {
        "kraken": f"{base}/{quote}",
        "coinbase": f"{base}-{quote}",
        "binance-us": f"{base}{quote}",
    }[venue]
    instrument = synthetic_instrument(
        venue=venue,
        base=base,
        quote=quote,
        tick_size="0.01",
        lot_size="0.00000001",
        api_family=family,
        native_symbol=symbol,
        native_asset_id=symbol,
        instrument_id=InstrumentId(f"{venue}:{family}:spot:{symbol}"),
    )
    if venue == "coinbase":
        instrument = replace(
            instrument,
            base=replace(instrument.base, native_token_id=base),
            quote=replace(instrument.quote, native_token_id=quote),
        )
    return instrument


def _message(venue: str, **fields: Any) -> dict[str, Any]:
    if venue == "kraken":
        return {
            "channel": "ticker",
            "type": "update",
            "data": [
                {
                    "symbol": "BTC/USD",
                    "bid": "100",
                    "ask": "102",
                    "bid_qty": "0.12345",
                    "ask_qty": "2.5",
                    "last": "101.25",
                    "timestamp": WIRE_TIME,
                    **fields,
                }
            ],
        }
    if venue == "coinbase":
        return {
            "channel": "ticker",
            "sequence_num": 0,
            "timestamp": WIRE_TIME,
            "events": [
                {
                    "type": "update",
                    "tickers": [
                        {
                            "type": "ticker",
                            "product_id": "BTC-USD",
                            "best_bid": "100",
                            "best_ask": "102",
                            "best_bid_quantity": "0.12345",
                            "best_ask_quantity": "2.5",
                            "price": "101.25",
                            **fields,
                        }
                    ],
                }
            ],
        }
    if venue == "binance-us":
        return {
            "stream": "btcusd@bookTicker",
            "data": {
                "u": 7,
                "s": "BTCUSD",
                "b": "100",
                "a": "102",
                "B": "0.12345",
                "A": "2.5",
                **fields,
            },
        }
    return {
        "channel": "bbo",
        "data": {
            "coin": "BTC",
            "time": 1700000000123,
            "bbo": [
                {"px": "100", "sz": "0.12345", "n": 2},
                {"px": "102", "sz": "2.5", "n": 3},
            ],
            **fields,
        },
    }


def _decode(
    protocol: QuoteProtocol, message: dict[str, Any]
) -> tuple[QuoteUpdate, ...]:
    return protocol.decode(json.dumps(message, separators=(",", ":")))


def _context(**fields: Any) -> dict[str, Any]:
    return {
        "channel": "activeAssetCtx",
        "data": {"coin": "BTC", "ctx": fields},
    }


@pytest.mark.parametrize(
    ("venue", "endpoint", "bodies"),
    [
        (
            "kraken",
            "wss://ws.kraken.com/v2",
            [
                {
                    "method": "subscribe",
                    "params": {
                        "channel": "ticker",
                        "symbol": ["BTC/USD", "ETH/USD"],
                        "event_trigger": "bbo",
                        "snapshot": True,
                    },
                }
            ],
        ),
        (
            "coinbase",
            "wss://advanced-trade-ws.coinbase.com",
            [
                {
                    "type": "subscribe",
                    "product_ids": ["BTC-USD", "ETH-USD"],
                    "channel": "ticker",
                },
                {
                    "type": "subscribe",
                    "product_ids": ["BTC-USD", "ETH-USD"],
                    "channel": "heartbeats",
                },
            ],
        ),
        (
            "binance-us",
            "wss://stream.binance.us:9443/stream",
            [
                {
                    "method": "SUBSCRIBE",
                    "params": ["btcusd@bookTicker", "ethusd@bookTicker"],
                    "id": 1,
                }
            ],
        ),
        (
            "hyperliquid",
            "wss://api.hyperliquid.xyz/ws",
            [
                {"method": "subscribe", "subscription": {"type": kind, "coin": coin}}
                for coin in ("BTC", "ETH")
                for kind in ("bbo", "activeAssetCtx")
            ],
        ),
    ],
)
def test_subscriptions_are_exact_public_market_scope(
    venue: str, endpoint: str, bodies: list[dict[str, Any]]
):
    protocol = QuoteProtocol((_instrument(venue), _instrument(venue, "ETH")))
    assert protocol.endpoint == endpoint
    assert [json.loads(request.body) for request in protocol.requests] == bodies
    assert all(request.method == "WS" for request in protocol.requests)
    assert all(request.endpoint_id == endpoint for request in protocol.requests)
    assert all(request.headers == () for request in protocol.requests)


@pytest.mark.parametrize("venue", VENUES)
def test_quotes_preserve_identity_lane_values_and_only_wire_time(venue: str):
    item = _instrument(venue)
    (update,) = _decode(QuoteProtocol((item,)), _message(venue))
    assert update.instrument_id == item.instrument_id
    assert update.lane == "touch"
    assert (
        update.channel
        == {
            "kraken": "ticker",
            "coinbase": "ticker",
            "binance-us": "bookTicker",
            "hyperliquid": "bbo",
        }[venue]
    )
    expected = {
        "bid": "100",
        "ask": "102",
        "bid_size": "0.12345",
        "ask_size": "2.5",
        "mid": "101",
        "spread": "2",
    }
    if venue in ("kraken", "coinbase"):
        expected["last"] = "101.25"
    assert update.values == expected
    assert (
        update.exchange_ns
        == {
            "kraken": 1700000000123456789,
            "coinbase": 1700000000123456789,
            "binance-us": None,
            "hyperliquid": 1700000000123000000,
        }[venue]
    )


@pytest.mark.parametrize("venue", VENUES[:3])
def test_exact_quantities_and_sub_float_spreads_ignore_ambient_decimal_context(
    venue: str,
):
    item = replace(_instrument(venue), tick_size=Decimal("0.00000001"))
    bid, ask = "10000000000000000.00000001", "10000000000000000.00000002"
    size = "9007199254740993.12345678"
    fields = {
        "kraken": {"bid": bid, "ask": ask, "bid_qty": size, "last": bid},
        "coinbase": {
            "best_bid": bid,
            "best_ask": ask,
            "best_bid_quantity": size,
            "price": bid,
        },
        "binance-us": {"b": bid, "a": ask, "B": size},
    }[venue]
    payload = json.dumps(_message(venue, **fields))
    if venue == "kraken":
        # Kraken publishes JSON numbers; do not route their authored digits via float.
        for value in (bid, ask, size):
            payload = payload.replace(f'"{value}"', value)
    with localcontext() as context:
        context.prec = 6
        (update,) = QuoteProtocol((item,)).decode(payload.encode())
    assert update.values["bid"] == bid
    assert update.values["ask"] == ask
    assert update.values["bid_size"] == size
    assert update.values["spread"] == "0.00000001"
    assert update.values["mid"] == "10000000000000000.000000015"


@pytest.mark.parametrize(
    ("venue", "control"),
    [
        ("kraken", {"channel": "heartbeat"}),
        ("kraken", {"channel": "status", "data": [{"system": "online"}]}),
        (
            "kraken",
            {
                "method": "subscribe",
                "success": True,
                "result": {"channel": "ticker", "symbol": "BTC/USD"},
            },
        ),
        (
            "coinbase",
            {"channel": "subscriptions", "sequence_num": 0, "events": []},
        ),
        (
            "coinbase",
            {
                "channel": "heartbeats",
                "sequence_num": 0,
                "events": [{"heartbeat_counter": "1", "current_time": WIRE_TIME}],
            },
        ),
        ("binance-us", {"result": None, "id": 1}),
        ("hyperliquid", {"channel": "pong"}),
        (
            "hyperliquid",
            {
                "channel": "subscriptionResponse",
                "data": {
                    "method": "subscribe",
                    "subscription": {"type": "bbo", "coin": "BTC"},
                },
            },
        ),
    ],
)
def test_control_messages_never_supply_market_evidence(
    venue: str, control: dict[str, Any]
):
    assert _decode(QuoteProtocol((_instrument(venue),)), control) == ()


@pytest.mark.parametrize(
    ("venue", "refusal"),
    [
        ("kraken", {"method": "subscribe", "success": False, "error": "denied"}),
        ("coinbase", {"type": "error", "message": "subscription denied"}),
        ("binance-us", {"code": -1121, "msg": "subscription denied"}),
        ("hyperliquid", {"channel": "error", "data": "subscription denied"}),
    ],
)
def test_explicit_refusals_are_blocked_not_empty_quotes(
    venue: str, refusal: dict[str, Any]
):
    with pytest.raises(PublicTransportError) as failure:
        _decode(QuoteProtocol((_instrument(venue),)), refusal)
    assert failure.value.reason == "blocked"


@pytest.mark.parametrize("venue", VENUES)
@pytest.mark.parametrize("status", ["suspended", "delisted", "unavailable", "unknown"])
def test_inactive_metadata_is_refused(venue: str, status: str):
    with pytest.raises(ValueError):
        QuoteProtocol((replace(_instrument(venue), status=status),))


@pytest.mark.parametrize("venue", VENUES)
@pytest.mark.parametrize("access", ["blocked", "unsupported"])
def test_denied_metadata_is_refused(venue: str, access: str):
    with pytest.raises(ValueError):
        QuoteProtocol((replace(_instrument(venue), data_access=access),))


@pytest.mark.parametrize("base", ["USDT", "EURC"])
def test_coinbase_distinct_usdc_products_require_native_nonalias_metadata(base):
    row = {
        "product_id": f"{base}-USDC",
        "base_currency_id": base,
        "quote_currency_id": "USDC",
        "price_increment": "0.000001",
        "base_increment": "0.00000001",
        "base_min_size": "0.00000001",
        "base_max_size": "1000000",
        "quote_min_size": "0",
        "quote_max_size": "1000000",
        "status": "online",
        "alias": "",
    }
    adapter = CoinbaseAdapter()
    item = adapter._metadata_instrument(row, "authored", 1, True)
    protocol = QuoteProtocol((item,))
    (update,) = _decode(
        protocol,
        _message(
            "coinbase",
            product_id=f"{base}-USDC",
            best_bid="0.999999",
            best_ask="1.000001",
            price="1",
        ),
    )
    assert update.instrument_id == f"coinbase:advanced-trade:spot:{base}-USDC"
    assert update.values["spread"] == "0.000002"
    assert update.values["mid"] == "1.000000"
    for bad in (
        replace(item, native_asset_id=f"{base}-USD"),
        replace(item, base=replace(item.base, native_token_id=None)),
        replace(item, base=replace(item.base, native_token_id="BTC")),
        replace(item, quote=replace(item.quote, native_token_id="USD")),
        replace(item, quote=replace(item.quote, ticker="USD")),
        adapter._metadata_instrument(
            {**row, "alias": f"{base}-USD"}, "authored", 1, True
        ),
    ):
        with pytest.raises(ValueError):
            QuoteProtocol((bad,))


@pytest.mark.parametrize("base", ["BTC", "ETH", "SOL", "HYPE"])
def test_coinbase_other_usdc_products_remain_refused_without_alias_flag(base):
    item = _instrument("coinbase", base, "USDC")
    item = replace(
        item,
        base=replace(item.base, native_token_id=base),
        quote=replace(item.quote, native_token_id="USDC"),
    )
    with pytest.raises(ValueError, match="unified alias"):
        QuoteProtocol((item,))


@pytest.mark.parametrize(
    ("base", "quote"), [("DOGE", "EUR"), ("PEPE", "USDT"), ("ETH", "BTC")]
)
def test_coinbase_broad_non_usd_quotes_keep_exact_native_identity(base, quote):
    item = _instrument("coinbase", base, quote)
    protocol = QuoteProtocol((item,))
    (update,) = _decode(protocol, _message("coinbase", product_id=f"{base}-{quote}"))
    assert update.instrument_id == f"coinbase:advanced-trade:spot:{base}-{quote}"
    assert update.values["bid_size"] == "0.12345"
    assert update.values["spread"] == "2"


def test_hyperliquid_scaled_native_name_is_not_remapped_to_another_asset():
    snapshot = HyperliquidAdapter().parse_metadata(
        {
            "collateralToken": 0,
            "universe": [{"name": "kPEPE", "szDecimals": 0}],
        },
        {
            "tokens": [
                {"name": "USDC", "index": 0, "tokenId": "0x01", "szDecimals": 8}
            ],
            "universe": [],
        },
        fetch_wall_ns=1,
        payload_hash="authored-scaled-name",
    )
    (item,) = snapshot.instruments
    assert item.base.asset_id == "kPEPE"
    assert item.base.reference_asset_id is None
    assert item.reference_multiplier is None
    protocol = QuoteProtocol((item,))
    (update,) = _decode(
        protocol,
        _message(
            "hyperliquid",
            coin="kPEPE",
            bbo=[
                {"px": "100", "sz": "1", "n": 1},
                {"px": "102", "sz": "2", "n": 1},
            ],
        ),
    )
    assert update.instrument_id == "hyperliquid:info:perpetual:kPEPE"
    assert update.values["bid"] == "100"
    assert update.values["bid_size"] == "1"


def test_coinbase_rejected_alias_row_cannot_consume_sequence_for_distinct_product():
    item = _instrument("coinbase", "USDT", "USDC")
    item = replace(
        item,
        base=replace(item.base, native_token_id="USDT"),
        quote=replace(item.quote, native_token_id="USDC"),
    )
    protocol = QuoteProtocol((item,))
    message = _message("coinbase", product_id="USDT-USDC")
    message["events"][0]["tickers"].append(
        {**message["events"][0]["tickers"][0], "product_id": "BTC-USDC"}
    )
    with pytest.raises(ValueError, match="outside scope"):
        protocol.consume(json.dumps(message))
    message["events"][0]["tickers"].pop()
    (update,) = protocol.consume(json.dumps(message))
    assert update.instrument_id == item.instrument_id
    assert update.values["bid"] == "100"


def test_unverified_metadata_empty_scope_and_ambiguous_native_mapping_are_refused():
    item = _instrument("kraken")
    unverified = replace(
        item,
        tick_size=None,
        lot_size=None,
        metadata_status="streaming_only",
        constraints=OrderConstraints(
            price_rule="unconstrained", size_rule="unconstrained"
        ),
    )
    collision = replace(item, instrument_id=InstrumentId("authored:other-identity"))
    scopes = (
        (),
        (unverified,),
        (item, item),
        (item, collision),
        (item, replace(item, metadata_version="another-version")),
        (item, _instrument("coinbase")),
        (replace(item, api_family="spot-v1"),),
        (replace(item, market_type="perpetual"),),
        (replace(_instrument("binance-us"), venue="binance-global"),),
        (replace(_instrument("hyperliquid"), dex_namespace="builder"),),
        (_instrument("coinbase", quote="USDC"),),
    )
    for scope in scopes:
        with pytest.raises(ValueError):
            QuoteProtocol(scope)


@pytest.mark.parametrize("venue", VENUES)
@pytest.mark.parametrize("mismatch", ["instrument_id", "native_symbol"])
def test_single_instrument_cannot_rewrite_another_products_canonical_identity(
    venue: str, mismatch: str
):
    item = _instrument(venue)
    other = _instrument(venue, "ETH")
    conflicting = (
        replace(item, instrument_id=other.instrument_id)
        if mismatch == "instrument_id"
        else replace(item, native_symbol=other.native_symbol)
    )
    with pytest.raises(ValueError):
        QuoteProtocol((conflicting,))

    (update,) = _decode(QuoteProtocol((item,)), _message(venue))
    assert update.instrument_id == item.instrument_id
    assert update.instrument_id != other.instrument_id
    assert update.values["bid"] == "100"


@pytest.mark.parametrize(
    ("venue", "fields"),
    [
        ("kraken", {"symbol": "ETH/USD"}),
        ("coinbase", {"product_id": "ETH-USD"}),
        ("coinbase", {"product_id": "BTC-USDC"}),
        ("binance-us", {"s": "ETHUSD"}),
        ("hyperliquid", {"coin": "ETH"}),
        ("hyperliquid", {"coin": "builder:BTC"}),
    ],
)
def test_unsubscribed_native_products_are_not_relabelled(
    venue: str, fields: dict[str, Any]
):
    with pytest.raises(ValueError):
        _decode(QuoteProtocol((_instrument(venue),)), _message(venue, **fields))


@pytest.mark.parametrize(
    ("venue", "channel"),
    [
        ("kraken", "book"),
        ("coinbase", "ticker_batch"),
        ("coinbase", "market_trades"),
        ("hyperliquid", "l2Book"),
        ("hyperliquid", "allMids"),
        ("hyperliquid", "activeSpotAssetCtx"),
    ],
)
def test_wrong_channels_cannot_impersonate_quote_lanes(venue: str, channel: str):
    message = _message(venue)
    message["channel"] = channel
    with pytest.raises(ValueError):
        _decode(QuoteProtocol((_instrument(venue),)), message)


@pytest.mark.parametrize(
    "stream", ["ethusd@bookTicker", "btcusd@depth5", "!bookTicker"]
)
def test_binance_combined_wrapper_must_match_the_native_book_ticker(stream: str):
    message = _message("binance-us")
    message["stream"] = stream
    with pytest.raises(ValueError):
        _decode(QuoteProtocol((_instrument("binance-us"),)), message)


@pytest.mark.parametrize("venue", VENUES)
@pytest.mark.parametrize(
    "kind",
    [
        "off_price",
        "off_size",
        "crossed",
        "locked",
        "zero_price",
        "zero_size",
        "negative_size",
    ],
)
def test_invalid_geometry_and_native_increments_are_refused(venue: str, kind: str):
    message = _message(venue)
    price = {
        "off_price": "100.001",
        "crossed": "103",
        "locked": "102",
        "zero_price": "0",
    }.get(kind)
    size = {
        "off_size": "0.123456789",
        "zero_size": "0",
        "negative_size": "-1",
    }.get(kind)
    if venue == "kraken":
        row = message["data"][0]
        price_key, size_key = "bid", "bid_qty"
    elif venue == "coinbase":
        row = message["events"][0]["tickers"][0]
        price_key, size_key = "best_bid", "best_bid_quantity"
    elif venue == "binance-us":
        row = message["data"]
        price_key, size_key = "b", "B"
    else:
        row = message["data"]["bbo"][0]
        price_key, size_key = "px", "sz"
    if price is not None:
        row[price_key] = price
    if size is not None:
        row[size_key] = size
    with pytest.raises(ValueError):
        _decode(QuoteProtocol((_instrument(venue),)), message)


@pytest.mark.parametrize("channel", ["subscriptions", "heartbeats", "ticker"])
@pytest.mark.parametrize("sequence", [1, 7])
def test_coinbase_first_frame_requires_zero_without_consuming_rejected_sequence(
    channel: str, sequence: int
):
    item = _instrument("coinbase")
    protocol = QuoteProtocol((item,))
    first = (
        _message("coinbase")
        if channel == "ticker"
        else {"channel": channel, "events": []}
    )
    first["sequence_num"] = sequence
    with pytest.raises(ValueError):
        _decode(protocol, first)

    first["sequence_num"] = 0
    recovered = _decode(protocol, first)
    if channel == "ticker":
        (update,) = recovered
        assert update.instrument_id == item.instrument_id
        assert update.values["bid"] == "100"
    else:
        assert recovered == ()

    following = _message("coinbase", best_bid="101")
    following["sequence_num"] = 1
    (update,) = _decode(protocol, following)
    assert update.instrument_id == item.instrument_id
    assert update.values["bid"] == "101"
    assert _decode(protocol, following) == ()


def test_coinbase_controls_consume_connection_sequence_and_reconnect_resets_it():
    item = _instrument("coinbase")
    protocol = QuoteProtocol((item,))
    (first,) = _decode(protocol, _message("coinbase"))
    assert first.values["last"] == "101.25"
    heartbeat = {"channel": "heartbeats", "sequence_num": 1, "events": []}
    assert _decode(protocol, heartbeat) == ()
    next_message = _message("coinbase", best_bid="101")
    next_message["sequence_num"] = 2
    (second,) = _decode(protocol, next_message)
    assert second.values["bid"] == "101"
    assert _decode(protocol, next_message) == ()
    assert _decode(protocol, _message("coinbase")) == ()
    next_message["sequence_num"] = 4
    with pytest.raises(ValueError):
        _decode(protocol, next_message)
    (reconnected,) = _decode(QuoteProtocol((item,)), _message("coinbase"))
    assert reconnected.values["bid"] == "100"


def test_binance_update_ids_are_noncontiguous_and_symbol_and_connection_scoped():
    item = _instrument("binance-us")
    other = _instrument("binance-us", "ETH")
    protocol = QuoteProtocol((item, other))
    (first,) = _decode(protocol, _message("binance-us"))
    assert first.values["bid"] == "100"
    newer = _message("binance-us", u=900, b="101")
    (second,) = _decode(protocol, newer)
    assert second.values["bid"] == "101"
    assert _decode(protocol, newer) == ()
    assert _decode(protocol, _message("binance-us", u=8)) == ()
    eth = _message("binance-us", u=1, s="ETHUSD", b="99")
    eth["stream"] = "ethusd@bookTicker"
    (independent,) = _decode(protocol, eth)
    assert independent.instrument_id == other.instrument_id
    assert independent.values["bid"] == "99"
    (reconnected,) = _decode(QuoteProtocol((item,)), _message("binance-us", u=1))
    assert reconnected.values["bid"] == "100"


def test_coinbase_multi_product_failure_is_atomic_including_sequence_state():
    protocol = QuoteProtocol((_instrument("coinbase"), _instrument("coinbase", "ETH")))
    message = _message("coinbase")
    tickers = message["events"][0]["tickers"]
    tickers.append({**tickers[0], "product_id": "ETH-USD", "best_bid": "103"})
    with pytest.raises(ValueError):
        _decode(protocol, message)
    tickers[1]["best_bid"] = "99"
    updates = _decode(protocol, message)
    assert [(update.instrument_id, update.values["bid"]) for update in updates] == [
        ("coinbase:advanced-trade:spot:BTC-USD", "100"),
        ("coinbase:advanced-trade:spot:ETH-USD", "99"),
    ]


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"best_ask": None},
        {"best_bid": "not-a-price"},
        {"best_ask_quantity": "0"},
        {"best_bid": "100.001"},
        {"price": "0"},
        {"best_bid": "102"},
    ],
)
def test_coinbase_discard_requires_intact_scope_and_sequence(bad_fields):
    item = _instrument("coinbase")
    protocol = QuoteProtocol((item,))
    invalid = _message("coinbase", **bad_fields)
    invalid["sequence_num"] = 1
    with pytest.raises(ValueError, match="sequence gap"):
        protocol.consume(json.dumps(invalid))
    invalid["sequence_num"] = 0
    tickers = invalid["events"][0]["tickers"]
    tickers.append({**tickers[0], "product_id": "BTC-USDC"})
    with pytest.raises(ValueError, match="outside scope"):
        protocol.consume(json.dumps(invalid))
    tickers.pop()
    (withdrawal,) = protocol.consume(json.dumps(invalid))
    assert withdrawal.instrument_id == item.instrument_id
    assert withdrawal.values == {}
    assert protocol.consume(json.dumps(_message("coinbase"))) == ()
    following = _message("coinbase")
    following["sequence_num"] = 1
    (fresh,) = protocol.consume(json.dumps(following))
    assert fresh.values["mid"] == "101"


def test_coinbase_consume_withdraws_whole_invalid_batch_and_recovers_atomically():
    btc, eth = _instrument("coinbase"), _instrument("coinbase", "ETH")
    protocol = QuoteProtocol((btc, eth))
    batch = _message("coinbase")
    batch["events"].append(
        {
            "type": "update",
            "tickers": [
                {
                    "product_id": eth.native_symbol,
                    "best_bid": "103",
                    "best_ask": "102",
                }
            ],
        }
    )
    withdrawn = protocol.consume(json.dumps(batch))
    assert [(update.instrument_id, update.values) for update in withdrawn] == [
        (btc.instrument_id, {}),
        (eth.instrument_id, {}),
    ]
    assert all(update.lane == "touch" for update in withdrawn)
    batch["events"][1]["tickers"][0]["best_bid"] = "99"
    assert protocol.consume(json.dumps(batch)) == ()
    batch["sequence_num"] = 2
    with pytest.raises(ValueError, match="sequence gap"):
        protocol.consume(json.dumps(batch))
    batch["sequence_num"] = 1
    recovered = protocol.consume(json.dumps(batch))
    assert [(update.instrument_id, update.values["bid"]) for update in recovered] == [
        (btc.instrument_id, "100"),
        (eth.instrument_id, "99"),
    ]


@pytest.mark.parametrize("sequence", [0, 1, 3])
def test_coinbase_refusal_is_not_discarded_as_duplicate_or_unusable_ticker(sequence):
    protocol = QuoteProtocol((_instrument("coinbase"),))
    protocol.consume(json.dumps(_message("coinbase", best_bid="103")))
    refusal = _message("coinbase", best_bid="103")
    refusal["sequence_num"] = sequence
    refusal["error"] = "authored policy refusal"
    with pytest.raises(PublicTransportError) as failure:
        protocol.consume(json.dumps(refusal))
    assert failure.value.reason == "blocked"


def test_coinbase_ticker_price_is_published_last_not_a_trade_or_maker_side_quote():
    message = _message("coinbase", price="98", side="BUY")
    (update,) = _decode(QuoteProtocol((_instrument("coinbase"),)), message)
    assert update.channel == "ticker"
    assert update.lane == "touch"
    assert update.values == {
        "bid": "100",
        "ask": "102",
        "bid_size": "0.12345",
        "ask_size": "2.5",
        "last": "98",
        "mid": "101",
        "spread": "2",
    }


@pytest.mark.parametrize("venue", ("kraken", "coinbase"))
def test_missing_published_last_is_not_filled_from_midpoint_or_previous_quote(
    venue: str,
):
    protocol = QuoteProtocol((_instrument(venue),))
    message = _message(venue)
    (first,) = _decode(protocol, message)
    assert first.values["last"] == "101.25"
    if venue == "kraken":
        del message["data"][0]["last"]
    else:
        del message["events"][0]["tickers"][0]["price"]
        message["sequence_num"] = 1
    (update,) = _decode(protocol, message)
    assert "last" not in update.values
    assert update.values["mid"] == "101"


@pytest.mark.parametrize("missing_side", [0, 1, None])
@pytest.mark.parametrize("stamp", [0, 1700000000123])
def test_hyperliquid_nullable_sides_do_not_fabricate_other_side_last_or_mid(
    missing_side: int | None,
    stamp: int,
):
    protocol = QuoteProtocol((_instrument("hyperliquid"),))
    message = _message("hyperliquid", time=stamp)
    (first,) = _decode(protocol, message)
    assert first.values["mid"] == "101"
    sides = message["data"]["bbo"]
    if missing_side is None:
        sides[:] = [None, None]
        expected = {}
    else:
        sides[missing_side] = None
        expected = (
            {"ask": "102", "ask_size": "2.5"}
            if missing_side == 0
            else {"bid": "100", "bid_size": "0.12345"}
        )
    (update,) = _decode(protocol, message)
    assert update.lane == "touch"
    assert update.exchange_ns == stamp * 1_000_000
    assert update.values == expected


@pytest.mark.parametrize(
    "clock",
    [
        {},
        {"time": None},
        {"time": True},
        {"time": -1},
        {"time": "0"},
        {"time": 0.5},
        {"time": []},
        {"time": {}},
    ],
)
def test_hyperliquid_bbo_requires_native_clock_without_mutating_dedup(clock):
    protocol = QuoteProtocol((_instrument("hyperliquid"),))
    original = _message("hyperliquid", time=0)
    (first,) = _decode(protocol, original)
    assert first.exchange_ns == 0
    message = _message("hyperliquid")
    message["data"]["bbo"][0]["px"] = "101"
    del message["data"]["time"]
    message["data"].update(clock)
    with pytest.raises(ValueError):
        _decode(protocol, message)
    assert _decode(protocol, original) == ()
    message["data"]["time"] = 0
    (corrected,) = _decode(protocol, message)
    assert corrected.exchange_ns == 0
    assert corrected.values["bid"] == "101"
    assert _decode(protocol, message) == ()


@pytest.mark.parametrize(
    ("symbol", "channel"),
    [("BTC", "activeAssetCtx"), ("@1", "activeSpotAssetCtx")],
)
@pytest.mark.parametrize(
    "extension",
    [
        {},
        {"time": 0},
        {"time": 1700000000123},
        {"time": None},
        {"time": "not-a-clock"},
    ],
)
def test_hyperliquid_context_extensions_never_supply_clock_or_refresh_content(
    symbol,
    channel,
    extension,
):
    protocol = QuoteProtocol((_instrument("hyperliquid", symbol),))
    context_fields = {
        "markPx": "100.123456",
        "midPx": None,
        "prevDayPx": "99",
        "dayNtlVlm": "123",
        "dayBaseVlm": "4",
    }
    message = {
        "channel": channel,
        "data": {
            "coin": symbol,
            "ctx": context_fields,
            **extension,
        },
    }
    (context,) = _decode(protocol, message)
    assert context.channel == channel
    assert context.lane == "context"
    assert context.exchange_ns is None
    expected = {"mark": "100.123456", "day_notional_volume": "123"}
    assert context.values == expected
    message["data"]["time"] = 1700000000124
    assert _decode(protocol, message) == ()
    del message["data"]["time"]
    message["data"]["ctx"]["midPx"] = "100.5"
    assert _decode(protocol, message) == ()
    message["data"]["ctx"]["markPx"] = "101.123456"
    (changed,) = _decode(protocol, message)
    assert changed.exchange_ns is None
    expected["mark"] = "101.123456"
    assert changed.values == expected


def test_hyperliquid_context_preserves_missing_zero_and_non_book_precision():
    protocol = QuoteProtocol((_instrument("hyperliquid"),))
    (context,) = _decode(
        protocol,
        _context(
            markPx="100.123456789",
            funding="0",
            openInterest="0",
            dayNtlVlm="0",
        ),
    )
    assert context.lane == "context"
    assert context.channel == "activeAssetCtx"
    assert context.exchange_ns is None
    assert context.values == {
        "mark": "100.123456789",
        "funding": "0",
        "open_interest": "0",
        "day_notional_volume": "0",
    }
    (next_context,) = _decode(
        protocol,
        _context(
            oraclePx="99.987654321",
            funding="-0.0000125",
            dayNtlVlm="25303124.0211699829",
        ),
    )
    assert next_context.values == {
        "oracle": "99.987654321",
        "funding": "-0.0000125",
        "day_notional_volume": "25303124.0211699829",
    }
    assert "index" not in context.values
    assert "index" not in next_context.values


def test_hyperliquid_notional_only_context_has_no_fallback_or_timestamp():
    protocol = QuoteProtocol((_instrument("hyperliquid"),))
    (first,) = _decode(protocol, _context(dayNtlVlm="1234567.890000"))
    assert first.values == {"day_notional_volume": "1234567.890000"}
    assert first.exchange_ns is None
    (missing,) = _decode(protocol, _context(openInterest="7"))
    assert missing.values == {"open_interest": "7"}
    assert missing.exchange_ns is None
    (restored,) = _decode(protocol, _context(dayNtlVlm="0"))
    assert restored.values == {"day_notional_volume": "0"}
    assert restored.exchange_ns is None


def test_hyperliquid_context_mid_is_not_touch_or_last_and_spot_is_not_perpetual():
    item = _instrument("hyperliquid", "@1")
    protocol = QuoteProtocol((item,))
    subscriptions = [
        json.loads(request.body)["subscription"] for request in protocol.requests
    ]
    assert subscriptions == [
        {"type": "bbo", "coin": "@1"},
        {"type": "activeAssetCtx", "coin": "@1"},
    ]
    message = {
        "channel": "activeSpotAssetCtx",
        "data": {"coin": "@1", "ctx": {"markPx": "100.123456", "midPx": "100.5"}},
    }
    (context,) = _decode(protocol, message)
    assert context.channel == "activeSpotAssetCtx"
    assert context.values == {"mark": "100.123456"}
    message["channel"] = "activeAssetCtx"
    with pytest.raises(ValueError):
        _decode(protocol, message)
    (touch,) = _decode(protocol, _message("hyperliquid", coin="@1"))
    assert touch.instrument_id == item.instrument_id
    assert touch.values["mid"] == "101"
    assert "last" not in touch.values


@pytest.mark.parametrize(
    "payload", ["{", "null", "[]", '{"channel":"ticker","data":NaN}', b"\xff"]
)
@pytest.mark.parametrize("venue", VENUES)
def test_malformed_payloads_are_not_silent_control_messages(
    venue: str, payload: str | bytes
):
    with pytest.raises(ValueError):
        QuoteProtocol((_instrument(venue),)).decode(payload)


@pytest.mark.parametrize("venue", ("kraken", "hyperliquid"))
def test_unsequenced_duplicates_do_not_refresh_quotes_but_reconnect_can(venue: str):
    item = _instrument(venue)
    message = _message(venue)
    protocol = QuoteProtocol((item,))
    (first,) = _decode(protocol, message)
    assert first.values["bid"] == "100"
    assert _decode(protocol, message) == ()
    if venue == "kraken":
        message["data"][0]["bid"] = "101"
    else:
        message["data"]["bbo"][0]["px"] = "101"
    (changed,) = _decode(protocol, message)
    assert changed.values["bid"] == "101"
    (fresh,) = _decode(QuoteProtocol((item,)), message)
    assert fresh.values["bid"] == "101"


@pytest.mark.parametrize("venue", ("kraken", "coinbase"))
def test_missing_wire_timestamp_is_not_replaced_with_receiver_time(venue: str):
    message = _message(venue)
    if venue == "kraken":
        del message["data"][0]["timestamp"]
    else:
        del message["timestamp"]
    (update,) = _decode(QuoteProtocol((_instrument(venue),)), message)
    assert update.values["bid"] == "100"
    assert update.exchange_ns is None


@pytest.mark.parametrize(
    ("venue", "control"),
    [
        (
            "kraken",
            {
                "method": "subscribe",
                "success": True,
                "result": {"channel": "book", "symbol": "BTC/USD"},
            },
        ),
        (
            "coinbase",
            {
                "channel": "subscriptions",
                "sequence_num": 0,
                "events": [{"subscriptions": {"ticker": ["BTC-USDC"]}}],
            },
        ),
        ("binance-us", {"result": None, "id": 2}),
        (
            "hyperliquid",
            {
                "channel": "subscriptionResponse",
                "data": {
                    "method": "subscribe",
                    "subscription": {"type": "bbo", "coin": "BTC", "nSigFigs": 3},
                },
            },
        ),
    ],
)
def test_wrong_scope_or_aggregation_acknowledgements_are_refused(
    venue: str, control: dict[str, Any]
):
    with pytest.raises(ValueError):
        _decode(QuoteProtocol((_instrument(venue),)), control)


def test_binance_invalid_quote_does_not_consume_its_update_id():
    protocol = QuoteProtocol((_instrument("binance-us"),))
    (first,) = _decode(protocol, _message("binance-us"))
    assert first.values["bid"] == "100"
    with pytest.raises(ValueError):
        _decode(protocol, _message("binance-us", u=8, b="103"))
    (corrected,) = _decode(protocol, _message("binance-us", u=8, b="101"))
    assert corrected.values["bid"] == "101"


@pytest.mark.parametrize(
    "field", ["markPx", "oraclePx", "funding", "openInterest", "dayNtlVlm"]
)
def test_hyperliquid_present_null_context_is_not_missing_or_zero(field: str):
    protocol = QuoteProtocol((_instrument("hyperliquid"),))
    with pytest.raises(ValueError):
        _decode(protocol, _context(**{field: None}))


@pytest.mark.parametrize(
    "amount",
    ["-0.00001", "NaN", "Infinity", True, [], {}],
)
def test_hyperliquid_invalid_explicit_notional_does_not_refresh_context(amount):
    protocol = QuoteProtocol((_instrument("hyperliquid"),))
    original = _context(markPx="100", dayNtlVlm="0")
    (first,) = _decode(protocol, original)
    assert first.values == {"mark": "100", "day_notional_volume": "0"}
    with pytest.raises(ValueError):
        _decode(protocol, _context(markPx="101", dayNtlVlm=amount))
    assert _decode(protocol, original) == ()
    (changed,) = _decode(protocol, _context(markPx="101"))
    assert changed.values == {"mark": "101"}
    assert changed.exchange_ns is None


def test_hyperliquid_spot_rejects_perpetual_context_fields():
    protocol = QuoteProtocol((_instrument("hyperliquid", "@1"),))
    message = {
        "channel": "activeSpotAssetCtx",
        "data": {"coin": "@1", "ctx": {"markPx": "100", "funding": "0"}},
    }
    with pytest.raises(ValueError):
        _decode(protocol, message)


@pytest.mark.parametrize("venue", ("coinbase", "binance-us"))
@pytest.mark.parametrize("sequence", [None, True, -1, "1"])
def test_sequences_must_be_native_nonnegative_integers(venue: str, sequence: Any):
    message = _message(venue)
    if venue == "coinbase":
        message["sequence_num"] = sequence
    else:
        message["data"]["u"] = sequence
    with pytest.raises(ValueError):
        _decode(QuoteProtocol((_instrument(venue),)), message)
