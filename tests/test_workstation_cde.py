"""Authored metadata only: no catalog, exchange, account or market requests."""

import asyncio
from dataclasses import replace
from decimal import Decimal
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from src.workstation.adapters import coinbase
from src.workstation.adapters.coinbase_cde import is_cde_quote
from src.workstation.events import SubscriptionKey
from src.workstation.transport import PublicTransportError


SPECS = (
    ("BIP", "BTC", "0.01", "5"),
    ("ETP", "ETH", "0.10", "0.50"),
    ("SLP", "SOL", "5", "0.01"),
    ("XPP", "XRP", "500", "0.0001"),
)


def cde(root="BIP", underlying="BTC", size="0.01", tick="5"):
    return {
        # Official Prime example of the BIP ID format; authored test metadata,
        # not a claim this product appears in today's Advanced public catalog.
        "product_id": f"{root}-20DEC30-CDE",
        "product_type": "FUTURE",
        "product_venue": "FCM",
        "status": "online",
        "base_currency_id": underlying,
        "quote_currency_id": "USD",
        "price_increment": tick,
        "base_increment": "1",
        "future_product_details": {
            "contract_code": root,
            "contract_root_unit": underlying,
            "contract_size": size,
            "contract_expiry_type": "PERPETUAL",
            "contract_expiry": "2089-12-30T16:00:00Z",
        },
    }


def spot():
    return {
        "product_id": "BTC-USD",
        "product_type": "SPOT",
        "status": "online",
        "base_currency_id": "BTC",
        "quote_currency_id": "USD",
        "price_increment": "0.01",
        "base_increment": "0.00001",
        "base_min_size": "0.00001",
        "base_max_size": "100",
        "quote_min_size": "1",
        "quote_max_size": "100000",
    }


def snapshot(*rows):
    return coinbase.CoinbaseAdapter(include_us_perps=True)._metadata_snapshot(
        "ab" * 32, list(rows), 1_800_000_000_000_000_000, True
    )


@pytest.mark.parametrize("root,underlying,size,tick", SPECS)
def test_verified_native_cde_metadata_quote_only(root, underlying, size, tick):
    (item,) = snapshot(cde(root, underlying, size, tick)).instruments
    assert item.instrument_id == f"coinbase:advanced-cde:perpetual:{root}-20DEC30-CDE"
    assert item.native_asset_id == item.native_symbol == f"{root}-20DEC30-CDE"
    assert item.market_type == "perpetual" and item.expiry_wall_ns is None
    assert item.quote.ticker == item.settlement.ticker == "USD"
    assert item.base.ticker == underlying
    assert item.contract_multiplier == Decimal(size)
    assert item.contract_value_currency == item.base.asset_id
    assert item.contract_value_currency != item.settlement.asset_id
    assert item.execution_access == "unsupported"
    assert item.tick_size == Decimal(tick) and item.lot_size == 1
    assert item.quantity_unit == "contracts"
    assert item.metadata_source == coinbase.CoinbaseAdapter.metadata_url
    assert item.contract_specification_source
    assert is_cde_quote(item)
    adapter = coinbase.CoinbaseAdapter(include_us_perps=True)
    for channel in ("book", "trades"):
        key = SubscriptionKey.for_instrument(item, channel=channel)
        with pytest.raises(ValueError, match="unsupported Coinbase instrument"):
            adapter.subscription_requests(item, key)
        with pytest.raises(ValueError, match="unsupported Coinbase instrument"):
            adapter.snapshot_request(item, key)


def test_reference_expiry_and_unchanged_native_date_are_not_maturity_guesses():
    row = cde()
    row["future_product_details"]["contract_expiry"] = "2030-12-20T16:00:00Z"
    (older_reference,) = snapshot(row).instruments
    assert is_cde_quote(older_reference) and older_reference.expiry_wall_ns is None
    row["future_product_details"]["contract_expiry"] = "2089-12-30T16:00:00Z"
    (placeholder,) = snapshot(row).instruments
    assert placeholder.native_symbol == older_reference.native_symbol
    assert placeholder.expiry_wall_ns is None and is_cde_quote(placeholder)
    row["future_product_details"]["contract_expiry_type"] = "EXPIRING"
    assert snapshot(row).instruments == ()


