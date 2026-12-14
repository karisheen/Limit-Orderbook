"""Authored native market protocols served only by the local display fixture.

These bytes intentionally enter the ordinary adapter/quote decoders. Nothing here
constructs normalized events, changes feed quality, or opens an upstream socket.
"""

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from itertools import islice
import json
import time
import zlib

from websockets.exceptions import ConnectionClosed

from src.workstation.instruments import Instrument
from src.workstation.precision import exact_json_loads

from tools.display_prices import base_price, price_step


_PERIOD = 0.25
# Physical quote sockets carry the union of up to four owners. The display
# service, not this native wire fixture, enforces each owner's 48-watch limit.
_MAX_SYMBOLS = 64
_MAX_LANES = 2 * _MAX_SYMBOLS


def _wire(value: object) -> str:
    """Encode Decimal as a JSON number, preserving Kraken's CRC lexical zeros."""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dict):
        fields = (json.dumps(k) + ":" + _wire(v) for k, v in value.items())
        return "{" + ",".join(fields) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_wire(v) for v in value) + "]"
    return json.dumps(value, separators=(",", ":"), allow_nan=False)


def _stamp(ns: int) -> str:
    return (
        datetime.fromtimestamp(ns // 1_000_000_000, timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S"
        )
        + f".{ns % 1_000_000_000:09d}Z"
    )


def _size(instrument: Instrument, units: int) -> Decimal:
    lot_size = instrument.lot_size
    if lot_size is None:
        raise ValueError("authored quantity requires verified lot size")
    return lot_size * units


