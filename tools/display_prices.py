"""Pure synthetic price paths shared by native wire and independent venue bars.

These are authored quote-unit prices, not observations, forecasts or listing claims.
No randomness, provider data, storage or process-local hash affects the path.
"""

from math import ceil, sin, tau

from src.workstation.instruments import Instrument


_PRICES = {
    "BTC": 95_000,
    "ETH": 3_300,
    "SOL": 145,
    "BCH": 450,
    "LTC": 95,
    "BNB": 650,
    "AAVE": 220,
    "XMR": 180,
    "ZEC": 65,
    "QNT": 110,
    "COMP": 58,
    "DASH": 45,
}
AUTHORED_BASES = tuple(_PRICES)
_NATIVE_PRICES = {
    "hyperliquid:info:perpetual:HYPE": 28,
    "hyperliquid:info:spot:@107": 29,
}
_VENUE_OFFSET = {"kraken": 0, "coinbase": 2, "binance-us": -3, "hyperliquid": 4}
_QUOTE_OFFSET = {"USD": 0, "USDT": -2, "USDC": 3}


def base_price(instrument: Instrument, second: int) -> int:
    """Central price in whole quote units at a Unix second; never a trade or BBO.

    Asset-scale waves have independent phases and both rising and falling stretches.
    Venue and quote offsets distinguish exact products without asserting FX parity.
    Integer rounding keeps every authored spot tick and the native HL price exception.
    """
    symbol = instrument.base.ticker
    anchor = _NATIVE_PRICES.get(str(instrument.instrument_id))
    if anchor is None:
        anchor = _PRICES[symbol]
    phase = sum((index + 1) * ord(char) for index, char in enumerate(symbol))
    slow = sin(tau * ((second + phase * 17) % 10_813) / 10_813)
    medium = sin(tau * ((second + phase * 3) % 727) / 727)
    quick = sin(tau * ((second + phase) % 113) / 113)
    offset = _VENUE_OFFSET[instrument.venue] + _QUOTE_OFFSET[instrument.quote.ticker]
    price = round(
        anchor * (1 + offset / 10_000 + 0.008 * slow + 0.0025 * medium)
        + max(1.15, anchor * 0.00012) * quick
    )
    if instrument.api_family == "advanced-cde":
        # Optional test fixtures include BIP's five-dollar price grid. This
        # authored path changes no product population or provider observation.
        step = price_step(instrument)
        return price // step * step
    return price


def price_step(instrument: Instrument) -> int:
    """Whole-unit ladder spacing, divisible by every authored native price tick."""
    if instrument.api_family == "advanced-cde":
        assert instrument.tick_size is not None
        return max(1, ceil(instrument.tick_size))
    return 2 if instrument.base.ticker == "BTC" else 1
