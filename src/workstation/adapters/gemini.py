"""Gemini public spot v1 listing and single-topic WebSocket streams.

Depth20 is a periodic replacement, not a sequenced delta stream. Book ticker
belongs to the independent quote subscription, never to this book decoder.
"""

from hashlib import sha256
import json
import re
import time

from ..book import BookReducer
from ..events import BookUpdate, Control, LevelChange, RawFrame, SubscriptionKey, Trade
from ..instruments import (
    AssetIdentity,
    Instrument,
    InstrumentId,
    MetadataSnapshot,
    OrderConstraints,
    asset_identity_metadata_version,
    canonical_asset_id,
)
from ..precision import decimal, exact_json_loads, nonnegative_int
from ..quality import Capabilities
from ..transport import fetch_public
from .base import (
    DecodeError,
    DecodedEvent,
    DecodeResult,
    TransportRequest,
    parse_metadata_offloop,
)

_SYMBOL = re.compile(r"[A-Z0-9]{1,32}\Z", re.ASCII)
_LIST_LIMIT = 4096
_STARTERS = ("BTCUSD", "ETHUSD", "SOLUSD")


def _symbol(value: str) -> str:
    if not isinstance(value, str) or _SYMBOL.fullmatch(value) is None:
        raise ValueError("invalid Gemini native symbol")
    return value


