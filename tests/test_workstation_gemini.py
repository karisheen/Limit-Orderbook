"""Authored Gemini public spot messages; no live requests or private observations."""

from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
import json

import pytest

from src.workstation.adapters.base import wrap_decoded
from src.workstation.adapters import gemini
from src.workstation.events import (
    BookUpdate,
    SegmentId,
    SubscriptionKey,
    synthetic_frame,
)
from src.workstation.quality import ClockReading, evaluate


DETAILS = {
    "symbol": "BTCUSD",
    "base_currency": "BTC",
    "quote_currency": "USD",
    "tick_size": "0.00000001",
    "quote_increment": "0.0100",
    "min_order_size": "0.00001",
    "status": "open",
    "wrap_enabled": False,
    "product_type": "spot",
    "contract_type": "vanilla",
    "contract_price_currency": "USD",
}


def _raw(value):
    return json.dumps(value, separators=(",", ":")).encode()


def _setup(channel="book", depth=None):
    adapter = gemini.GeminiAdapter()
    instrument = adapter._instrument("BTCUSD", _raw(DETAILS), 123)
    key = SubscriptionKey.for_instrument(instrument, channel=channel, depth=depth)
    return adapter, instrument, key


def _frame(adapter, value, ordinal=1, mono_ns=1):
    return synthetic_frame(
        _raw(value),
        ordinal=ordinal,
        mono_ns=mono_ns,
        transport="ws",
        endpoint_id=adapter.websocket_url,
    )


def _book(bid="100.00", ask="101.00", update_id=1):
    return {
        "lastUpdateId": update_id,
        "bids": [[bid, "1.23000000"]],
        "asks": [[ask, "2.00000000"]],
    }


def test_metadata_preserves_native_quantity_and_quote_price_precision():
    adapter, instrument, key = _setup()
    raw = _raw(DETAILS)
    assert instrument.instrument_id == "gemini:ws-v1:spot:BTCUSD"
    assert instrument.native_symbol == instrument.native_asset_id == "BTCUSD"
    assert instrument.tick_size.as_tuple() == Decimal("0.0100").as_tuple()
    assert instrument.lot_size.as_tuple() == Decimal("0.00000001").as_tuple()
    assert instrument.constraints.min_base == Decimal("0.00001")
    assert instrument.metadata_version.startswith(
        sha256(raw).hexdigest() + ":123:gemini-v1"
    )
    assert instrument.metadata_asof_wall_ns == 123
    assert instrument.metadata_source == adapter.details_url + "BTCUSD"
    assert instrument.base.native_token_id == "BTC"
    assert instrument.quote.native_token_id == "USD"
    assert adapter.ws_endpoint(instrument, key) == "wss://ws.gemini.com"
    assert (
        adapter.subscription_requests(instrument, key)[0].body
        == b'{"id":"1","method":"SUBSCRIBE","params":["btcusd@depth20"]}'
    )
    assert adapter.snapshot_request(instrument, key) is None
    assert adapter.capabilities(instrument, key).exact_event_flow is False
    assert not adapter.capabilities(instrument, key).deltas
    assert adapter.new_reducer(instrument, key).effective_depth == 20
    trade_key = SubscriptionKey.for_instrument(instrument, channel="trades")
    assert (
        adapter.subscription_requests(instrument, trade_key)[0].body
        == b'{"id":"1","method":"SUBSCRIBE","params":["btcusd@trade"]}'
    )
    assert adapter.snapshot_request(instrument, trade_key) is None
    assert adapter.capabilities(instrument, trade_key).trades
    with pytest.raises(ValueError):
        adapter.capabilities(
            instrument, SubscriptionKey.for_instrument(instrument, depth=10)
        )


def test_mismatched_native_identity_never_subscribes():
    adapter, instrument, key = _setup()
    for malformed in (
        replace(instrument, native_asset_id="ETHUSD"),
        replace(instrument, native_symbol="ETHUSD"),
        replace(instrument, data_access="blocked"),
        replace(
            instrument,
            metadata_status="streaming_only",
            tick_size=None,
            lot_size=None,
            constraints=replace(
                instrument.constraints,
                price_rule="unconstrained",
                size_rule="unconstrained",
            ),
        ),
    ):
        with pytest.raises(ValueError):
            adapter.subscription_requests(malformed, key)