@pytest.mark.parametrize(
    "change",
    [
        {"product_type": "FUTURE_GROUP"},
        {"product_venue": "INTX"},
        {"product_venue": "CDE"},
        {"product_venue": "CBE"},
        {"product_id": "BIT-28JUL23-CDE"},
        {"product_id": "BIPZ30"},
        {"product_id": "BIP-20DEC30-CDE-INTX"},
        {"product_id": "BIP-20DEC30-cde"},
        {"base_currency_id": "BIP"},
        {"quote_currency_id": "USDC"},
        {"settlement_currency": "USDC"},
        {"non_crypto": True},
        {"futures_asset_type": "FUTURES_ASSET_TYPE_INDICES"},
        {"deribit_product_details": {}},
        {"view_only": "true"},
        {"alias": False},
        {"product_id": 123},
        {"price_increment": "0.01"},
        {"base_increment": "0.01"},
    ],
)
def test_unreviewed_or_conflicting_product_not_admitted(change):
    assert snapshot({**cde(), **change}).instruments == ()


@pytest.mark.parametrize(
    "change",
    [
        {"contract_code": "BIT"},
        {"contract_root_unit": "BIP"},
        {"contract_size": "1"},
        {"venue": "INTX"},
        {"contract_expiry_type": "EXPIRING"},
        {"contract_expiry": "not-a-date"},
        {"non_crypto": True},
        {"non_crypto": 0},
        {"futures_asset_type": "FUTURES_ASSET_TYPE_INDICES"},
        {
            "futures_asset_types": [
                "FUTURES_ASSET_TYPE_CRYPTO",
                "FUTURES_ASSET_TYPE_METALS",
            ]
        },
        {"deribit_product_details": {}},
    ],
)
def test_conflicting_economic_details_not_admitted(change):
    row = cde()
    row["future_product_details"].update(change)
    assert snapshot(row).instruments == ()


@pytest.mark.parametrize(
    "change,status",
    [
        ({"status": "offline"}, "suspended"),
        ({"status": "delisted"}, "delisted"),
        ({"view_only": True}, "suspended"),
        ({"trading_disabled": True}, "suspended"),
        ({"alias": "BTC-USD"}, "unavailable"),
        ({"status": None}, "unknown"),
    ],
)
def test_verified_unavailable_cde_metadata_retains_tombstone_without_access(
    change, status
):
    (item,) = snapshot({**cde(), **change}).instruments
    assert item.status == status
    assert item.instrument_id == "coinbase:advanced-cde:perpetual:BIP-20DEC30-CDE"
    assert item.metadata_status == "verified"
    assert item.execution_access == "unsupported"
    assert not is_cde_quote(item)
    adapter = coinbase.CoinbaseAdapter(include_us_perps=True)
    for channel in ("book", "trades"):
        key = SubscriptionKey.for_instrument(item, channel=channel)
        with pytest.raises(ValueError, match="unsupported Coinbase instrument"):
            adapter.subscription_requests(item, key)


def test_nested_crypto_corroboration_preserves_dimensional_contract():
    row = cde()
    row["future_product_details"].update(
        {
            "non_crypto": False,
            "futures_asset_type": "FUTURES_ASSET_TYPE_CRYPTO",
            "futures_asset_types": ["FUTURES_ASSET_TYPE_CRYPTO"],
        }
    )
    (item,) = snapshot(row).instruments
    assert is_cde_quote(item)
    assert item.contract_multiplier == Decimal("0.01")
    assert item.contract_value_currency == item.base.asset_id == "BTC"
    assert item.quote.asset_id == item.settlement.asset_id == "USD"


def test_predicate_rechecks_immutable_provenance_and_active_economics():
    (item,) = snapshot(cde()).instruments
    for change in (
        {"status": "suspended"},
        {"data_access": "blocked"},
        {"metadata_source": "https://api.exchange.fairx.net/rest/instruments"},
        {"contract_specification_source": "unverified"},
        {"contract_multiplier": Decimal("1")},
        {"contract_value_currency": item.quote.asset_id},
        {"execution_access": "unknown"},
        {"tick_size": Decimal("1")},
        {"native_asset_id": "BTC-USD"},
        {"api_family": "advanced-trade"},
    ):
        assert not is_cde_quote(replace(item, **change))
    assert not is_cde_quote(None)


