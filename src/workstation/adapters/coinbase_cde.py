"""Narrow, quote-only admission for the four reviewed US CDE contracts.

Advanced public WebSocket futures quantities have no confirmed contract/coin unit
binding. An admitted descriptor is not authority to subscribe to analytical feeds.
"""

import re
from decimal import Decimal

from ..instruments import (
    AssetIdentity,
    Instrument,
    InstrumentId,
    asset_identity_metadata_version,
    canonical_asset_id,
)
from ..precision import decimal
from .base import parse_rfc3339_ns


_SPEC_SOURCE = (
    "https://help.coinbase.com/en/derivatives/perpetual-style-futures/"
    "contract-specifications"
)
_METADATA_SOURCE = "https://api.coinbase.com/api/v3/brokerage/market/products"
# Sizes and ticks are the economic contract specifications, NOT WS quantity units.
_SPECS = {
    "BIP": ("BTC", Decimal("0.01"), Decimal("5")),
    "ETP": ("ETH", Decimal("0.10"), Decimal("0.50")),
    "SLP": ("SOL", Decimal("5"), Decimal("0.01")),
    "XPP": ("XRP", Decimal("500"), Decimal("0.0001")),
}
_ID = re.compile(r"(BIP|ETP|SLP|XPP)-[A-Z0-9]+(?:-[A-Z0-9]+)*-CDE\Z", re.ASCII)


def _asset(ticker: str) -> AssetIdentity:
    return AssetIdentity(
        canonical_asset_id("coinbase", ticker), ticker, native_token_id=ticker
    )


def _identity(symbol: object) -> tuple[str, str, Decimal, Decimal] | None:
    if not isinstance(symbol, str):
        return None
    match = _ID.fullmatch(symbol)
    if match is None:
        return None
    root = match.group(1)
    underlying, size, tick = _SPECS[root]
    return root, underlying, size, tick


def _status(row: dict) -> str | None:
    flags = ("is_disabled", "trading_disabled", "cancel_only", "view_only")
    if any(flag in row and type(row[flag]) is not bool for flag in flags):
        return None
    alias = row.get("alias")
    if alias is not None and not isinstance(alias, str):
        return None
    status = row.get("status")
    if status is not None and not isinstance(status, str):
        return None
    if alias and alias != row["product_id"]:
        return "unavailable"
    if status == "delisted":
        return "delisted"
    if any(row.get(flag) for flag in flags) or status == "offline":
        return "suspended"
    return "active" if status == "online" else "unknown"


def cde_quote_instrument(
    row: dict, digest: str, now: int, source: str
) -> Instrument | None:
    """Admit only positively corroborated native FCM futures metadata.

    A date in the unchanged native ID or contract_expiry is never an economic
    maturity for these four roots (CDE notices 26-28 and 26-34). A conflicting
    explicit EXPIRING classification, however, requires reconciliation.
    """
    symbol = row.get("product_id")
    if not isinstance(symbol, str) or source != _METADATA_SOURCE:
        return None
    identity = _identity(symbol)
    if (
        identity is None
        or row.get("product_type") != "FUTURE"
        or row.get("product_venue") != "FCM"
    ):
        return None
    root, underlying, size, tick = identity
    details = row.get("future_product_details")
    status = _status(row)
    if not isinstance(details, dict) or status is None:
        return None
    if (
        row.get("base_currency_id") != underlying
        or row.get("quote_currency_id") != "USD"
        or details.get("contract_code") != root
        or details.get("contract_root_unit") != underlying
        or details.get("venue") not in (None, "", "CDE")
    ):
        return None
    if any(
        value not in (None, "PERPETUAL")
        for value in (
            details.get("contract_expiry_type"),
            row.get("contract_expiry_type"),
        )
    ):
        return None
    for metadata in (row, details):
        if "deribit_product_details" in metadata:
            return None
        non_crypto = metadata.get("non_crypto")
        if non_crypto is not None and non_crypto is not False:
            return None
        if metadata.get("futures_asset_type") not in (
            None,
            "FUTURES_ASSET_TYPE_CRYPTO",
        ):
            return None
        asset_types = metadata.get("futures_asset_types")
        if asset_types is not None and (
            not isinstance(asset_types, list)
            or any(value != "FUTURES_ASSET_TYPE_CRYPTO" for value in asset_types)
        ):
            return None
    if any(
        value not in (None, "USD")
        for value in (
            row.get("settlement_currency"),
            details.get("settlement_currency"),
        )
    ):
        return None
    if (
        decimal(details["contract_size"], positive=True) != size
        or decimal(row["price_increment"], positive=True) != tick
        or decimal(row["base_increment"], positive=True) != 1
    ):
        return None
    # Reference dates remain raw provider metadata; neither a 2030 symbol suffix
    # nor the 2089 operational placeholder is converted into expiry_wall_ns.
    if details.get("contract_expiry") not in (None, ""):
        if parse_rfc3339_ns(details["contract_expiry"]) is None:
            return None
    base, usd = _asset(underlying), _asset("USD")
    return Instrument(
        InstrumentId(f"coinbase:advanced-cde:perpetual:{symbol}"),
        asset_identity_metadata_version(f"{digest}:{now}", base, usd),
        "coinbase",
        "advanced-cde",
        symbol,
        base,
        usd,
        tick,
        Decimal("1"),
        native_asset_id=symbol,
        settlement=usd,
        market_type="perpetual",
        contract_multiplier=size,
        quantity_unit="contracts",
        contract_value_currency=base.asset_id,
        settlement_conversion="none",
        contract_specification_source=_SPEC_SOURCE,
        status=status,
        data_access="unsupported" if status == "unavailable" else "unknown",
        execution_access="unsupported",
        metadata_asof_wall_ns=now,
        metadata_source=source,
    )


def is_cde_quote(instrument: Instrument) -> bool:
    """Inspect immutable verified metadata; never infer admission from a suffix alone."""
    if not isinstance(instrument, Instrument):
        return False
    identity = _identity(instrument.native_symbol)
    if identity is None:
        return False
    _, underlying, size, tick = identity
    usd = _asset("USD")
    return (
        instrument.instrument_id
        == f"coinbase:advanced-cde:perpetual:{instrument.native_symbol}"
        and instrument.native_asset_id == instrument.native_symbol
        and instrument.venue == "coinbase"
        and instrument.api_family == "advanced-cde"
        and instrument.market_type == "perpetual"
        and instrument.metadata_status == "verified"
        and instrument.status == "active"
        and not instrument.inverse
        and instrument.reference_multiplier is None
        and instrument.constraints.price_rule == "fixed_tick"
        and instrument.constraints.size_rule == "fixed_lot"
        and instrument.data_access not in ("blocked", "unsupported")
        and instrument.execution_access == "unsupported"
        and instrument.base == _asset(underlying)
        and instrument.quote == usd
        and instrument.settlement == usd
        and instrument.tick_size == tick
        and instrument.lot_size == 1
        and instrument.contract_multiplier == size
        and instrument.quantity_unit == "contracts"
        and instrument.contract_value_currency == instrument.base.asset_id
        and instrument.settlement_conversion == "none"
        and instrument.expiry_wall_ns is None
        and instrument.contract_specification_source == _SPEC_SOURCE
        and instrument.metadata_source == _METADATA_SOURCE
    )