@pytest.mark.asyncio
async def test_listing_only_verifies_present_starters_and_exact_requested_candidate(
    monkeypatch,
):
    adapter = gemini.GeminiAdapter(primary_symbol="LINKUSD")
    requests = []

    def details(symbol):
        base = symbol.removesuffix("USD")
        return _raw({**DETAILS, "symbol": symbol, "base_currency": base})

    async def fetch(request, **kwargs):
        requests.append((request.endpoint_id, kwargs))
        if request.endpoint_id == adapter.symbols_url:
            return b'["btcusd","linkusd","ethusd","linkgusdperp"]'
        return details(request.endpoint_id.removeprefix(adapter.details_url))

    monkeypatch.setattr(gemini, "fetch_public", fetch)
    snapshot = await adapter.discover()
    assert adapter.symbols == ("BTCUSD", "LINKUSD", "ETHUSD", "LINKGUSDPERP")
    assert [item.native_symbol for item in snapshot.instruments] == [
        "BTCUSD",
        "ETHUSD",
        "LINKUSD",
    ]
    assert (
        snapshot.payload_hash
        == sha256(b'["btcusd","linkusd","ethusd","linkgusdperp"]').hexdigest()
    )
    assert [endpoint for endpoint, _ in requests] == [
        adapter.symbols_url,
        adapter.details_url + "BTCUSD",
        adapter.details_url + "ETHUSD",
        adapter.details_url + "LINKUSD",
    ]
    assert all(kwargs == {"attempts": 1} for _, kwargs in requests[1:])
    before = len(requests)
    for bad in ("LINKGUSDPerp", "../BTCUSD", "SOLUSD", "linkusd"):
        with pytest.raises(ValueError):
            await adapter.discover_symbol(bad)
    assert len(requests) == before
    symbol_snapshot = await adapter.discover_symbol("LINKUSD")
    assert tuple(item.native_symbol for item in symbol_snapshot.instruments) == (
        "LINKUSD",
    )
    assert requests[-1] == (adapter.details_url + "LINKUSD", {"attempts": 1})


@pytest.mark.asyncio
async def test_explicit_listed_swap_rejected_without_catalog_entry(monkeypatch):
    adapter = gemini.GeminiAdapter()
    requests = []

    async def fetch(request, **kwargs):
        requests.append(request.endpoint_id)
        if request.endpoint_id == adapter.symbols_url:
            return b'["btcusd","btcgusdperp"]'
        if request.endpoint_id.endswith("BTCUSD"):
            return _raw(DETAILS)
        return _raw(
            {
                **DETAILS,
                "symbol": "BTCGUSDPERP",
                "base_currency": "BTC",
                "quote_currency": "GUSD",
                "product_type": "swap",
                "contract_type": "linear",
                "contract_price_currency": "GUSD",
            }
        )

    monkeypatch.setattr(gemini, "fetch_public", fetch)
    snapshot = await adapter.discover()
    assert [item.native_symbol for item in snapshot.instruments] == ["BTCUSD"]
    with pytest.raises(ValueError, match="unsupported Gemini product"):
        await adapter.discover_symbol("BTCGUSDPERP")
    assert requests == [
        adapter.symbols_url,
        adapter.details_url + "BTCUSD",
        adapter.details_url + "BTCGUSDPERP",
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"product_type": "swap"},
        {"contract_type": "linear"},
        {"symbol": "ETHUSD"},
        {"symbol": "BTC/USD"},
        {"base_currency": "XBT"},
        {"contract_price_currency": "USDT"},
        {"quote_increment": "0"},
        {"tick_size": "1e-99"},
        {"quote_increment": "NaN"},
        {"status": "unknown"},
        {"status": None},
        {"status": []},
        {"alias": "XBTUSD"},
        {"result": "error"},
    ],
)
def test_metadata_rejects_unsupported_identity_precision_and_access(change):
    adapter = gemini.GeminiAdapter()
    with pytest.raises(ValueError):
        adapter._instrument("BTCUSD", _raw({**DETAILS, **change}), 123)


@pytest.mark.parametrize(
    "listing",
    [
        b'["btcusd","btcusd"]',
        b'["BTCUSD"]',
        b'["btc/usd"]',
        b'["btcusd", "BTCUSD"]',
        b'["btcusd","\\u017folusd"]',
        b'["btcusd","\\u0131usd"]',
        b'{"result":"error"}',
    ],
)
def test_listing_rejects_duplicates_and_unsafe_symbols(listing):
    with pytest.raises(ValueError):
        gemini.GeminiAdapter._listing(listing)


def test_documented_swap_candidates_do_not_poison_spot_listing():
    assert gemini.GeminiAdapter._listing(
        b'["btcusd","btcgusdperp","ethusd","ksl2gusdperp"]'
    ) == ("BTCUSD", "BTCGUSDPERP", "ETHUSD", "KSL2GUSDPERP")