def test_default_discovery_is_spot_only_and_opt_in_uses_same_public_host(monkeypatch):
    requests = []

    async def fetch(request):
        query = parse_qs(urlsplit(request.endpoint_id).query)
        requests.append((urlsplit(request.endpoint_id).netloc, query))
        rows = [spot()] if query["product_type"] == ["SPOT"] else [cde()]
        return json.dumps(
            {"products": rows, "pagination": {"has_next": False}}
        ).encode()

    monkeypatch.setattr(coinbase, "fetch_public", fetch)
    ordinary = asyncio.run(coinbase.CoinbaseAdapter().discover())
    assert [item.instrument_id for item in ordinary.instruments] == [
        "coinbase:advanced-trade:spot:BTC-USD"
    ]
    assert [query["product_type"] for _, query in requests] == [["SPOT"]]
    requests.clear()
    opted = asyncio.run(coinbase.CoinbaseAdapter(include_us_perps=True).discover())
    assert {item.instrument_id for item in opted.instruments} == {
        "coinbase:advanced-trade:spot:BTC-USD",
        "coinbase:advanced-cde:perpetual:BIP-20DEC30-CDE",
    }
    assert [query["product_type"] for _, query in requests] == [["SPOT"], ["FUTURE"]]
    assert {host for host, _ in requests} == {"api.coinbase.com"}
    assert all(query["limit"] == ["1000"] for _, query in requests)


def test_mixed_pages_quarantine_malformed_futures_without_erasing_spot(monkeypatch):
    requests = []

    async def fetch(request):
        query = parse_qs(urlsplit(request.endpoint_id).query)
        requests.append(query)
        if query["product_type"] == ["SPOT"]:
            rows = [spot(), {"product_type": "FUTURE"}]
        else:
            broken = cde()
            broken["future_product_details"]["contract_size"] = "nan"
            rows = [
                broken,
                {"product_type": "FUTURE"},
                cde("ETP", "ETH", "0.10", "0.50"),
            ]
        return json.dumps(
            {"products": rows, "pagination": {"has_next": False}}
        ).encode()

    monkeypatch.setattr(coinbase, "fetch_public", fetch)
    result = asyncio.run(coinbase.CoinbaseAdapter(include_us_perps=True).discover())
    assert [str(item.instrument_id) for item in result.instruments] == [
        "coinbase:advanced-trade:spot:BTC-USD",
        "coinbase:advanced-cde:perpetual:ETP-20DEC30-CDE",
    ]
    assert len(requests) == 2


def test_future_pagination_preserves_cursor(monkeypatch):
    requests = []

    async def fetch(request):
        query = parse_qs(urlsplit(request.endpoint_id).query)
        requests.append(query)
        if query["product_type"] == ["SPOT"]:
            return b'{"products":[]}'
        if "cursor" not in query:
            return json.dumps(
                {
                    "products": [cde()],
                    "pagination": {"has_next": True, "next_cursor": "future-next"},
                }
            ).encode()
        return json.dumps(
            {
                "products": [cde("ETP", "ETH", "0.10", "0.50")],
                "pagination": {"has_next": False},
            }
        ).encode()

    monkeypatch.setattr(coinbase, "fetch_public", fetch)
    result = asyncio.run(coinbase.CoinbaseAdapter(include_us_perps=True).discover())
    assert len(result.instruments) == 2
    assert requests[1]["offset"] == ["0"]
    assert requests[2]["cursor"] == ["future-next"]
    assert "offset" not in requests[2]


def test_future_page_provider_refusal_does_not_fallback_to_spot(monkeypatch):
    async def refused(request):
        if "product_type=FUTURE" in request.endpoint_id:
            return b'{"success":false,"products":[]}'
        return json.dumps({"products": [spot()]}).encode()

    monkeypatch.setattr(coinbase, "fetch_public", refused)
    token = coinbase._DISPLAY_POLICY.set(object())
    try:
        with pytest.raises(PublicTransportError, match="blocked"):
            asyncio.run(coinbase.CoinbaseAdapter(include_us_perps=True).discover())
    finally:
        coinbase._DISPLAY_POLICY.reset(token)


def test_future_transport_refusal_is_not_retried(monkeypatch):
    requests = []

    async def refused(request):
        requests.append(request.endpoint_id)
        if "product_type=FUTURE" in request.endpoint_id:
            raise PublicTransportError("blocked", status=451)
        return b'{"products":[]}'

    monkeypatch.setattr(coinbase, "fetch_public", refused)
    with pytest.raises(PublicTransportError, match="blocked"):
        asyncio.run(coinbase.CoinbaseAdapter(include_us_perps=True).discover())
    assert len(requests) == 2
