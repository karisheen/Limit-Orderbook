"""Explicitly synthetic, ephemeral four-venue display inputs; never provider data.

Metadata is parsed by the native adapters and socket bytes by the native ingest
and quote protocols. Nothing here acquires market data, records or writes files.
"""

import asyncio
from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
import json
import time
from typing import TYPE_CHECKING, cast

from websockets.asyncio.client import connect as websocket_connect
from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from src.workstation.adapter_catalog import AdapterCatalog, VenueStatus, create_adapter
from src.workstation.candles import (
    Candle,
    FIXED_SECONDS,
    MAX_LIMIT,
    SECOND,
    response,
    series_key,
    session_bucket,
    supported_intervals,
)
from src.workstation.instruments import Instrument, MetadataSnapshot
from tools.display_prices import AUTHORED_BASES, base_price, price_step


if TYPE_CHECKING:
    from src.workstation.adapters.binance import BinanceUSAdapter
    from src.workstation.adapters.coinbase import CoinbaseAdapter
    from src.workstation.adapters.hyperliquid import HyperliquidAdapter
    from src.workstation.adapters.kraken import KrakenAdapter


LABEL = "SYNTHETIC / AUTHORED · local display only · NOT live market evidence"
_METADATA_TIME = 1_700_000_000_000_000_000
_ENDPOINTS = {
    "wss://ws.kraken.com/v2": "kraken",
    "wss://advanced-trade-ws.coinbase.com": "coinbase",
    "wss://stream.binance.us:9443/stream": "binance-us",
    "wss://api.hyperliquid.xyz/ws": "hyperliquid",
}
_MAX_SOCKETS = 128
_MAX_PAYLOAD = 2 * 1024 * 1024
_HISTORY_SECONDS = 7 * 24 * 60 * 60