@pytest.mark.asyncio
async def test_unlisted_primary_never_fans_out_or_substitutes_it(monkeypatch):
    adapter = gemini.GeminiAdapter(primary_symbol="SOLUSD")
    requests = []

    async def fetch(request, **kwargs):
        requests.append(request.endpoint_id)
        return (
            b'["btcusd"]'
            if request.endpoint_id == adapter.symbols_url
            else _raw(DETAILS)
        )

    monkeypatch.setattr(gemini, "fetch_public", fetch)
    snapshot = await adapter.discover()
    assert requests == [adapter.symbols_url, adapter.details_url + "BTCUSD"]
    assert adapter.symbols == ("BTCUSD",)
    assert tuple(item.native_symbol for item in snapshot.instruments) == ("BTCUSD",)
    with pytest.raises(ValueError, match="not previously listed"):
        await adapter.discover_symbol("SOLUSD")


def test_duplicate_native_json_fields_cannot_replace_authoritative_symbol():
    adapter, instrument, key = _setup()
    frame = synthetic_frame(
        b'{"lastUpdateId":1,"bids":[["100.00","1"]],"asks":[["101.00","1"]],"bids":[]}',
        transport="ws",
        endpoint_id=adapter.websocket_url,
    )
    assert adapter.decode(frame, instrument, key).error is not None


def test_periodic_replacement_restores_stale_book_without_claiming_sequence_or_time():
    adapter, instrument, key = _setup()
    reducer = adapter.new_reducer(instrument, key)
    first = _frame(adapter, _book(), mono_ns=1_000_000_000)
    decoded = adapter.decode(first, instrument, key)
    assert decoded.error is None
    assert isinstance(decoded.events[0].payload, BookUpdate)
    assert decoded.events[0].payload.kind == "snapshot"
    assert decoded.events[0].sequence is None
    assert decoded.events[0].exchange_event_wall_ns is None
    result = reducer.apply(
        wrap_decoded(
            first, instrument, key, decoded, SegmentId("initial"), "ws_snapshot"
        )
    )
    assert result.recovery is None and result.book is not None
    assert result.book.bids[0].quantity.as_tuple() == Decimal("1.23000000").as_tuple()
    assert result.book.quality.coverage.subscribed_depth == 20
    assert not result.book.quality.coverage.full_depth
    assert evaluate(
        result.book,
        instrument,
        "display",
        ClockReading("synthetic-clock", 6_000_000_001),
    ).reasons == ("stale",)
    second = _frame(
        adapter,
        _book("99.00", "102.00", update_id=900),
        ordinal=2,
        mono_ns=7_000_000_000,
    )
    latest = adapter.decode(second, instrument, key)
    refreshed = reducer.apply(
        wrap_decoded(
            second, instrument, key, latest, SegmentId("initial"), "ws_snapshot"
        )
    )
    assert refreshed.recovery is None
    assert [level.price for level in refreshed.book.bids] == [Decimal("99.00")]
    assert [level.price for level in refreshed.book.asks] == [Decimal("102.00")]
    assert refreshed.book.quality.last_healthy_observation_mono_ns == 7_000_000_000
    assert evaluate(
        refreshed.book,
        instrument,
        "display",
        ClockReading("synthetic-clock", 7_000_000_000),
    ).eligible
    assert reducer.sequence is None


@pytest.mark.parametrize(
    "bad",
    [
        {
            "lastUpdateId": 1,
            "bids": [["100.00", "1.0"], ["100.00", "2.0"]],
            "asks": [["101.00", "1.0"]],
        },
        _book("101.00", "101.00"),
        _book("100.001", "101.00"),
        _book("101.00", "100.00"),
        {
            "lastUpdateId": True,
            "bids": [["100.00", "1.0"]],
            "asks": [["101.00", "1.0"]],
        },
        {"lastUpdateId": 1, "bids": [], "asks": [["101.00", "1.0"]]},
        {
            "lastUpdateId": 1,
            "bids": [["100.00", "1.0"]],
            "asks": [["101.00", "1.0"]],
            "s": "ethusd",
        },
        {
            "lastUpdateId": 1,
            "bids": [["100.00", "0.000000001"]],
            "asks": [["101.00", "1.0"]],
        },
        {
            "lastUpdateId": 1,
            "bids": [["100.00", "1.0"]] * 21,
            "asks": [["101.00", "1.0"]],
        },
        {"s": "btcusd", "t": 1, "p": "100.00", "q": "1.0", "m": False, "E": 10},
    ],
)
def test_depth_rejects_duplicates_cross_offtick_wrong_channel_and_invalid_rows(bad):
    adapter, instrument, key = _setup()
    assert adapter.decode(_frame(adapter, bad), instrument, key).error is not None


