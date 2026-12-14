"""Public Coinbase Advanced Trade only; never Coinbase Exchange wire schemas."""

from dataclasses import replace
from hashlib import sha256
import json
import re
import time
from urllib.parse import urlencode

from ..book import BookReducer, Reduction
from ..events import (
    BookUpdate,
    Control,
    EventEnvelope,
    LevelChange,
    RawFrame,
    SequenceInfo,
    SubscriptionKey,
    Trade,
)
from ..instruments import (
    AssetIdentity,
    Instrument,
    InstrumentId,
    MetadataSnapshot,
    OrderConstraints,
    asset_identity_metadata_version,
    canonical_asset_id,
)
from ..precision import (
    MAX_MARKET_DATA_BYTES,
    decimal,
    exact_json_loads,
    nonnegative_int,
    text,
)
from ..quality import Capabilities
from ..transport import PublicTransportError, _DISPLAY_POLICY, fetch_public
from .base import (
    DecodeError,
    DecodedEvent,
    DecodeResult,
    TransportRequest,
    parse_metadata_offloop,
    parse_rfc3339_ns,
)
from .coinbase_cde import cde_quote_instrument


def _asset(ticker: str) -> AssetIdentity:
    text(ticker)
    return AssetIdentity(
        canonical_asset_id("coinbase", ticker),
        ticker,
        native_token_id=ticker,
    )


def connection_sequence(
    previous: SequenceInfo | None, incoming: SequenceInfo | None, snapshot: bool
) -> str:
    """Snapshots cannot conceal missing connection frames; controls consume IDs too."""
    if incoming is None or incoming.scope != "connection" or incoming.last is None:
        return "gap"
    try:
        current = int(incoming.last)
        if previous is None:
            return "accept" if current == 0 else "gap"
        if previous.scope != incoming.scope or previous.last is None:
            return "gap"
        old = int(previous.last)
        return "ignore" if current <= old else "accept" if current == old + 1 else "gap"
    except ValueError:
        return "gap"


class CoinbaseReducer(BookReducer):
    # Connection sequence continuity is not evidence of a new L2 observation.
    _heartbeat_is_book_observation = False

    def apply(
        self, events: tuple[EventEnvelope, ...], *, synchronized: bool = True
    ) -> Reduction:
        result = super().apply(events, synchronized=synchronized)
        if (
            result.book is not None
            and result.recovery is None
            and self.synchronized
            and self.quality.source_mode == "ws_delta"
            and not self.quality.coverage.full_depth
        ):
            # WS level2 is a full book. Accepted updates retain this coverage;
            # changing quality must not revalidate the already checked depth.
            self.quality = replace(
                self.quality, coverage=replace(self.quality.coverage, full_depth=True)
            )
            self.book = result.book._with_quality(self.quality)
            return replace(result, book=self.book)
        return result