def _encoded(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode()


class AuthoredMarkets:
    """Own native metadata, a numeric-loopback listener and bounded authored bars."""

    def __init__(self) -> None:
        self._adapters = {venue: create_adapter(venue) for venue in _ENDPOINTS.values()}
        self._snapshots = {venue: self._metadata(venue) for venue in self._adapters}
        self.instruments: dict[str, Instrument] = {
            str(instrument.instrument_id): instrument
            for snapshot in self._snapshots.values()
            for instrument in snapshot.instruments
        }
        self._markets = {
            venue: {
                instrument.native_symbol: instrument
                for instrument in snapshot.instruments
                if instrument.streamable and instrument.data_access == "available"
            }
            for venue, snapshot in self._snapshots.items()
        }
        self._sockets: dict[str, set[ServerConnection]] = {
            venue: set() for venue in self._adapters
        }
        self._server: Server | None = None
        self._port: int | None = None
        self._lifecycle = asyncio.Lock()

    def _metadata(self, venue: str) -> MetadataSnapshot:
        adapter = self._adapters[venue]
        if venue == "kraken":
            kraken_rows = {}
            for base, quote in (
                *((base, "USD") for base in AUTHORED_BASES),
                ("BTC", "USDC"),
                ("ADA", "USD"),
            ):
                native_base = "XBT" if base == "BTC" else base
                native_id = (
                    "XXBTZUSD"
                    if (base, quote) == ("BTC", "USD")
                    else native_base + quote
                )
                kraken_rows[native_id] = {
                    "wsname": f"{native_base}/{quote}",
                    "base": "XXBT" if base == "BTC" else base,
                    "quote": "ZUSD" if quote == "USD" else quote,
                    "lot_decimals": 3,
                    "pair_decimals": 2,
                    "tick_size": "0.01",
                    "ordermin": "0.001",
                    "status": "maintenance" if base == "ADA" else "online",
                }
            snapshot = cast("KrakenAdapter", adapter).parse_metadata(
                _encoded({"error": [], "result": kraken_rows}),
                fetch_wall_ns=_METADATA_TIME,
            )
        elif venue == "coinbase":
            products = []
            for base, quote in (
                *((base, "USD") for base in AUTHORED_BASES),
                ("BTC", "USDC"),
            ):
                row = {
                    "product_id": f"{base}-{quote}",
                    "product_type": "SPOT",
                    "base_currency_id": base,
                    "quote_currency_id": quote,
                    "price_increment": "0.01",
                    "base_increment": "0.001",
                    "base_min_size": "0.001",
                    "base_max_size": "1000000",
                    "quote_min_size": "1",
                    "quote_max_size": "1000000000",
                    "status": "online",
                }
                if quote == "USDC":
                    row["alias"] = "BTC-USD"
                products.append(row)
            raw = _encoded({"products": products, "pagination": {"has_next": False}})
            parsed: list[dict] = []
            coinbase = cast("CoinbaseAdapter", adapter)
            coinbase._metadata_page(raw, set(), parsed, 4096, 8 * 1024 * 1024)
            digest = sha256()
            digest.update(len(raw).to_bytes(8, "big"))
            digest.update(raw)
            snapshot = coinbase._metadata_snapshot(
                digest.hexdigest(), parsed, _METADATA_TIME, True
            )
        elif venue == "binance-us":
            binance_rows = [
                {
                    "symbol": base + "USDT",
                    "baseAsset": base,
                    "quoteAsset": "USDT",
                    "status": "TRADING",
                    "isSpotTradingAllowed": True,
                    "filters": [
                        {"filterType": "PRICE_FILTER", "tickSize": "0.01"},
                        {
                            "filterType": "LOT_SIZE",
                            "stepSize": "0.001",
                            "minQty": "0.001",
                            "maxQty": "1000000",
                        },
                        {"filterType": "MIN_NOTIONAL", "minNotional": "1"},
                    ],
                }
                for base in AUTHORED_BASES
            ]
            snapshot = cast("BinanceUSAdapter", adapter).parse_metadata(
                _encoded({"symbols": binance_rows}), fetch_wall_ns=_METADATA_TIME
            )
        else:
            meta = {
                "collateralToken": 0,
                "universe": [
                    *(
                        {"name": base, "szDecimals": 3, "maxLeverage": 10}
                        for base in AUTHORED_BASES
                    ),
                    {"name": "HYPE", "szDecimals": 2, "maxLeverage": 10},
                ],
            }
            spot = {
                "tokens": [
                    {
                        "index": 0,
                        "name": "USDC",
                        "tokenId": "authored-usdc-collateral",
                        "szDecimals": 6,
                    },
                    {
                        "index": 150,
                        "name": "HYPE",
                        "tokenId": "authored-hype-token",
                        "szDecimals": 2,
                    },
                ],
                "universe": [
                    {"index": 107, "name": "@107", "tokens": [150, 0]},
                ],
            }
            snapshot = cast("HyperliquidAdapter", adapter).parse_metadata(
                meta,
                spot,
                fetch_wall_ns=_METADATA_TIME,
                payload_hash=sha256(_encoded([meta, spot])).hexdigest(),
            )
        return replace(
            snapshot,
            source=LABEL,
            instruments=tuple(
                replace(
                    instrument,
                    metadata_source=LABEL,
                    data_access=(
                        "unsupported"
                        if instrument.data_access == "unsupported"
                        else "available"
                    ),
                    execution_access="unsupported",
                )
                for instrument in snapshot.instruments
            ),
        )

    def populate(self, catalog: AdapterCatalog) -> None:
        """Publish authored specifications only, never claim observed feed health."""
        for venue, snapshot in self._snapshots.items():
            if venue not in catalog.statuses:
                continue
            catalog.adapters[venue] = self._adapters[venue]
            catalog.instruments.apply_metadata(snapshot)
            catalog.statuses[venue] = VenueStatus(
                venue,
                "available",
                LABEL,
                (("metadata", "available"),),
                _METADATA_TIME,
            )

    async def start(self) -> None:
        async with self._lifecycle:
            if self._server is not None:
                return
            self._server = await serve(
                self._serve,
                "127.0.0.1",
                0,
                origins=[None],
                max_size=64 * 1024,
                max_queue=8,
                compression=None,
                open_timeout=5,
                close_timeout=2,
            )
            self._port = self._server.sockets[0].getsockname()[1]

    async def _serve(self, socket: ServerConnection) -> None:
        from tools.display_wire import serve_market

        path = socket.request.path if socket.request is not None else ""
        venue = path.removeprefix("/")
        if (
            venue not in self._sockets
            or sum(map(len, self._sockets.values())) >= _MAX_SOCKETS
        ):
            await socket.close(code=1008, reason="authored scope or capacity")
            return
        sockets = self._sockets[venue]
        sockets.add(socket)
        try:
            await serve_market(socket, venue, self._markets[venue])
        except ConnectionClosed:
            pass
        finally:
            sockets.discard(socket)

    def connect(self, endpoint: str, **kwargs):
        """Map only exact admitted native endpoints to this instance's listener."""
        if endpoint not in _ENDPOINTS:
            raise ValueError("unsupported authored endpoint")
        if self._server is None or self._port is None:
            raise RuntimeError("authored fixture is not started")
        allowed = {
            "max_size",
            "max_queue",
            "open_timeout",
            "close_timeout",
            "ping_interval",
            "ping_timeout",
            "proxy",
            "compression",
            "create_connection",
        }
        if kwargs.keys() - allowed:
            raise ValueError("unsupported authored connection option")
        options = {
            "max_size": _MAX_PAYLOAD,
            "max_queue": 1,
            "open_timeout": 5,
            "close_timeout": 2,
            "ping_interval": 20,
            "ping_timeout": 20,
            **kwargs,
            # websockets disables proxy discovery with None, not a proxy URL.
            "proxy": None,
            "compression": None,
        }
        for name, maximum in (("max_size", _MAX_PAYLOAD), ("max_queue", 32)):
            value = options[name]
            if type(value) is not int or value <= 0:
                raise ValueError("authored connection requires bounded queues")
            options[name] = min(value, maximum)
        venue = _ENDPOINTS[endpoint]
        return websocket_connect(f"ws://127.0.0.1:{self._port}/{venue}", **options)

    async def interrupt(self, venue: str) -> None:
        """Close current venue sockets; native owners perform their real recovery."""
        if venue not in self._sockets:
            raise ValueError("unsupported authored venue")
        await asyncio.gather(
            *(
                socket.close(code=1012, reason="authored interruption")
                for socket in tuple(self._sockets[venue])
            )
        )

    async def close(self) -> None:
        async with self._lifecycle:
            if self._server is None:
                return
            self._server.close()
            await self._server.wait_closed()
            self._server = None
            self._port = None

    @staticmethod
    def _bar(instrument: Instrument, start_ns: int, end_ns: int, now_ns: int) -> Candle:
        """Author independent aggregate history near, not equal to, the live tape."""
        start = start_ns // SECOND
        last = min((end_ns - 1) // SECOND, now_ns // SECOND)
        step = price_step(instrument)
        opening = base_price(instrument, start)
        closing = base_price(instrument, last) + (last // 7 % 3 - 1) * step
        low, high = min(opening, closing), max(opening, closing)
        # Bounded sampling of the same central path, plus explicitly authored
        # intrabar excursions; these bars are not reconstructed retained prints.
        for second in range(start, last + 1, max(1, (last - start) // 12)):
            price = base_price(instrument, second)
            low, high = min(low, price), max(high, price)
        seed = start // 60 + sum(map(ord, str(instrument.instrument_id)))
        high += (1 + seed % 3) * step
        low -= (1 + seed // 3 % 3) * step
        elapsed = Decimal(min(end_ns, now_ns) - start_ns) / SECOND
        volume = (
            Decimal(180_000)
            / Decimal(opening)
            * elapsed
            / 60
            * Decimal(65 + seed % 71)
            / 100
        ).quantize(Decimal("0.001"))
        return Candle(
            start_ns,
            end_ns,
            Decimal(opening),
            Decimal(high),
            Decimal(low),
            Decimal(closing),
            volume,
            end_ns <= now_ns,
        )

    async def candles(
        self,
        instrument: Instrument,
        interval: str,
        limit: int = 300,
        *,
        before_ns: str | None = None,
    ) -> dict:
        """Recent-only, independent synthetic venue OHLCV in the ordinary DTO."""
        if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
            raise ValueError("invalid candle limit")
        if before_ns is not None and (
            not isinstance(before_ns, str)
            or not before_ns.isascii()
            or not before_ns.isdigit()
            or before_ns.startswith("0")
            or len(before_ns) > 19
            or int(before_ns) > 2**63 - 1
        ):
            raise ValueError("invalid candle boundary")
        if self.instruments.get(str(instrument.instrument_id)) != instrument:
            raise ValueError("instrument outside authored scope")
        now = time.time_ns()
        supported = tuple(
            value
            for value in supported_intervals(instrument)
            if value in FIXED_SECONDS and FIXED_SECONDS[value] <= 86_400
        )
        reasons = [
            "synthetic_authored_display_only",
            "independent_authored_venue_bars_not_retained_tape",
            "authored_recent_only",
            "closed_is_time_boundary_not_completeness",
        ]
        bars = []
        state = "limited"
        unavailable = False
        if not instrument.streamable or instrument.data_access != "available":
            reasons.append("authored_instrument_unavailable")
            state, unavailable = "unavailable", True
        elif interval not in supported:
            reasons.append("unsupported_interval")
            state, unavailable = "unsupported", True
        elif before_ns is not None:
            reasons.append("authored_older_history_unavailable")
            unavailable = True
        else:
            width = FIXED_SECONDS[interval] * SECOND
            latest, _ = session_bucket(now, interval)
            oldest = max(
                latest - (limit - 1) * width,
                latest - _HISTORY_SECONDS * SECOND + width,
            )
            bars = [
                self._bar(instrument, start, start + width, now)
                for start in range(oldest, latest + 1, width)
            ]
        result = response(
            instrument,
            interval,
            bars,
            source="venue_ohlcv",
            now_ns=now,
            supported=supported,
            reasons=reasons,
            unavailable=unavailable,
        )
        result["series_key"] = series_key(instrument, interval)
        result["history"] = {
            "requested_before_ns": before_ns,
            "next_before_ns": None,
            "state": state,
            "pagination": "recent_only",
            "max_bars": MAX_LIMIT,
            "update_mode": "poll",
            "poll_interval_ms": 5000,
        }
        return result
