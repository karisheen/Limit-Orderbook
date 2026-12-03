"""Offline adapters for admitted archive rows and public Binance/Bybit payloads.

These functions only interpret supplied data. Sensor arrivals remain arrival-only;
exchange T/E and file order are never promoted to owner delivery evidence.
"""

from typing import Mapping

from .flow import Amounts, FlowBin, Member, Observation, Side, exact


_TIME_UNITS = {"ns": 1, "us": 1000, "ms": 1_000_000, "s": 1_000_000_000}


def _integer(value, name):
    if type(value) is int:
        result = value
    elif isinstance(value, str) and value.isascii() and value.isdigit():
        result = int(value)
    else:
        raise ValueError(name + " must be an unsigned integer")
    if result < 0:
        raise ValueError(name + " must be an unsigned integer")
    return result


def _time(value, unit):
    if unit not in _TIME_UNITS:
        raise ValueError("explicit supported timestamp unit required")
    return _integer(value, "timestamp") * _TIME_UNITS[unit]


def _boolean(value, name):
    if value is not None and type(value) is not bool:
        raise ValueError(name + " must be a JSON boolean or absent/null")
    return value


def _maker(value):
    maker = _boolean(value, "buyer maker")
    return "unknown" if maker is None else "sell" if maker else "buy"


def _number(value, name):
    result = exact(value)
    if result < 0:
        raise ValueError(name + " must be nonnegative")
    return result


def _rpi_quantity(member, row, quantity, *, aggregate):
    # Validate present flags even for the all-market population. Strings such as
    # "false" cannot silently become truthy booleans or normal-only membership.
    flag = _boolean(row.get("isRPITrade"), "isRPITrade")
    normal = row.get("nq")
    if normal is not None:
        normal = _number(normal, "normal quantity")
        if normal > quantity:
            raise ValueError("normal quantity exceeds all-market quantity")
    if member.rpi_policy == "all":
        return quantity, None
    if aggregate:
        if normal is None:
            return quantity, "unknown_rpi_decomposition"
        return (normal if member.rpi_policy == "normal" else quantity - normal), None
    if flag is None:
        return quantity, "unknown_rpi_classification"
    included = (not flag) if member.rpi_policy == "normal" else flag
    return quantity, None if included else "excluded_rpi_population"


def binance_sensor_trade(
    member: Member,
    payload: Mapping,
    *,
    known_ns: int,
    receive_ns: int,
    clock: str,
    provenance: str,
    timestamp_unit: str = "ms",
) -> Observation:
    """Map a raw/aggregate public WS or REST-schema observation.

    Combined-stream envelopes are accepted; local arrival evidence is mandatory
    and supplied separately. No receive/known timestamp is derived from T or E.
    """
    if member.venue != "binance" or member.family not in ("spot", "um"):
        raise ValueError("Binance spot/UM member required")
    if member.representation not in ("trades", "aggTrades"):
        raise ValueError("trade sensor cannot populate kline representation")
    row = payload.get("data", payload)
    if not isinstance(row, Mapping):
        raise ValueError("single public Binance trade object required")
    if "s" in row and row["s"] != member.instrument:
        raise ValueError("sensor instrument differs from frozen member")
    aggregate = member.representation == "aggTrades"
    expected_event = "aggTrade" if aggregate else "trade"
    if "e" in row and row["e"] != expected_event:
        raise ValueError("sensor event does not match canonical representation")
    quantity = _number(row.get("q", row.get("qty")), "quantity")
    price = exact(row.get("p", row.get("price")))
    quantity, excluded = _rpi_quantity(member, row, quantity, aggregate=aggregate)
    product = row.get("st")
    if product is not None:
        if type(product) is not int:
            raise ValueError("product type must be an integer")
        if product != 1:
            excluded = "excluded_or_unknown_product_type"
    identity = row.get("a") if aggregate else row.get("t", row.get("id"))
    first = row.get("f") if aggregate else None
    last = row.get("l") if aggregate else None
    if aggregate and (first is None or last is None):
        raise ValueError("aggregate component bounds required")
    return Observation(
        member.id,
        str(_integer(identity, "trade ID")),
        _time(row.get("T", row.get("time")), timestamp_unit),
        known_ns,
        quantity,
        price,
        _maker(row.get("m", row.get("isBuyerMaker"))),
        provenance,
        "arrival_only",
        receive_ns,
        clock,
        str(_integer(first, "first ID")) if first is not None else None,
        str(_integer(last, "last ID")) if last is not None else None,
        excluded,
    )