def test_replacement_after_failed_reducer_candidate_discards_old_levels():
    adapter, instrument, key = _setup()
    reducer = adapter.new_reducer(instrument, key)
    first = _frame(adapter, _book(), mono_ns=1_000_000_000)
    original = reducer.apply(
        wrap_decoded(
            first,
            instrument,
            key,
            adapter.decode(first, instrument, key),
            SegmentId("initial"),
            "ws_snapshot",
        )
    )
    assert original.book is not None
    # Even if a caller supplies a malformed authored BookUpdate without passing
    # through decode, the shared reducer invalidates rather than publishing it.
    invalid = _frame(
        adapter, _book("101.00", "100.00", 2), ordinal=2, mono_ns=2_000_000_000
    )
    from src.workstation.adapters.base import DecodedEvent, DecodeResult
    from src.workstation.events import LevelChange

    malformed = DecodeResult(
        events=(
            DecodedEvent(
                BookUpdate(
                    "snapshot",
                    (
                        LevelChange("bid", Decimal("101.00"), Decimal("1")),
                        LevelChange("ask", Decimal("100.00"), Decimal("1")),
                    ),
                    subscribed_depth=20,
                )
            ),
        )
    )
    failed = reducer.apply(
        wrap_decoded(
            invalid,
            instrument,
            key,
            malformed,
            SegmentId("initial"),
            "ws_snapshot",
        )
    )
    assert failed.recovery.reason == "crossed_or_locked"
    assert not reducer.synchronized
    fresh = _frame(
        adapter, _book("98.00", "103.00", 999), ordinal=3, mono_ns=3_000_000_000
    )
    restored = reducer.apply(
        wrap_decoded(
            fresh,
            instrument,
            key,
            adapter.decode(fresh, instrument, key),
            SegmentId("initial"),
            "ws_snapshot",
        )
    )
    assert restored.recovery is None and restored.book is not None
    assert restored.book.quality.integrity == "valid"
    assert restored.book.bids[0].price == Decimal("98.00")
    assert restored.book.asks[0].price == Decimal("103.00")


def test_trade_identity_native_units_and_buyer_maker_inversion():
    adapter, instrument, key = _setup("trades")
    payload = {
        "s": "btcusd",
        "t": 2840140956529623,
        "p": "120649.97000",
        "q": "0.0046190900",
        "m": True,
        "E": 1759873803503023900,
    }
    decoded = adapter.decode(_frame(adapter, payload), instrument, key)
    assert decoded.error is None
    item = decoded.events[0]
    assert (
        item.exchange_event_wall_ns == payload["E"]
        and item.exchange_time_kind == "trade"
    )
    assert item.sequence is None
    trade = item.payload
    assert trade.trade_id == str(payload["t"])
    assert trade.dedup_key == f"{instrument.instrument_id}:trade:{payload['t']}"
    assert trade.price.as_tuple() == Decimal(payload["p"]).as_tuple()
    assert trade.quantity.as_tuple() == Decimal(payload["q"]).as_tuple()
    assert trade.quantity_unit == "base"
    assert (
        trade.taker_side == "sell"
        and trade.side_provenance == "gemini_buyer_maker_inverted"
    )
    payload["m"] = False
    assert (
        adapter.decode(_frame(adapter, payload), instrument, key)
        .events[0]
        .payload.taker_side
        == "buy"
    )
    for key_name, value in (
        ("s", "ethusd"),
        ("m", "false"),
        ("p", "120649.975"),
        ("q", "0.00461909001"),
        ("E", -1),
        ("t", True),
    ):
        invalid = {**payload, key_name: value}
        assert (
            adapter.decode(_frame(adapter, invalid), instrument, key).error is not None
        )


def test_ack_rejection_and_transport_ownership():
    adapter, instrument, book = _setup()
    trade = SubscriptionKey.for_instrument(instrument, channel="trades")
    for key in (book, trade):
        assert (
            adapter.decode(_frame(adapter, {"id": "1", "status": 200}), instrument, key)
            .controls[0]
            .kind
            == "ack"
        )
        denied = adapter.decode(
            _frame(adapter, {"id": "1", "status": 403, "error": "Forbidden"}),
            instrument,
            key,
        )
        assert denied.controls[0].kind == "rejection"
        for value in (
            {"id": "2", "status": 200},
            {"id": "1", "status": True},
            {"id": "1", "status": 200, "data": _book()},
        ):
            assert (
                adapter.decode(_frame(adapter, value), instrument, key).error
                is not None
            )
    assert adapter.decode(_frame(adapter, _book()), instrument, trade).error is not None
    assert (
        adapter.decode(
            synthetic_frame(
                _raw(_book()),
                transport="rest",
                endpoint_id=adapter.details_url + "BTCUSD",
            ),
            instrument,
            book,
        ).error
        is not None
    )