class GeminiAdapter:
    venue = "gemini"
    api_family = "ws-v1"
    websocket_url = "wss://ws.gemini.com"
    symbols_url = "https://api.gemini.com/v1/symbols"
    details_url = "https://api.gemini.com/v1/symbols/details/"

    def __init__(self, *, primary_symbol: str | None = None):
        self.primary_symbol = (
            _symbol(primary_symbol) if primary_symbol is not None else None
        )
        self.symbols: tuple[str, ...] = ()

    @staticmethod
    def _listing(raw: bytes) -> tuple[str, ...]:
        data = exact_json_loads(raw)
        if not isinstance(data, list) or len(data) > _LIST_LIMIT:
            raise ValueError("invalid Gemini listing or listing capacity exceeded")
        seen: set[str] = set()
        symbols: list[str] = []
        for value in data:
            if (
                not isinstance(value, str)
                or not value.isascii()
                or value != value.lower()
            ):
                raise ValueError("invalid Gemini listing symbol")
            symbol = _symbol(value.upper())
            if symbol in seen:
                raise ValueError("duplicate Gemini listing symbol")
            seen.add(symbol)
            symbols.append(symbol)
        return tuple(symbols)

    async def discover(self) -> MetadataSnapshot:
        # A failed refresh must not leave an old listing eligible for verification.
        self.symbols = ()
        raw = await fetch_public(TransportRequest("GET", self.symbols_url))
        listed = await parse_metadata_offloop(self._listing, raw)
        requested = tuple(
            dict.fromkeys(
                symbol
                for symbol in (*_STARTERS, self.primary_symbol)
                if symbol is not None and symbol in listed
            )
        )
        instruments = []
        for symbol in requested:
            details_raw = await fetch_public(
                TransportRequest("GET", self.details_url + symbol), attempts=1
            )
            instruments.append(
                await parse_metadata_offloop(
                    self._instrument, symbol, details_raw, time.time_ns()
                )
            )
        # The list is authoritative membership; every descriptor preserves its own
        # detail response hash and fetch timestamp rather than a synthetic aggregate.
        snapshot = MetadataSnapshot(
            self.symbols_url,
            time.time_ns(),
            sha256(raw).hexdigest(),
            tuple(instruments),
        )
        self.symbols = listed
        return snapshot

    async def discover_symbol(self, symbol: str) -> MetadataSnapshot:
        symbol = _symbol(symbol)
        if symbol not in self.symbols:
            raise ValueError("Gemini symbol not previously listed")
        raw = await fetch_public(
            TransportRequest("GET", self.details_url + symbol), attempts=1
        )
        now = time.time_ns()
        item = await parse_metadata_offloop(self._instrument, symbol, raw, now)
        return MetadataSnapshot(
            self.details_url + symbol, now, sha256(raw).hexdigest(), (item,)
        )

    def _instrument(self, requested: str, raw: bytes, now: int) -> Instrument:
        row = exact_json_loads(raw)
        if not isinstance(row, dict) or row.get("result") == "error":
            raise ValueError("Gemini details unavailable")
        symbol = _symbol(row["symbol"])
        base_symbol, quote_symbol = (
            _symbol(row["base_currency"]),
            _symbol(row["quote_currency"]),
        )
        if (
            symbol != requested
            or symbol != base_symbol + quote_symbol
            or row.get("product_type") != "spot"
            or row.get("contract_type") != "vanilla"
            or row.get("contract_price_currency") != quote_symbol
        ):
            raise ValueError("unsupported Gemini product identity")
        native_status = row.get("status")
        if not isinstance(native_status, str):
            raise ValueError("invalid Gemini product status")
        status = {
            "open": "active",
            "closed": "suspended",
            "cancel_only": "suspended",
            "post_only": "active",
            "limit_only": "active",
        }.get(native_status)
        if status is None:
            raise ValueError("unavailable Gemini product status")
        if "wrap_enabled" in row and type(row["wrap_enabled"]) is not bool:
            raise ValueError("invalid Gemini wrap flag")
        if "alias" in row:
            raise ValueError("unsupported Gemini alias")
        base = AssetIdentity(
            canonical_asset_id(self.venue, base_symbol),
            base_symbol,
            native_token_id=base_symbol,
        )
        quote = AssetIdentity(
            canonical_asset_id(self.venue, quote_symbol),
            quote_symbol,
            native_token_id=quote_symbol,
        )
        digest = sha256(raw).hexdigest()
        return Instrument(
            InstrumentId(f"{self.venue}:{self.api_family}:spot:{symbol}"),
            asset_identity_metadata_version(f"{digest}:{now}:gemini-v1", base, quote),
            self.venue,
            self.api_family,
            symbol,
            base,
            quote,
            decimal(row["quote_increment"], positive=True),
            decimal(row["tick_size"], positive=True),
            native_asset_id=symbol,
            constraints=OrderConstraints(
                min_base=decimal(row["min_order_size"], positive=True)
            ),
            status=status,
            data_access="unknown",
            execution_access="unknown",
            metadata_asof_wall_ns=now,
            metadata_source=self.details_url + symbol,
        )

    def _validate(self, instrument: Instrument, key: SubscriptionKey) -> None:
        symbol = _symbol(instrument.native_symbol)
        if (
            instrument.venue != self.venue
            or instrument.api_family != self.api_family
            or instrument.market_type != "spot"
            or instrument.instrument_id != f"gemini:ws-v1:spot:{symbol}"
            or instrument.native_asset_id != symbol
            or instrument.base.native_token_id != instrument.base.ticker
            or instrument.quote.native_token_id != instrument.quote.ticker
            or symbol != instrument.base.ticker + instrument.quote.ticker
            or instrument.metadata_status != "verified"
            or instrument.data_access in ("blocked", "unsupported")
        ):
            raise ValueError("unsupported Gemini instrument")
        if (
            key.venue != self.venue
            or key.api_family != self.api_family
            or key.instrument_id != instrument.instrument_id
            or key.channel not in ("book", "trades")
            or key.aggregation
            or (
                key.depth not in (None, 20)
                if key.channel == "book"
                else key.depth is not None
            )
        ):
            raise ValueError("unsupported Gemini subscription")

    def capabilities(
        self, instrument: Instrument, key: SubscriptionKey
    ) -> Capabilities:
        self._validate(instrument, key)
        return Capabilities(
            snapshot=key.channel == "book",
            deltas=False,
            trades=key.channel == "trades",
            exact_event_flow=False,
        )

    def ws_endpoint(self, instrument: Instrument, key: SubscriptionKey) -> str:
        self._validate(instrument, key)
        return self.websocket_url

    def subscription_requests(
        self, instrument: Instrument, key: SubscriptionKey
    ) -> tuple[TransportRequest, ...]:
        self._validate(instrument, key)
        topic = f"{instrument.native_symbol.lower()}@{'depth20' if key.channel == 'book' else 'trade'}"
        return (
            TransportRequest(
                "WS",
                self.websocket_url,
                json.dumps(
                    {"id": "1", "method": "SUBSCRIBE", "params": [topic]},
                    separators=(",", ":"),
                ).encode(),
            ),
        )

    def snapshot_request(self, instrument: Instrument, key: SubscriptionKey) -> None:
        self._validate(instrument, key)
        return None

    def new_reducer(self, instrument: Instrument, key: SubscriptionKey) -> BookReducer:
        self._validate(instrument, key)
        reducer = BookReducer(
            instrument,
            key,
            capabilities=self.capabilities(instrument, key),
            effective_depth=20 if key.channel == "book" else None,
            max_levels=20 if key.channel == "book" else 100_000,
            strategy_id=(
                "gemini-depth20-replacement-v1"
                if key.channel == "book"
                else "gemini-trades-v1"
            ),
            adapter_revision="gemini-v1",
        )
        reducer._heartbeat_is_book_observation = False
        return reducer

    def decode(
        self, frame: RawFrame, instrument: Instrument, key: SubscriptionKey
    ) -> DecodeResult:
        try:
            self._validate(instrument, key)
            if frame.transport != "ws" or frame.endpoint_id != self.websocket_url:
                raise ValueError("wrong Gemini transport or endpoint")
            data = exact_json_loads(frame.payload)
            if not isinstance(data, dict):
                raise ValueError("invalid Gemini message")
            if "status" in data or "id" in data:
                if (
                    set(data) == {"id", "status"}
                    and data["id"] == "1"
                    and type(data["status"]) is int
                ):
                    if data["status"] == 200:
                        return DecodeResult(controls=(Control("ack"),))
                    return DecodeResult(
                        controls=(
                            Control(
                                "rejection",
                                "subscription_rejected",
                                str(data["status"]),
                            ),
                        )
                    )
                if (
                    data.get("id") == "1"
                    and type(data.get("status")) is int
                    and data["status"] != 200
                ):
                    return DecodeResult(
                        controls=(
                            Control(
                                "rejection",
                                "subscription_rejected",
                                str(data["status"]),
                            ),
                        )
                    )
                raise ValueError("invalid Gemini subscription response")
            if key.channel == "book":
                if set(data) != {"lastUpdateId", "bids", "asks"}:
                    raise ValueError("wrong Gemini depth20 channel")
                nonnegative_int(data["lastUpdateId"])
                changes = []
                for side, field in (("bid", "bids"), ("ask", "asks")):
                    rows = data[field]
                    if not isinstance(rows, list) or not 1 <= len(rows) <= 20:
                        raise ValueError("invalid Gemini depth20 side")
                    seen = set()
                    for row in rows:
                        if (
                            not isinstance(row, list)
                            or len(row) != 2
                            or not all(isinstance(v, str) for v in row)
                        ):
                            raise ValueError("invalid Gemini depth20 level")
                        price, quantity = (
                            decimal(row[0], positive=True),
                            decimal(row[1], positive=True),
                        )
                        instrument.validate_price(price)
                        instrument.validate_quantity(quantity)
                        if price in seen:
                            raise ValueError("duplicate Gemini depth20 level")
                        seen.add(price)
                        changes.append(LevelChange(side, price, quantity))
                bids = [change.price for change in changes if change.side == "bid"]
                asks = [change.price for change in changes if change.side == "ask"]
                if max(bids) >= min(asks):
                    raise ValueError("crossed Gemini depth20")
                return DecodeResult(
                    events=(
                        DecodedEvent(
                            BookUpdate("snapshot", tuple(changes), subscribed_depth=20)
                        ),
                    )
                )
            if (
                set(data) != {"s", "t", "p", "q", "m", "E"}
                or data["s"] != instrument.native_symbol.lower()
            ):
                raise ValueError("wrong Gemini trade channel or symbol")
            trade_id = str(nonnegative_int(data["t"], "trade ID"))
            event_ns = nonnegative_int(data["E"], "trade timestamp")
            if type(data["m"]) is not bool:
                raise ValueError("invalid Gemini maker side")
            if not isinstance(data["p"], str) or not isinstance(data["q"], str):
                raise ValueError("invalid Gemini trade precision")
            price, quantity = (
                decimal(data["p"], positive=True),
                decimal(data["q"], positive=True),
            )
            instrument.validate_price(price)
            instrument.validate_quantity(quantity)
            return DecodeResult(
                events=(
                    DecodedEvent(
                        Trade(
                            trade_id,
                            f"{instrument.instrument_id}:trade:{trade_id}",
                            price,
                            quantity,
                            taker_side="sell" if data["m"] else "buy",
                            side_provenance="gemini_buyer_maker_inverted",
                        ),
                        exchange_event_wall_ns=event_ns,
                        exchange_time_kind="trade",
                    ),
                )
            )
        except (
            ValueError,
            KeyError,
            TypeError,
            ArithmeticError,
            AttributeError,
        ) as exc:
            return DecodeResult(
                error=DecodeError(
                    "invalid_gemini_message", frame.payload_sha256, str(exc)[:4096]
                )
            )