def bybit_sensor_trades(
    member: Member,
    payload: Mapping,
    *,
    known_ns: int,
    receive_ns: int,
    clock: str,
    provenance: str,
    max_rows: int = 1024,
) -> tuple[Observation, ...]:
    """Map Bybit V5 publicTrade (T ms, S aggressor, v size, p price).

    RPI and block flags are explicit populations, not inferred from side. Public
    all-market totals can include block prints; block-only data cannot masquerade
    as regular publicTrade because the topic/schema are checked.
    """
    if member.venue != "bybit" or member.family not in ("spot", "linear", "inverse"):
        raise ValueError("Bybit public crypto member required")
    if member.representation != "trades":
        raise ValueError("Bybit publicTrade uses the raw trade representation")
    if payload.get("topic") != "publicTrade." + member.instrument:
        raise ValueError("publicTrade topic must match the frozen member")
    data = payload.get("data")
    if (
        type(max_rows) is not int
        or max_rows <= 0
        or not isinstance(data, (list, tuple))
        or len(data) > max_rows
    ):
        raise ValueError("invalid or oversized publicTrade batch")
    result = []
    for row in data:
        if not isinstance(row, Mapping) or row.get("s") != member.instrument:
            raise ValueError("publicTrade instrument mismatch")
        raw_side = row.get("S")
        side: Side = (
            "buy" if raw_side == "Buy" else "sell" if raw_side == "Sell" else "unknown"
        )
        rpi = _boolean(row.get("RPI"), "RPI")
        _boolean(row.get("BT"), "BT")
        excluded = None
        if member.rpi_policy != "all":
            if rpi is None:
                excluded = "unknown_rpi_classification"
            elif (member.rpi_policy == "normal" and rpi) or (
                member.rpi_policy == "rpi" and not rpi
            ):
                excluded = "excluded_rpi_population"
        identity = row.get("i")
        if not isinstance(identity, str) or not identity:
            raise ValueError("Bybit trade identity required")
        price = row.get("p")
        if price is None:
            raise ValueError("an exact number, not float/bool, is required")
        result.append(
            Observation(
                member.id,
                identity,
                _time(row.get("T"), "ms"),
                known_ns,
                _number(row.get("v"), "size"),
                exact(price),
                side,
                provenance,
                "arrival_only",
                receive_ns,
                clock,
                excluded_reason=excluded,
            )
        )
    return tuple(result)


def archive_trade(
    member: Member, row: Mapping, *, known_ns: int, provenance: str
) -> Observation:
    """Map the physical archive contract without inventing receipt clocks."""
    if member.venue != "binance" or member.family not in ("spot", "um"):
        raise ValueError("Binance archive member required")
    if member.representation not in ("trades", "aggTrades"):
        raise ValueError("kline rows require archive_kline_bin")
    aggregate = member.representation == "aggTrades"
    quantity = _number(row.get("quantity"), "quantity")
    quantity, excluded = _rpi_quantity(member, row, quantity, aggregate=aggregate)
    first = row.get("first_id") if aggregate else None
    last = row.get("last_id") if aggregate else None
    if aggregate and (first is None or last is None):
        raise ValueError("archive aggregate component bounds required")
    price = row.get("price")
    if price is None:
        raise ValueError("an exact number, not float/bool, is required")
    return Observation(
        member.id,
        str(_integer(row.get("id"), "trade ID")),
        _integer(row.get("event_ns"), "event_ns"),
        known_ns,
        quantity,
        exact(price),
        _maker(row.get("buyer_maker")),
        provenance,
        "archive_event_order",
        first_id=str(_integer(first, "first ID")) if first is not None else None,
        last_id=str(_integer(last, "last ID")) if last is not None else None,
        excluded_reason=excluded,
    )


def archive_kline_bin(
    member: Member, row: Mapping, *, known_ns: int, provenance: str
) -> FlowBin:
    """Use supplied 1m taker-buy/total volume, never OHLC prices as fill prices."""
    if (
        member.venue != "binance"
        or member.representation != "1m"
        or member.valuation != "base"
    ):
        raise ValueError("base-volume Binance 1m member required")
    if member.rpi_policy != "all":
        raise ValueError("archive klines do not resolve RPI populations")
    start = _integer(row.get("event_ns"), "event_ns")
    minute = 60_000_000_000
    if start % minute:
        raise ValueError("kline open must be minute aligned")
    total = _number(row.get("volume"), "volume")
    buy = _number(row.get("buy_volume"), "buy volume")
    if buy > total:
        raise ValueError("buy volume exceeds total")
    native = Amounts(buy, total - buy)
    base = native.scale(member.multiplier)
    quote = None
    if "quote_volume" in row or "buy_quote_volume" in row:
        gross_quote = _number(row.get("quote_volume"), "quote volume")
        buy_quote = _number(row.get("buy_quote_volume"), "buy quote volume")
        if buy_quote > gross_quote:
            raise ValueError("buy quote volume exceeds quote total")
        quote = Amounts(buy_quote, gross_quote - buy_quote)
    return FlowBin(
        member.id, start, start + minute, known_ns, native, base, quote, (provenance,)
    )


def archive_sql_bin(
    member: Member,
    row: Mapping,
    *,
    known_ns: int,
    provenance: tuple[str, ...],
) -> FlowBin:
    """Adapt exact, pre-aggregated physical SQL without scanning trade receipts.

    Required aliases: start_ns,end_ns,native_buy,native_sell,native_unknown.
    Optional triplets: base_{buy,sell,unknown}, quote_{buy,sell,unknown}.
    SQL must aggregate exact decimal/integer quantities, never DOUBLE. For a
    base-size member missing base sums are derived using the verified multiplier.
    Inverse base requires exact rational sums from upstream, not rounded division.
    """

    def triplet(prefix, required=False):
        names = tuple(prefix + "_" + side for side in ("buy", "sell", "unknown"))
        if not required and not any(name in row for name in names):
            return None
        if any(row.get(name) is None for name in names):
            raise ValueError("incomplete SQL B/S/U triplet: " + prefix)
        return Amounts(*(exact(row[name]) for name in names))

    native = triplet("native", required=True)
    base = triplet("base")
    quote = triplet("quote")
    if member.valuation in ("base", "linear"):
        derived = native.scale(member.multiplier)
        if base is not None and base != derived:
            raise ValueError("SQL base sums contradict native units")
        base = derived
    elif member.valuation == "inverse":
        derived = native.scale(member.multiplier)
        if quote is not None and quote != derived:
            raise ValueError("SQL quote sums contradict inverse contract units")
        quote = derived
    else:
        base = quote = None
    return FlowBin(
        member.id,
        _integer(row.get("start_ns"), "start_ns"),
        _integer(row.get("end_ns"), "end_ns"),
        known_ns,
        native,
        base,
        quote,
        provenance,
    )
