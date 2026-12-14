"""Pure, bounded public quote decoding; no connection or analytical ownership."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
import json
import re
from typing import Any, Literal

from .adapters.base import TransportRequest, parse_rfc3339_ns
from .adapters.coinbase_cde import is_cde_quote
from .adapters.hyperliquid import validate_price as validate_hyperliquid_price
from .instruments import Instrument
from .precision import DECIMAL_CONTEXT, decimal, exact_json_loads, nonnegative_int
from .transport import PublicTransportError


@dataclass(frozen=True)
class QuoteUpdate:
    instrument_id: str
    lane: Literal["touch", "context"]
    channel: str
    exchange_ns: int | None
    values: dict[str, str]


class _RejectedTicker(ValueError):
    """The envelope and identities are valid, but not the quoted values."""

    def __init__(self, sequence: int, updates: list[QuoteUpdate]):
        super().__init__("unusable ticker batch")
        self.sequence = sequence
        self.instruments = tuple(update.instrument_id for update in updates)


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("expected quote object")
    return value


def _array(value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError("expected quote array")
    return value


def _timestamp(value: Any) -> int | None:
    return parse_rfc3339_ns(value)


def _milliseconds(value: Any) -> int | None:
    return None if value is None else nonnegative_int(value, "quote time") * 1_000_000


def _touch(
    instrument: Instrument,
    channel: str,
    stamp: int | None,
    fields: dict[str, Any],
) -> QuoteUpdate:
    values: dict[str, str] = {}
    prices: dict[str, Decimal] = {}
    for name, raw in fields.items():
        value = decimal(raw, positive=True)
        if name.endswith("_size"):
            instrument.validate_quantity(value)
        else:
            if instrument.venue == "hyperliquid":
                validate_hyperliquid_price(instrument, value)
            else:
                instrument.validate_price(value)
            prices[name] = value
        values[name] = format(value, "f")
    if "bid" in prices and "ask" in prices:
        if prices["bid"] >= prices["ask"]:
            raise ValueError("locked or crossed quote")
        with localcontext(DECIMAL_CONTEXT):
            values["spread"] = format(prices["ask"] - prices["bid"], "f")
            values["mid"] = format((prices["ask"] + prices["bid"]) / 2, "f")
    return QuoteUpdate(str(instrument.instrument_id), "touch", channel, stamp, values)


def validate_quote_instrument(instrument: Instrument) -> bool:
    """Validate native metadata; report whether it can acquire a quote feed.

    Verified but unavailable products remain suitable for catalog visibility.
    No transport requests or connection-scoped state are allocated here.
    """
    if not isinstance(instrument, Instrument):
        raise ValueError("invalid quote instrument")
    if instrument.metadata_status != "verified" or instrument.lot_size is None:
        raise ValueError("quote metadata unavailable")
    family = (instrument.venue, instrument.api_family, instrument.market_type)
    if family not in (
        ("kraken", "spot-v2", "spot"),
        ("coinbase", "advanced-trade", "spot"),
        ("coinbase", "advanced-cde", "perpetual"),
        ("binance-us", "spot-v3", "spot"),
        ("gemini", "ws-v1", "spot"),
        ("hyperliquid", "info", "perpetual"),
        ("hyperliquid", "info", "spot"),
    ):
        raise ValueError("unsupported quote family")
    symbol = instrument.native_symbol
    if instrument.instrument_id != (
        f"{instrument.venue}:{instrument.api_family}:{instrument.market_type}:{symbol}"
    ):
        raise ValueError("invalid quote instrument identity")
    if family == ("coinbase", "advanced-cde", "perpetual"):
        if instrument.status != "active" or instrument.data_access in (
            "blocked",
            "unsupported",
        ):
            return False
        if not is_cde_quote(instrument):
            raise ValueError("unsupported Coinbase CDE quote identity")
    elif instrument.venue == "hyperliquid":
        if instrument.market_type == "perpetual":
            valid = instrument.dex_namespace == "default" and (
                re.fullmatch(r"[A-Za-z0-9]+", symbol, re.ASCII) is not None
            )
        else:
            valid = instrument.dex_namespace in (None, "spot") and (
                symbol == "PURR/USDC"
                or re.fullmatch(r"@[1-9][0-9]*", symbol, re.ASCII) is not None
            )
        if not valid:
            raise ValueError("unsupported Hyperliquid quote identity")
    else:
        pattern = {
            "kraken": r"[A-Z0-9]+/[A-Z0-9]+",
            "coinbase": r"[A-Z0-9]+-[A-Z0-9]+",
            "binance-us": r"[A-Z0-9]+",
            "gemini": r"[A-Z0-9]{1,32}",
        }[instrument.venue]
        if re.fullmatch(pattern, symbol, re.ASCII) is None:
            raise ValueError("invalid native quote symbol")
    if instrument.venue == "gemini":
        base, quote = instrument.base.ticker, instrument.quote.ticker
        if (
            symbol != base + quote
            or re.fullmatch(r"[A-Z0-9]+", base, re.ASCII) is None
            or re.fullmatch(r"[A-Z0-9]+", quote, re.ASCII) is None
            or instrument.native_asset_id != symbol
            or instrument.base.native_token_id not in (None, base)
            or instrument.quote.native_token_id not in (None, quote)
            or instrument.dex_namespace is not None
        ):
            raise ValueError("invalid Gemini native metadata identity")
    if family == ("coinbase", "advanced-trade", "spot"):
        base, quote = symbol.split("-")
        if (
            instrument.native_asset_id != symbol
            or instrument.base.ticker != base
            or instrument.quote.ticker != quote
            or instrument.base.native_token_id not in (None, base)
            or instrument.quote.native_token_id not in (None, quote)
        ):
            raise ValueError("invalid Coinbase native metadata identity")
        if symbol.endswith("-USDC"):
            # Advanced public channels mirror USD books except these two
            # documented distinct products. Require native currency metadata,
            # not ticker equivalence, before admitting either exception.
            # https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/websocket/websocket-endpoints.md
            if symbol not in ("USDT-USDC", "EURC-USDC"):
                raise ValueError("unsupported Coinbase unified alias")
            if (
                instrument.base.native_token_id != base
                or instrument.quote.native_token_id != quote
            ):
                raise ValueError("Coinbase distinct product metadata unavailable")
    return (
        instrument.status == "active"
        and instrument.data_access not in ("blocked", "unsupported")
        and (instrument.venue == "hyperliquid" or instrument.tick_size is not None)
    )


class QuoteProtocol:
    """One fresh decoder per physical connection, scoped to verified metadata."""

    endpoint: str
    requests: tuple[TransportRequest, ...]

    def __init__(self, instruments: tuple[Instrument, ...]) -> None:
        if not isinstance(instruments, tuple) or not instruments:
            raise ValueError("quote scope must be a nonempty tuple")
        self._instruments: dict[str, Instrument] = {}
        identities: set[str] = set()
        venue: str | None = None
        for instrument in instruments:
            if not validate_quote_instrument(instrument):
                raise ValueError("quote metadata unavailable")
            symbol = instrument.native_symbol
            if (
                venue is not None
                and venue != instrument.venue
                or symbol in self._instruments
                or instrument.instrument_id in identities
            ):
                raise ValueError("ambiguous quote scope")
            venue = instrument.venue
            self._instruments[symbol] = instrument
            identities.add(instrument.instrument_id)
        self._venue = instruments[0].venue
        bodies: list[dict[str, Any]]
        symbols = list(self._instruments)
        if self._venue == "kraken":
            self.endpoint = "wss://ws.kraken.com/v2"
            bodies = [
                {
                    "method": "subscribe",
                    "params": {
                        "channel": "ticker",
                        "symbol": symbols,
                        "event_trigger": "bbo",
                        "snapshot": True,
                    },
                }
            ]
        elif self._venue == "coinbase":
            self.endpoint = "wss://advanced-trade-ws.coinbase.com"
            bodies = [
                {"type": "subscribe", "channel": channel, "product_ids": symbols}
                for channel in ("ticker", "heartbeats")
            ]
        elif self._venue in ("binance-us", "gemini"):
            gemini = self._venue == "gemini"
            if gemini and len(symbols) > 64:
                raise ValueError("Gemini quote capacity exceeded")
            self.endpoint = (
                "wss://ws.gemini.com"
                if gemini
                else "wss://stream.binance.us:9443/stream"
            )
            bodies = [
                {
                    "method": "SUBSCRIBE",
                    "params": [f"{symbol.lower()}@bookTicker" for symbol in symbols],
                    "id": "1" if gemini else 1,
                }
            ]
        else:
            self.endpoint = "wss://api.hyperliquid.xyz/ws"
            bodies = [
                {
                    "method": "subscribe",
                    "subscription": {"type": channel, "coin": symbol},
                }
                for symbol in symbols
                for channel in ("bbo", "activeAssetCtx")
            ]
        self.requests = tuple(
            TransportRequest(
                "WS", self.endpoint, json.dumps(body, separators=(",", ":")).encode()
            )
            for body in bodies
        )
        self._sequence: int | None = None
        self._updates: dict[str, int] = {}
        self._last: dict[
            tuple[str, str], tuple[int | None, tuple[tuple[str, str], ...]]
        ] = {}

    def _instrument(self, symbol: Any) -> Instrument:
        if not isinstance(symbol, str) or symbol not in self._instruments:
            raise ValueError("quote symbol outside scope")
        return self._instruments[symbol]

    def consume(self, payload: str | bytes) -> tuple[QuoteUpdate, ...]:
        """Apply a frame to a latest-only monitor, including explicit withdrawals.

        Coinbase ticker rows are absolute, not deltas. A structurally valid
        but unusable batch withdraws every affected touch atomically. Consume
        its wire ordinal only; never advance an analytical book or trade stream.
        """
        try:
            return self.decode(payload)
        except _RejectedTicker as rejected:
            self._sequence = rejected.sequence
            return tuple(
                QuoteUpdate(identity, "touch", "ticker", None, {})
                for identity in rejected.instruments
            )

    def decode(self, payload: str | bytes) -> tuple[QuoteUpdate, ...]:
        """Decode atomically; rejected frames never advance sequence or observations."""
        # exact_json_loads bounds characters too; enforce UTF-8 wire bytes for text.
        if isinstance(payload, str):
            if len(payload) > 1_048_576:
                raise ValueError("quote frame size exceeded")
            if not payload.isascii():
                try:
                    size = len(payload.encode("utf-8"))
                except UnicodeError as exc:
                    raise ValueError("invalid quote text") from exc
                if size > 1_048_576:
                    raise ValueError("quote frame size exceeded")
        try:
            message = _object(exact_json_loads(payload, max_bytes=1_048_576))
            if (
                message.get("type") == "error"
                or message.get("channel") == "error"
                or message.get("success") is False
                or message.get("error") is not None
                or "code" in message
                and "msg" in message
            ):
                raise PublicTransportError("blocked")
            sequence: int | None = None
            update_id: tuple[str, int] | None = None
            if self._venue == "kraken":
                updates = self._kraken(message)
            elif self._venue == "coinbase":
                sequence = nonnegative_int(message["sequence_num"], "quote sequence")
                if self._sequence is not None and sequence <= self._sequence:
                    return ()
                expected = 0 if self._sequence is None else self._sequence + 1
                if sequence != expected:
                    raise ValueError("quote sequence gap")
                updates = self._coinbase(message, sequence)
            elif self._venue in ("binance-us", "gemini"):
                updates, update_id = (
                    self._gemini(message)
                    if self._venue == "gemini"
                    else self._binance(message)
                )
                if update_id is not None:
                    previous = self._updates.get(update_id[0])
                    if previous is not None and update_id[1] <= previous:
                        return ()
            else:
                updates = self._hyperliquid(message)
        except (KeyError, TypeError, ArithmeticError) as exc:
            raise ValueError("invalid quote payload") from exc
        # All rows, symbols and clocks are validated before any state is committed.
        result: list[QuoteUpdate] = []
        for update in updates:
            if sequence is not None or update_id is not None:
                result.append(update)
                continue
            key = (update.instrument_id, update.lane)
            fingerprint = (update.exchange_ns, tuple(update.values.items()))
            if self._last.get(key) != fingerprint:
                result.append(update)
                self._last[key] = fingerprint
        if sequence is not None:
            self._sequence = sequence
        if update_id is not None:
            self._updates[update_id[0]] = update_id[1]
        return tuple(result)

    def _kraken(self, message: dict[str, Any]) -> list[QuoteUpdate]:
        channel = message.get("channel")
        if message.get("method") == "subscribe":
            if message.get("success") is not True:
                raise ValueError("invalid quote acknowledgement")
            result = _object(message["result"])
            self._instrument(result["symbol"])
            if result.get("channel") != "ticker":
                raise ValueError("wrong quote acknowledgement channel")
            return []
        if channel == "heartbeat" or message.get("method") == "pong":
            return []
        if channel == "status":
            rows = _array(message["data"])
            if not rows:
                raise ValueError("empty quote status")
            if any(_object(row).get("system") != "online" for row in rows):
                raise ValueError("quote venue not online")
            return []
        if channel != "ticker" or message.get("type") not in ("snapshot", "update"):
            raise ValueError("unexpected Kraken quote channel")
        updates = []
        for raw in _array(message["data"]):
            row = _object(raw)
            instrument = self._instrument(row["symbol"])
            fields = {
                "bid": row["bid"],
                "ask": row["ask"],
                "bid_size": row["bid_qty"],
                "ask_size": row["ask_qty"],
            }
            if "last" in row:
                fields["last"] = row["last"]
            updates.append(
                _touch(instrument, "ticker", _timestamp(row.get("timestamp")), fields)
            )
        if not updates:
            raise ValueError("empty quote data")
        return updates

    def _coinbase(self, message: dict[str, Any], sequence: int) -> list[QuoteUpdate]:
        channel = message["channel"]
        stamp = _timestamp(message.get("timestamp"))
        events = _array(message["events"])
        updates = []
        rejected = False
        for raw_event in events:
            event = _object(raw_event)
            if channel == "subscriptions":
                for name, raw_symbols in _object(event["subscriptions"]).items():
                    if name not in ("ticker", "heartbeats"):
                        raise ValueError("unexpected quote subscription")
                    for symbol in _array(raw_symbols):
                        if not (name == "heartbeats" and symbol == "heartbeats"):
                            self._instrument(symbol)
            elif channel == "heartbeats":
                continue
            elif channel == "ticker":
                if event.get("type") not in ("snapshot", "update"):
                    raise ValueError("invalid ticker event")
                for raw in _array(event["tickers"]):
                    row = _object(raw)
                    instrument = self._instrument(row["product_id"])
                    fields = {"bid": row.get("best_bid"), "ask": row.get("best_ask")}
                    if instrument.market_type == "spot":
                        for source, target in (
                            ("best_bid_quantity", "bid_size"),
                            ("best_ask_quantity", "ask_size"),
                        ):
                            if source in row:
                                fields[target] = row[source]
                    if "price" in row:
                        fields["last"] = row["price"]
                    try:
                        update = _touch(instrument, "ticker", stamp, fields)
                    except (ValueError, ArithmeticError):
                        # Finish checking membership and structure even after a
                        # bad touch. An unknown product must fail the connection.
                        rejected = True
                        update = QuoteUpdate(
                            str(instrument.instrument_id), "touch", "ticker", None, {}
                        )
                    updates.append(update)
            else:
                raise ValueError("unexpected Coinbase quote channel")
        if channel not in ("ticker", "subscriptions", "heartbeats"):
            raise ValueError("unexpected Coinbase quote channel")
        if channel == "ticker" and not updates:
            raise ValueError("empty quote data")
        if rejected:
            raise _RejectedTicker(sequence, updates)
        return updates

    def _binance(
        self, message: dict[str, Any]
    ) -> tuple[list[QuoteUpdate], tuple[str, int] | None]:
        if "result" in message:
            if message.get("id") != 1 or type(message.get("id")) is not int:
                raise ValueError("wrong quote acknowledgement")
            if message["result"] is not None:
                raise PublicTransportError("blocked")
            return [], None
        row = _object(message["data"])
        instrument = self._instrument(row["s"])
        if message.get("stream") != f"{instrument.native_symbol.lower()}@bookTicker":
            raise ValueError("wrong quote stream")
        update_id = nonnegative_int(row["u"], "quote update")
        update = _touch(
            instrument,
            "bookTicker",
            _milliseconds(row.get("E")),
            {
                "bid": row["b"],
                "ask": row["a"],
                "bid_size": row["B"],
                "ask_size": row["A"],
            },
        )
        return [update], (instrument.native_symbol, update_id)

    def _gemini(
        self, message: dict[str, Any]
    ) -> tuple[list[QuoteUpdate], tuple[str, int] | None]:
        if "id" in message or "status" in message:
            if message.get("id") != "1" or type(message.get("status")) is not int:
                raise ValueError("wrong quote acknowledgement")
            if message["status"] != 200:
                raise PublicTransportError("blocked")
            if set(message) != {"id", "status"}:
                raise ValueError("invalid quote acknowledgement")
            return [], None
        symbol = message["s"]
        if not isinstance(symbol, str):
            raise ValueError("invalid Gemini quote symbol")
        instrument = self._instrument(symbol.upper())
        if symbol != instrument.native_symbol.lower():
            raise ValueError("wrong Gemini quote symbol")
        update_id = nonnegative_int(message["u"], "quote update")
        stamp = nonnegative_int(message["E"], "quote time")
        fields = {
            "bid": message["b"],
            "ask": message["a"],
            "bid_size": message["B"],
            "ask_size": message["A"],
        }
        for source, target in (("c", "last"), ("C", "last_size")):
            if source in message:
                fields[target] = message[source]
        return (
            [_touch(instrument, "bookTicker", stamp, fields)],
            (instrument.native_symbol, update_id),
        )

    def _hyperliquid(self, message: dict[str, Any]) -> list[QuoteUpdate]:
        channel = message.get("channel")
        if channel == "pong":
            return []
        data = _object(message["data"])
        if channel == "subscriptionResponse":
            subscription = _object(data["subscription"])
            self._instrument(subscription["coin"])
            if (
                data.get("method") != "subscribe"
                or subscription.get("type") not in ("bbo", "activeAssetCtx")
                or set(subscription) != {"type", "coin"}
            ):
                raise ValueError("wrong quote acknowledgement")
            return []
        instrument = self._instrument(data["coin"])
        if channel == "bbo":
            sides = _array(data["bbo"])
            if len(sides) != 2:
                raise ValueError("quote requires two sides")
            fields = {}
            for side, raw in zip(("bid", "ask"), sides):
                if raw is not None:
                    level = _object(raw)
                    fields[side] = level["px"]
                    fields[f"{side}_size"] = level["sz"]
                    nonnegative_int(level["n"], "quote order count")
            stamp = nonnegative_int(data["time"], "quote time") * 1_000_000
            return [_touch(instrument, "bbo", stamp, fields)]
        expected = (
            "activeSpotAssetCtx"
            if instrument.market_type == "spot"
            else "activeAssetCtx"
        )
        if channel != expected:
            raise ValueError("unexpected Hyperliquid quote channel")
        ctx = _object(data["ctx"])
        if (
            instrument.market_type == "spot"
            and {"oraclePx", "funding", "openInterest"} & ctx.keys()
        ):
            raise ValueError("perpetual context on spot quote")
        values = {}
        for source, target in (
            ("markPx", "mark"),
            ("oraclePx", "oracle"),
            ("funding", "funding"),
            ("openInterest", "open_interest"),
            ("dayNtlVlm", "day_notional_volume"),
        ):
            if source in ctx:
                value = decimal(
                    ctx[source],
                    positive=target in ("mark", "oracle"),
                    nonnegative=target in ("open_interest", "day_notional_volume"),
                )
                values[target] = format(value, "f")
        if not values:
            raise ValueError("empty quote context")
        return [
            QuoteUpdate(
                str(instrument.instrument_id),
                "context",
                expected,
                None,
                values,
            )
        ]