class CoinbaseAdapter:
    venue = "coinbase"
    api_family = "advanced-trade"
    websocket_url = "wss://advanced-trade-ws.coinbase.com"
    metadata_url = "https://api.coinbase.com/api/v3/brokerage/market/products"
    book_url = "https://api.coinbase.com/api/v3/brokerage/market/product_book"

    def __init__(self, *, include_us_perps: bool = False):
        if type(include_us_perps) is not bool:
            raise ValueError("include_us_perps must be boolean")
        self.include_us_perps = include_us_perps

    async def discover(self) -> MetadataSnapshot:
        display = _DISPLAY_POLICY.get() is not None
        max_products = 4096 if display or self.include_us_perps else None
        max_bytes = (
            8 * 1024 * 1024
            if display or self.include_us_perps
            else MAX_MARKET_DATA_BYTES
        )
        digest = sha256()
        products: list[dict] = []
        seen: set[str] = set()

        families = ("SPOT", "FUTURE") if self.include_us_perps else ("SPOT",)
        for product_type in families:
            cursors: set[str] = set()
            cursor: str | None = None
            offset = 0

            def parse_page(raw: bytes):
                result = self._metadata_page(
                    raw,
                    seen,
                    products,
                    max_products,
                    max_bytes,
                    product_type if self.include_us_perps else None,
                )
                digest.update(len(raw).to_bytes(8, "big"))
                digest.update(raw)
                return result

            for _ in range(100):
                params: dict[str, str | int] = {
                    "product_type": product_type,
                    "limit": 1000,
                }
                params["cursor" if cursor else "offset"] = cursor if cursor else offset
                raw = await fetch_public(
                    TransportRequest("GET", self.metadata_url + "?" + urlencode(params))
                )
                has_next, cursor, count = await parse_metadata_offloop(parse_page, raw)
                offset += count
                if not has_next:
                    break
                if not count:
                    raise ValueError("empty Advanced pagination continuation")
                if max_products is not None and len(products) >= max_products:
                    raise ValueError(
                        f"Advanced product capacity exceeded ({max_products})"
                    )
                if cursor is not None:
                    if cursor in cursors:
                        raise ValueError("repeated Advanced pagination cursor")
                    cursors.add(cursor)
            else:
                raise ValueError("Advanced product pagination limit exceeded")
        return await parse_metadata_offloop(
            self._metadata_snapshot,
            digest.hexdigest(),
            products,
            time.time_ns(),
            display,
        )

    @staticmethod
    def _metadata_page(
        raw: bytes,
        seen: set[str],
        products: list[dict],
        max_products: int | None,
        max_bytes: int,
        product_type: str | None = None,
    ):
        data = exact_json_loads(raw, max_bytes=max_bytes)
        if not isinstance(data, dict):
            raise ValueError("invalid Advanced products")
        if max_products is not None and (
            data.get("success") is False or data.get("error") or data.get("errors")
        ):
            raise PublicTransportError("blocked")
        if not isinstance(data.get("products"), list):
            raise ValueError("invalid Advanced products")
        rows = data["products"]
        if max_products is not None:
            if len(rows) > 1000:
                raise ValueError("Advanced product page capacity exceeded (1000)")
            if len(products) + len(rows) > max_products:
                raise ValueError(f"Advanced product capacity exceeded ({max_products})")
        pagination = data.get("pagination", {})
        if not isinstance(pagination, dict):
            raise ValueError("invalid Advanced pagination")
        has_next = pagination.get("has_next")
        if "has_next" in pagination and type(has_next) is not bool:
            raise ValueError("invalid Advanced pagination continuation")
        has_next = has_next if has_next is not None else len(rows) >= 1000
        cursor = pagination.get("next_cursor") if has_next else None
        if cursor is not None:
            text(cursor)
        page_symbols: set[str] = set()
        accepted = []
        for row in rows:
            if (
                product_type is not None
                and isinstance(row, dict)
                and row.get("product_type") != product_type
            ):
                continue
            if product_type == "FUTURE":
                if not isinstance(row, dict):
                    continue
                try:
                    symbol = text(row["product_id"])
                except (ValueError, KeyError, TypeError):
                    continue
                if symbol in seen or symbol in page_symbols:
                    continue
            else:
                if not isinstance(row, dict):
                    raise ValueError("invalid Advanced product")
                symbol = text(row["product_id"])
                if symbol in seen or symbol in page_symbols:
                    raise ValueError("duplicate Advanced product/pagination loop")
            page_symbols.add(symbol)
            accepted.append(row)
        seen.update(page_symbols)
        products.extend(accepted)
        return has_next, cursor, len(rows)

    def _metadata_snapshot(
        self, digest: str, products: list[dict], now: int, display: bool
    ) -> MetadataSnapshot:
        instruments = []
        for row in products:
            future = row.get("product_type") == "FUTURE" and self.include_us_perps
            if not future and row.get("product_type", "SPOT") != "SPOT":
                continue
            try:
                item = (
                    cde_quote_instrument(row, digest, now, self.metadata_url)
                    if future
                    else self._metadata_instrument(row, digest, now, display)
                )
            except (ValueError, KeyError, TypeError, ArithmeticError):
                if not display and not future:
                    raise
                # One rejected listing cannot erase unrelated native metadata.
                continue
            if item is not None:
                instruments.append(item)
        return MetadataSnapshot(self.metadata_url, now, digest, tuple(instruments))

    def _metadata_instrument(
        self, row: dict, digest: str, now: int, display: bool
    ) -> Instrument:
        symbol = text(row["product_id"])
        base, quote = (
            _asset(row["base_currency_id"]),
            _asset(row["quote_currency_id"]),
        )
        if display:
            if (
                re.fullmatch(r"[A-Z0-9]+-[A-Z0-9]+", symbol, re.ASCII) is None
                or symbol != f"{base.native_token_id}-{quote.native_token_id}"
            ):
                raise ValueError("invalid Advanced native metadata identity")
            for flag in ("is_disabled", "trading_disabled", "cancel_only", "view_only"):
                if flag in row and type(row[flag]) is not bool:
                    raise ValueError("invalid Advanced product availability")
        status = "active" if row.get("status") == "online" else "unknown"
        if (
            row.get("is_disabled")
            or row.get("trading_disabled")
            or row.get("cancel_only")
            or row.get("view_only")
        ):
            status = "suspended"
        elif row.get("status") in ("offline", "delisted"):
            status = "delisted" if row["status"] == "delisted" else "suspended"
        alias = row.get("alias")
        if alias:
            text(alias)
        elif display and alias not in (None, ""):
            raise ValueError("invalid Advanced alias")
        is_alias = bool(alias and alias != symbol)
        if is_alias:
            # Unified USD/USDC aliases are not another executable liquidity pool.
            status = "unavailable"
        return Instrument(
            InstrumentId(f"{self.venue}:{self.api_family}:spot:{symbol}"),
            asset_identity_metadata_version(f"{digest}:{now}", base, quote),
            self.venue,
            self.api_family,
            symbol,
            base,
            quote,
            decimal(row["price_increment"], positive=True),
            decimal(row["base_increment"], positive=True),
            native_asset_id=symbol,
            constraints=OrderConstraints(
                min_base=decimal(row["base_min_size"], nonnegative=True),
                max_base=decimal(row["base_max_size"], nonnegative=True),
                min_notional=decimal(row["quote_min_size"], nonnegative=True),
                max_notional=decimal(row["quote_max_size"], nonnegative=True),
                min_notional_currency=quote.asset_id,
            ),
            status=status,
            data_access="unsupported" if is_alias else "unknown",
            execution_access="unknown",
            metadata_asof_wall_ns=now,
            metadata_source=self.metadata_url,
        )

    def _validate(self, instrument: Instrument, key: SubscriptionKey) -> None:
        if (instrument.venue, instrument.api_family, instrument.market_type) != (
            self.venue,
            self.api_family,
            "spot",
        ):
            raise ValueError("unsupported Coinbase instrument")
        if instrument.data_access == "unsupported":
            raise ValueError(
                "unsupported Coinbase product (including unified-book aliases)"
            )
        if key != SubscriptionKey.for_instrument(
            instrument, channel=key.channel
        ) or key.channel not in ("book", "trades"):
            raise ValueError(
                "Advanced feeds require unaggregated full-depth subscriptions"
            )

    def capabilities(
        self, instrument: Instrument, key: SubscriptionKey
    ) -> Capabilities:
        self._validate(instrument, key)
        return Capabilities(
            snapshot=key.channel == "book",
            deltas=key.channel == "book",
            trades=key.channel == "trades",
            sequence_scope="connection",
            exact_event_flow=key.channel == "book",
        )

    def ws_endpoint(self, instrument: Instrument, key: SubscriptionKey) -> str:
        self._validate(instrument, key)
        return self.websocket_url

    def subscription_requests(
        self, instrument: Instrument, key: SubscriptionKey
    ) -> tuple[TransportRequest, ...]:
        self._validate(instrument, key)
        channels = (
            ("level2", "heartbeats")
            if key.channel == "book"
            else ("market_trades", "heartbeats")
        )
        return tuple(
            TransportRequest(
                "WS",
                self.websocket_url,
                json.dumps(
                    {
                        "type": "subscribe",
                        "channel": channel,
                        "product_ids": [instrument.native_symbol],
                    },
                    separators=(",", ":"),
                ).encode(),
            )
            for channel in channels
        )

    def snapshot_request(
        self, instrument: Instrument, key: SubscriptionKey
    ) -> TransportRequest | None:
        self._validate(instrument, key)
        if key.channel != "book":
            return None
        # Fallback only: no Advanced REST sequence can bridge this to the WS stream.
        return TransportRequest(
            "GET",
            self.book_url
            + "?"
            + urlencode({"product_id": instrument.native_symbol, "limit": 1000}),
        )

    def new_reducer(self, instrument: Instrument, key: SubscriptionKey) -> BookReducer:
        return CoinbaseReducer(
            instrument,
            key,
            capabilities=self.capabilities(instrument, key),
            sequence_validator=connection_sequence,
            max_levels=100_000,
            strategy_id="coinbase-advanced-connection-v1",
            adapter_revision="coinbase-v1",
        )

    def decode(
        self, frame: RawFrame, instrument: Instrument, key: SubscriptionKey
    ) -> DecodeResult:
        try:
            self._validate(instrument, key)
            data = exact_json_loads(frame.payload)
            if not isinstance(data, dict):
                raise ValueError("expected Advanced object")
            if frame.transport.lower() in ("rest", "http", "https"):
                book = data["pricebook"]
                if (
                    key.channel != "book"
                    or book["product_id"] != instrument.native_symbol
                ):
                    raise ValueError("wrong_symbol")
                changes = tuple(
                    LevelChange(side, decimal(row["price"]), decimal(row["size"]))
                    for side, field in (("bid", "bids"), ("ask", "asks"))
                    for row in book[field]
                )
                stamp = parse_rfc3339_ns(book.get("time"))
                return DecodeResult(
                    (
                        DecodedEvent(
                            BookUpdate("snapshot", changes),
                            exchange_event_wall_ns=stamp,
                            exchange_time_kind="book" if stamp is not None else None,
                        ),
                    )
                )
            if data.get("type") == "error":
                return DecodeResult(
                    controls=(
                        Control(
                            "rejection",
                            "subscription_rejected",
                            str(data.get("message", ""))[:4096],
                        ),
                    )
                )
            sequence = SequenceInfo(
                "connection", last=str(nonnegative_int(data["sequence_num"]))
            )
            channel = data["channel"]
            if (
                channel in ("l2_data", "level2")
                and key.channel != "book"
                or channel == "market_trades"
                and key.channel != "trades"
            ):
                raise ValueError("wrong_channel")
            stamp = parse_rfc3339_ns(data.get("timestamp"))
            events = []
            for event in data["events"]:
                if channel in ("l2_data", "level2"):
                    if (
                        key.channel != "book"
                        or event["product_id"] != instrument.native_symbol
                    ):
                        raise ValueError("wrong_symbol")
                    kind = {"snapshot": "snapshot", "update": "delta"}[event["type"]]
                    changes = tuple(
                        LevelChange(
                            {"bid": "bid", "offer": "ask"}[row["side"]],
                            decimal(row["price_level"]),
                            decimal(row["new_quantity"]),
                            exchange_event_wall_ns=parse_rfc3339_ns(
                                row.get("event_time")
                            ),
                        )
                        for row in event["updates"]
                    )
                    events.append(
                        DecodedEvent(
                            BookUpdate(kind, changes),
                            sequence,
                            exchange_event_wall_ns=stamp,
                            exchange_time_kind="message" if stamp is not None else None,
                        )
                    )
                elif channel == "market_trades":
                    history = {"snapshot": True, "update": False}[event["type"]]
                    for row in event["trades"]:
                        if row["product_id"] != instrument.native_symbol:
                            raise ValueError("wrong_symbol")
                        trade_id = text(row["trade_id"])
                        side = row.get("side")
                        taker = {"BUY": "sell", "SELL": "buy"}.get(side, "unknown")
                        trade_time = parse_rfc3339_ns(row.get("time"))
                        price = decimal(row["price"], positive=True)
                        quantity = decimal(row["size"], positive=True)
                        instrument.validate_price(price)
                        instrument.validate_quantity(quantity)
                        events.append(
                            DecodedEvent(
                                Trade(
                                    trade_id,
                                    f"{instrument.instrument_id}:trade:{trade_id}",
                                    price,
                                    quantity,
                                    taker_side=taker,
                                    side_provenance="coinbase_maker_side_inverted"
                                    if taker != "unknown"
                                    else "unknown",
                                    is_subscription_history=history,
                                ),
                                sequence,
                                exchange_event_wall_ns=trade_time,
                                exchange_time_kind="trade"
                                if trade_time is not None
                                else None,
                            )
                        )
                elif channel == "subscriptions":
                    for subscription_channel, symbols in event["subscriptions"].items():
                        expected_symbol = (
                            "heartbeats"
                            if subscription_channel == "heartbeats"
                            else instrument.native_symbol
                        )
                        if not isinstance(symbols, list) or any(
                            symbol != expected_symbol for symbol in symbols
                        ):
                            raise ValueError("wrong_symbol")
                    events.append(DecodedEvent(Control("ack"), sequence))
                elif channel == "heartbeats":
                    events.append(
                        DecodedEvent(
                            Control("heartbeat"),
                            sequence,
                            exchange_event_wall_ns=stamp,
                            exchange_time_kind="message" if stamp is not None else None,
                        )
                    )
                else:
                    raise ValueError("unsupported Advanced channel")
            if not events:
                # Even a valid empty trade batch consumes one connection sequence number.
                if channel not in ("market_trades", "subscriptions", "heartbeats"):
                    raise ValueError("empty Advanced book message")
                events.append(DecodedEvent(Control("heartbeat"), sequence))
            return DecodeResult(tuple(events))
        except (
            ValueError,
            TypeError,
            KeyError,
            ArithmeticError,
            AttributeError,
        ) as exc:
            return DecodeResult(
                error=DecodeError(
                    "invalid_coinbase_message", frame.payload_sha256, str(exc)[:4096]
                )
            )