def _ladder(
    instrument: Instrument, depth: int, ns: int
) -> tuple[dict[Decimal, Decimal], ...]:
    middle = base_price(instrument, ns // 1_000_000_000)
    step = price_step(instrument)
    pulse = ns // 250_000_000
    # Decimal construction (rather than binary floats) preserves native precision.
    return tuple(
        {
            Decimal(f"{middle + direction * step * level}.00"): _size(
                instrument, 40 + (level * 17 + pulse * 3 + side * 11) % 151
            )
            for level in range(1, depth + 1)
        }
        for side, direction in enumerate((-1, 1))
    )


def _changes(
    previous: tuple[dict[Decimal, Decimal], ...],
    current: tuple[dict[Decimal, Decimal], ...],
) -> Iterator[tuple[int, Decimal, Decimal]]:
    """Absolute deltas delete retired prices before adding the current ladder."""
    for side, levels in enumerate(current):
        if previous:
            for price in previous[side]:
                if price not in levels:
                    yield side, price, Decimal("0.000")
        for price, quantity in levels.items():
            if not previous or previous[side].get(price) != quantity:
                yield side, price, quantity


def _crc(levels: tuple[dict[Decimal, Decimal], ...]) -> int:
    # Independently author the documented asks-then-bids top-ten checksum.
    def digits(value: Decimal) -> str:
        return format(value, "f").replace(".", "").lstrip("0")

    material = "".join(
        digits(price) + digits(quantity)
        for side in (levels[1], levels[0])
        for price, quantity in islice(side.items(), 10)
    )
    return zlib.crc32(material.encode("ascii")) & 0xFFFFFFFF


@dataclass
class _Lane:
    channel: str
    symbol: str
    depth: int = 0
    initial: bool = True
    previous: tuple[dict[Decimal, Decimal], ...] = ()


class _Market:
    def __init__(self, socket, venue: str, instruments: dict[str, Instrument]):
        self.socket = socket
        self.venue = venue
        self.instruments = instruments
        self.lanes: dict[tuple[str, str], _Lane] = {}
        self.sequence = 0
        self.tick = 0
        self.heartbeat = False
        self.status_sent = False

    async def send(self, message: dict) -> None:
        if self.venue == "coinbase":
            message["sequence_num"] = self.sequence
            message["timestamp"] = _stamp(time.time_ns())
            self.sequence += 1
        await self.socket.send(_wire(message))

    def symbols(self, values) -> list[str]:
        if (
            not isinstance(values, list)
            or not 1 <= len(values) <= _MAX_SYMBOLS
            or any(not isinstance(symbol, str) for symbol in values)
            or len(set(values)) != len(values)
            or any(symbol not in self.instruments for symbol in values)
        ):
            raise ValueError("unknown or duplicate native symbol")
        return values

    def admit(self, lanes: list[_Lane]) -> None:
        keys = {(lane.channel, lane.symbol) for lane in lanes}
        if len(self.lanes.keys() | keys) > _MAX_LANES:
            raise ValueError("subscription bound exceeded")
        for lane in lanes:
            prior = self.lanes.get((lane.channel, lane.symbol))
            if prior is not None and prior.depth != lane.depth:
                raise ValueError("conflicting subscription depth")

    def install(self, lanes: list[_Lane]) -> None:
        for lane in lanes:
            self.lanes.setdefault((lane.channel, lane.symbol), lane)

    async def request(self, payload) -> None:
        request = exact_json_loads(payload, max_bytes=16_384)
        if not isinstance(request, dict):
            raise ValueError("subscription must be an object")
        if self.venue == "kraken":
            await self.kraken_request(request)
        elif self.venue == "coinbase":
            await self.coinbase_request(request)
        elif self.venue == "binance-us":
            await self.binance_request(request)
        else:
            await self.hyperliquid_request(request)

    async def kraken_request(self, request: dict) -> None:
        if request.get("method") == "ping" and not request.keys() - {
            "method",
            "req_id",
        }:
            reply: dict[str, object] = {"method": "pong"}
            if "req_id" in request:
                reply["req_id"] = request["req_id"]
            await self.send(reply)
            return
        if request.get("method") != "subscribe" or request.keys() - {
            "method",
            "params",
            "req_id",
        }:
            raise ValueError("unsupported Kraken request")
        params = request.get("params")
        if not isinstance(params, dict):
            raise ValueError("missing Kraken parameters")
        channel = params.get("channel")
        allowed = {"channel", "symbol", "snapshot"}
        if channel == "book":
            allowed.add("depth")
            if type(params.get("depth")) is not int or params["depth"] not in (10, 25):
                raise ValueError("authored Kraken depth must be 10 or 25")
        elif channel == "ticker":
            allowed.add("event_trigger")
            if params.get("event_trigger") != "bbo":
                raise ValueError("ticker requires explicit bbo trigger")
        elif channel != "trade":
            raise ValueError("unsupported Kraken channel")
        if params.keys() - allowed or params.get("snapshot") is not True:
            raise ValueError("unexpected Kraken subscription options")
        symbols = self.symbols(params.get("symbol"))
        lanes = [_Lane(channel, symbol, params.get("depth", 0)) for symbol in symbols]
        self.admit(lanes)
        if not self.status_sent:
            await self.send(
                {
                    "channel": "status",
                    "type": "update",
                    "data": [{"system": "online", "version": "authored-display"}],
                }
            )
            self.status_sent = True
        for symbol in symbols:
            result = {"channel": channel, "symbol": symbol, "snapshot": True}
            if channel == "book":
                result["depth"] = params["depth"]
            if channel == "ticker":
                result["event_trigger"] = "bbo"
            reply = {"method": "subscribe", "success": True, "result": result}
            if "req_id" in request:
                reply["req_id"] = request["req_id"]
            await self.send(reply)
        self.install(lanes)

    async def coinbase_request(self, request: dict) -> None:
        if (
            set(request) != {"type", "channel", "product_ids"}
            or request["type"] != "subscribe"
        ):
            raise ValueError("unsupported Coinbase request")
        channel = request["channel"]
        if channel not in ("level2", "market_trades", "ticker", "heartbeats"):
            raise ValueError("unsupported Coinbase channel")
        symbols = self.symbols(request["product_ids"])
        lanes = (
            []
            if channel == "heartbeats"
            else [
                _Lane(channel, symbol, 25 if channel == "level2" else 0)
                for symbol in symbols
            ]
        )
        self.admit(lanes)
        subscriptions: dict[str, list[str]] = {}
        for lane in (*self.lanes.values(), *lanes):
            subscribed = subscriptions.setdefault(lane.channel, [])
            if lane.symbol not in subscribed:
                subscribed.append(lane.symbol)
        if self.heartbeat or channel == "heartbeats":
            subscriptions["heartbeats"] = ["heartbeats"]
        await self.send(
            {
                "channel": "subscriptions",
                "events": [{"subscriptions": subscriptions}],
            }
        )
        self.install(lanes)
        self.heartbeat = self.heartbeat or channel == "heartbeats"

    async def binance_request(self, request: dict) -> None:
        if (
            set(request) != {"method", "params", "id"}
            or request["method"] != "SUBSCRIBE"
            or type(request["id"]) is not int
            or request["id"] != 1
        ):
            raise ValueError("unsupported Binance.US request")
        streams = request["params"]
        if (
            not isinstance(streams, list)
            or not 1 <= len(streams) <= _MAX_SYMBOLS
            or any(not isinstance(stream, str) for stream in streams)
            or len(set(streams)) != len(streams)
        ):
            raise ValueError("invalid Binance.US streams")
        symbols = {symbol.lower(): symbol for symbol in self.instruments}
        lanes = []
        for stream in streams:
            symbol, separator, channel = stream.partition("@")
            if (
                not separator
                or symbol not in symbols
                or channel
                not in (
                    "trade",
                    "bookTicker",
                    "depth5@100ms",
                    "depth10@100ms",
                    "depth20@100ms",
                )
            ):
                raise ValueError("unsupported Binance.US stream")
            depth = (
                int(channel[5 : channel.index("@")])
                if channel.startswith("depth")
                else 0
            )
            lanes.append(_Lane(channel, symbols[symbol], depth))
        self.admit(lanes)
        await self.send({"result": None, "id": 1})
        self.install(lanes)

    async def hyperliquid_request(self, request: dict) -> None:
        if request == {"method": "ping"}:
            await self.send({"channel": "pong"})
            return
        if (
            set(request) != {"method", "subscription"}
            or request["method"] != "subscribe"
        ):
            raise ValueError("unsupported Hyperliquid request")
        subscription = request["subscription"]
        if not isinstance(subscription, dict):
            raise ValueError("missing Hyperliquid subscription")
        channel = subscription.get("type")
        if channel == "allMids":
            if set(subscription) != {"type"}:
                raise ValueError("unsupported reference namespace")
            lanes = [_Lane(channel, "")]
        else:
            allowed = {"type", "coin"}
            depth = 0
            if channel == "l2Book":
                allowed.add("fast")
                if "fast" in subscription and type(subscription["fast"]) is not bool:
                    raise ValueError("invalid fast option")
                depth = 5 if subscription.get("fast", False) else 20
            elif channel not in ("trades", "bbo", "activeAssetCtx"):
                raise ValueError("unsupported Hyperliquid channel")
            if subscription.keys() - allowed:
                raise ValueError("unsupported Hyperliquid aggregation")
            symbol = self.symbols([subscription.get("coin")])[0]
            lanes = [_Lane(channel, symbol, depth)]
        self.admit(lanes)
        await self.send(
            {
                "channel": "subscriptionResponse",
                "data": {"method": "subscribe", "subscription": subscription},
            }
        )
        self.install(lanes)

    async def publish(self, ns: int) -> None:
        self.tick += 1
        for lane in self.lanes.values():
            # Quotes/context run at 2 Hz; actual books and individual tape at 4 Hz.
            quote = lane.channel in (
                "ticker",
                "bookTicker",
                "bbo",
                "activeAssetCtx",
                "allMids",
            )
            if quote and self.tick % 2 and not lane.initial:
                continue
            if lane.channel == "allMids":
                await self.send(
                    {
                        "channel": "allMids",
                        "data": {
                            "mids": {
                                symbol: str(base_price(instrument, ns // 1_000_000_000))
                                for symbol, instrument in self.instruments.items()
                            }
                        },
                    }
                )
            elif lane.depth:
                await self.book(lane, self.instruments[lane.symbol], ns)
            elif lane.channel in ("trade", "market_trades", "trades"):
                await self.trades(lane, self.instruments[lane.symbol], ns)
            else:
                await self.quote(lane, self.instruments[lane.symbol], ns)
            lane.initial = False
        if self.tick % 4 == 0 and self.lanes:
            if self.venue == "kraken":
                await self.send({"channel": "heartbeat"})
            elif self.venue == "coinbase" and self.heartbeat:
                await self.send(
                    {
                        "channel": "heartbeats",
                        "events": [
                            {
                                "current_time": _stamp(ns),
                                "heartbeat_counter": str(self.tick // 4),
                            }
                        ],
                    }
                )
        # Binance has no JSON heartbeat. WebSocket ping/pong belongs to the
        # listener; Hyperliquid's application ping receives a pong in request().

    async def book(self, lane: _Lane, instrument: Instrument, ns: int) -> None:
        levels = _ladder(instrument, lane.depth, ns)
        kind = "snapshot" if lane.initial else "update"
        if self.venue == "kraken":
            rows: dict[str, list[dict[str, Decimal]]] = {"bids": [], "asks": []}
            for side, price, quantity in _changes(lane.previous, levels):
                rows[("bids", "asks")[side]].append({"price": price, "qty": quantity})
            await self.send(
                {
                    "channel": "book",
                    "type": kind,
                    "data": [
                        {
                            "symbol": lane.symbol,
                            **rows,
                            "checksum": _crc(levels),
                            "timestamp": _stamp(ns),
                        }
                    ],
                }
            )
            lane.previous = levels
        elif self.venue == "coinbase":
            stamp = _stamp(ns)
            updates = [
                {
                    "side": ("bid", "offer")[side],
                    "price_level": format(price, "f"),
                    "new_quantity": format(quantity, "f"),
                    "event_time": stamp,
                }
                for side, price, quantity in _changes(lane.previous, levels)
            ]
            await self.send(
                {
                    "channel": "l2_data",
                    "events": [
                        {
                            "type": kind,
                            "product_id": lane.symbol,
                            "updates": updates,
                        }
                    ],
                }
            )
            lane.previous = levels
        elif self.venue == "binance-us":
            await self.send(
                {
                    "stream": f"{lane.symbol.lower()}@{lane.channel}",
                    "data": {
                        "lastUpdateId": ns // 1_000_000,
                        "bids": [
                            [format(p, "f"), format(q, "f")]
                            for p, q in levels[0].items()
                        ],
                        "asks": [
                            [format(p, "f"), format(q, "f")]
                            for p, q in levels[1].items()
                        ],
                    },
                }
            )
        else:
            await self.send(
                {
                    "channel": "l2Book",
                    "data": {
                        "coin": lane.symbol,
                        "time": ns // 1_000_000,
                        "levels": [
                            [
                                {
                                    "px": format(p, ".0f"),
                                    "sz": format(q, "f"),
                                    "n": 1 + index % 5,
                                }
                                for index, (p, q) in enumerate(side.items())
                            ]
                            for side in levels
                        ],
                    },
                }
            )

    async def trades(self, lane: _Lane, instrument: Instrument, ns: int) -> None:
        history = lane.initial and self.venue in ("kraken", "coinbase")
        event_ns = ns - 1_000_000_000 if history else ns
        slot = event_ns // 250_000_000
        count = 1 + int(slot % 3 == 0)
        middle = base_price(instrument, event_ns // 1_000_000_000)
        rows = []
        for index in range(count):
            buy = (slot + index) % 2 == 0
            price = middle + (
                price_step(instrument) if buy else -price_step(instrument)
            )
            quantity = _size(instrument, 1 + (slot * 7 + index * 3) % 29)
            trade_id = slot * 2 + index
            if self.venue == "kraken":
                rows.append(
                    {
                        "symbol": lane.symbol,
                        "trade_id": trade_id,
                        "price": Decimal(f"{price}.00"),
                        "qty": quantity,
                        "side": "buy" if buy else "sell",
                        "ord_type": "market",
                        "timestamp": _stamp(event_ns),
                    }
                )
            elif self.venue == "coinbase":
                rows.append(
                    {
                        "product_id": lane.symbol,
                        "trade_id": str(trade_id),
                        "price": str(price),
                        "size": format(quantity, "f"),
                        "side": "SELL" if buy else "BUY",
                        "time": _stamp(event_ns),
                    }
                )
            elif self.venue == "binance-us":
                # One native @trade row is one individual execution, never aggTrade.
                await self.send(
                    {
                        "stream": f"{lane.symbol.lower()}@trade",
                        "data": {
                            "e": "trade",
                            "E": ns // 1_000_000,
                            "s": lane.symbol,
                            "t": trade_id,
                            "p": str(price),
                            "q": format(quantity, "f"),
                            "T": event_ns // 1_000_000,
                            "m": not buy,
                        },
                    }
                )
            else:
                rows.append(
                    {
                        "coin": lane.symbol,
                        "tid": trade_id,
                        "px": str(price),
                        "sz": format(quantity, "f"),
                        "side": "B" if buy else "A",
                        "time": event_ns // 1_000_000,
                        "hash": f"0x{trade_id:064x}",
                    }
                )
        if self.venue == "kraken":
            await self.send(
                {
                    "channel": "trade",
                    "type": "snapshot" if history else "update",
                    "data": rows,
                }
            )
        elif self.venue == "coinbase":
            # A native empty batch still consumes a connection sequence position,
            # but does not invent a trade observation or refresh the tape clock.
            if not history and self.tick % 16 == 0:
                rows = []
            await self.send(
                {
                    "channel": "market_trades",
                    "events": [
                        {
                            "type": "snapshot" if history else "update",
                            "trades": rows,
                        }
                    ],
                }
            )
        elif self.venue == "hyperliquid":
            await self.send({"channel": "trades", "data": rows})

    async def quote(self, lane: _Lane, instrument: Instrument, ns: int) -> None:
        middle = base_price(instrument, ns // 1_000_000_000)
        step = price_step(instrument)
        bid, ask = str(middle - step), str(middle + step)
        slot = ns // 250_000_000
        last_buy = (slot + int(slot % 3 == 0)) % 2 == 0
        last = str(middle + (step if last_buy else -step))
        sizes = [
            format(_size(instrument, 40 + (17 + slot * 3 + side * 11) % 151), "f")
            for side in (0, 1)
        ]
        partial = not lane.initial and self.tick % 12 == 0
        if self.venue == "kraken":
            row = {
                "symbol": lane.symbol,
                "bid": Decimal(bid + ".00"),
                "ask": Decimal(ask + ".00"),
                "bid_qty": Decimal(sizes[0]),
                "ask_qty": Decimal(sizes[1]),
                "timestamp": _stamp(ns),
            }
            if not partial:
                row["last"] = Decimal(last + ".00")
            await self.send(
                {
                    "channel": "ticker",
                    "type": "snapshot" if lane.initial else "update",
                    "data": [row],
                }
            )
        elif self.venue == "coinbase":
            row = {"product_id": lane.symbol, "best_bid": bid, "best_ask": ask}
            if not partial:
                row.update(
                    best_bid_quantity=sizes[0],
                    best_ask_quantity=sizes[1],
                    price=last,
                )
            await self.send(
                {
                    "channel": "ticker",
                    "events": [
                        {
                            "type": "snapshot" if lane.initial else "update",
                            "tickers": [row],
                        }
                    ],
                }
            )
        elif self.venue == "binance-us":
            # Native bookTicker has no guaranteed venue clock; do not invent E.
            await self.send(
                {
                    "stream": f"{lane.symbol.lower()}@bookTicker",
                    "data": {
                        "s": lane.symbol,
                        "u": ns // 1_000_000,
                        "b": bid,
                        "a": ask,
                        "B": sizes[0],
                        "A": sizes[1],
                    },
                }
            )
        elif lane.channel == "bbo":
            sides: list[dict[str, str | int] | None] = [
                {"px": bid, "sz": sizes[0], "n": 1},
                {"px": ask, "sz": sizes[1], "n": 1},
            ]
            if partial:
                sides[(self.tick // 12) % 2] = None
            await self.send(
                {
                    "channel": "bbo",
                    "data": {
                        "coin": lane.symbol,
                        "time": ns // 1_000_000,
                        "bbo": sides,
                    },
                }
            )
        else:
            # Native context has no exchange timestamp. Preserve the documented
            # quote-denominated rolling volume as an exact nonnegative string.
            ctx = {
                "markPx": str(middle),
                "prevDayPx": str(middle - step),
                "dayNtlVlm": "1234567.890000",
            }
            # Adapter context requires its complete native context; only the
            # separately multiplexed quote lane exercises optional-field updates.
            quote_context = ("bbo", lane.symbol) in self.lanes
            if instrument.market_type == "perpetual" and not (
                partial and quote_context
            ):
                ctx.update(
                    oraclePx=str(middle - step),
                    funding="0.000012",
                    openInterest=str(1000 + (ns // 1_000_000) % 31),
                )
            channel = (
                "activeSpotAssetCtx"
                if instrument.market_type == "spot"
                else "activeAssetCtx"
            )
            await self.send(
                {
                    "channel": channel,
                    "data": {
                        "coin": lane.symbol,
                        "ctx": ctx,
                    },
                }
            )

    async def reject(self) -> None:
        if self.venue == "kraken":
            message = {
                "method": "subscribe",
                "success": False,
                "error": "unsupported authored subscription",
            }
        elif self.venue == "coinbase":
            message = {
                "type": "error",
                "message": "unsupported authored subscription",
            }
        elif self.venue == "binance-us":
            message = {
                "code": 2,
                "msg": "unsupported authored subscription",
                "id": 1,
            }
        else:
            message = {
                "channel": "error",
                "data": "unsupported authored subscription",
            }
        await self.send(message)
        await self.socket.close(code=1008, reason="unsupported authored subscription")


async def serve_market(socket, venue: str, instruments: dict[str, Instrument]) -> None:
    """Serve requested native lanes until peer close; never contact a provider."""
    if (
        venue not in ("kraken", "coinbase", "binance-us", "hyperliquid")
        or not 1 <= len(instruments) <= _MAX_SYMBOLS
        or any(
            symbol != instrument.native_symbol
            or instrument.venue != venue
            or not instrument.streamable
            for symbol, instrument in instruments.items()
        )
    ):
        raise ValueError("invalid authored venue scope")
    market = _Market(socket, venue, instruments)
    loop = asyncio.get_running_loop()
    receive = asyncio.create_task(socket.recv())
    deadline = loop.time() + _PERIOD
    try:
        while True:
            done, _ = await asyncio.wait(
                (receive,), timeout=max(0, deadline - loop.time())
            )
            if done:
                payload = receive.result()
                try:
                    await market.request(payload)
                except (ValueError, TypeError, KeyError, ArithmeticError):
                    await market.reject()
                    return
                receive = asyncio.create_task(socket.recv())
            now = loop.time()
            if now >= deadline:
                await market.publish(time.time_ns())
                # No catch-up burst after a blocked client: bound authored work.
                deadline = loop.time() + _PERIOD
    except ConnectionClosed:
        # Normal close and fixture interruption both terminate this socket epoch;
        # the ordinary supervisor owns reconnect/loss semantics, not the fixture.
        return
    finally:
        receive.cancel()
        await asyncio.gather(receive, return_exceptions=True)
