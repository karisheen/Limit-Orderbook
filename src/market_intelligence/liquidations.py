"""Offline source-native liquidation observations, never a market-wide total.

Inputs are already authorized deliveries. This module performs no acquisition or
rights checks and its public projections deliberately omit account identifiers.
"""

from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import json
from typing import Literal, Mapping, Sequence


Exact = Fraction | int | str
Side = Literal["long", "short", "unknown"]


def exact(value: Exact) -> Fraction:
    """Accept exact decimal/rational inputs; binary floats are never admissible."""
    if isinstance(value, bool) or not isinstance(value, (str, int, Fraction)):
        raise ValueError("an exact string, integer or Fraction is required")
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError("invalid exact number") from exc


def _decode_exact(value: object) -> Fraction:
    if not isinstance(value, (str, int, Fraction)):
        raise ValueError("an exact string, integer or Fraction is required")
    return exact(value)


def _nonnegative(value: object) -> Fraction:
    result = _decode_exact(value)
    if result < 0:
        raise ValueError("quantity must be nonnegative")
    return result


def _ns(value: object) -> int:
    result = _decode_exact(value)
    if result.denominator != 1 or result < 0:
        raise ValueError("source milliseconds must be nonnegative integers")
    return int(result) * 1_000_000


def _fingerprint(payload: Mapping[str, object]) -> str:
    def reject_float(value: object) -> None:
        if isinstance(value, float):
            raise ValueError("native payload must preserve exact numbers")
        if isinstance(value, dict):
            for child in value.values():
                reject_float(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                reject_float(child)

    reject_float(payload)
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return sha256(encoded.encode()).hexdigest()


@dataclass(frozen=True)
class Instrument:
    venue: str
    symbol: str
    base: str
    quote: str
    economics: Literal["linear", "inverse"] = "linear"
    quantity_unit: Literal["base", "contracts"] = "base"

    def __post_init__(self) -> None:
        if not all((self.venue, self.symbol, self.base, self.quote)):
            raise ValueError("instrument identity and currencies are required")
        if self.economics not in ("linear", "inverse") or self.quantity_unit not in (
            "base",
            "contracts",
        ):
            raise ValueError("unsupported instrument metadata")

    @property
    def linear_base(self) -> bool:
        return self.economics == "linear" and self.quantity_unit == "base"

    def projection(self) -> dict:
        return {
            "venue": self.venue,
            "symbol": self.symbol,
            "base": self.base,
            "quote": self.quote,
            "economics": self.economics,
            "quantity_unit": self.quantity_unit,
        }


@dataclass(frozen=True)
class Delivery:
    session: str
    sequence: int
    received_ns: int
    known_ns: int
    schema_version: str
    provenance: str

    def __post_init__(self) -> None:
        if not self.session or not self.schema_version or not self.provenance:
            raise ValueError("delivery provenance is required")
        if (
            any(
                type(v) is not int or v < 0
                for v in (self.sequence, self.received_ns, self.known_ns)
            )
            or self.known_ns < self.received_ns
        ):
            raise ValueError("invalid local delivery clocks or sequence")


@dataclass(frozen=True)
class BinanceSelector:
    documented: Literal["latest", "largest"]
    document_version: str
    effective: Literal["unknown", "latest", "largest"] = "unknown"
    effective_evidence: str | None = None

    def __post_init__(self) -> None:
        if self.documented not in ("latest", "largest") or not self.document_version:
            raise ValueError("explicit documented selector era is required")
        if self.effective not in ("unknown", "latest", "largest"):
            raise ValueError("invalid effective selector")
        if self.effective != "unknown" and not self.effective_evidence:
            raise ValueError(
                "documentation dates alone do not establish backend selection"
            )


@dataclass(frozen=True)
class Observation:
    instrument: Instrument
    source: str
    delivery: Delivery
    index: int
    payload_hash: str
    event_ns: int
    trade_ns: int
    native_side: str
    side_semantics: str
    liquidated_side: Side
    quantities: tuple[tuple[str, Fraction], ...]
    prices: tuple[tuple[str, Fraction], ...]
    native_fields: tuple[tuple[str, str], ...]
    publication: str
    selector: BinanceSelector | None = None
    economic_identity: tuple[str, ...] | None = None
    scope: str | None = None
    attribution: str = "source_semantics"

    def projection(self) -> dict:
        quantities = dict(self.quantities)
        prices = dict(self.prices)
        valuations = {}
        if self.instrument.linear_base:
            # These are per-report valuations, deliberately not additive executions.
            for name, quantity, price in (
                ("requested_order", "original", "order"),
                ("reported_accumulated", "accumulated", "average_execution"),
                ("bankruptcy_price", "executed", "bankruptcy"),
                ("fill_price", "fill", "execution"),
            ):
                if quantity in quantities and price in prices:
                    valuations[name] = str(quantities[quantity] * prices[price])
        return {
            "lane": "native_observation",
            "source": self.source,
            "instrument": self.instrument.projection(),
            "observation_id": [
                self.delivery.session,
                str(self.delivery.sequence),
                str(self.index),
            ],
            "payload_sha256": self.payload_hash,
            "event_ns": str(self.event_ns),
            "trade_ns": str(self.trade_ns),
            "received_ns": str(self.delivery.received_ns),
            "known_ns": str(self.delivery.known_ns),
            "schema_version": self.delivery.schema_version,
            "provenance": self.delivery.provenance,
            "native_side": self.native_side,
            "side_semantics": self.side_semantics,
            "liquidated_side": self.liquidated_side,
            "quantities": {key: str(value) for key, value in self.quantities},
            "prices": {key: str(value) for key, value in self.prices},
            "price_unit": f"{self.instrument.quote}/{self.instrument.base}",
            "reported_price_valuations": valuations,
            "valuation_unit": self.instrument.quote,
            "native_fields": dict(self.native_fields),
            "publication": self.publication,
            "economic_identity": "scoped_fill"
            if self.economic_identity
            else "unavailable",
            "scope": self.scope,
            "attribution": self.attribution,
            "selector": None
            if self.selector is None
            else {
                "documented": self.selector.documented,
                "document_version": self.selector.document_version,
                "effective": self.selector.effective,
                "effective_evidence": self.selector.effective_evidence,
                "window_ms": "1000",
                "largest_metric": "unspecified",
            },
            "additive_market_volume": False,
        }


def _native_object(value: object) -> Mapping[str, object]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError("native payload object must have string keys")
    return value


def _check_instrument(instrument: Instrument, venue: str, symbol: object) -> None:
    if instrument.venue != venue or instrument.symbol != symbol:
        raise ValueError("payload does not match declared venue/instrument")


def binance_force_order(
    payload: Mapping[str, object],
    *,
    instrument: Instrument,
    delivery: Delivery,
    selector: BinanceSelector,
) -> Observation:
    """One selected forceOrder report; q/l/z and p/ap are never conflated."""
    order_value = payload.get("o")
    if payload.get("e") != "forceOrder" or not isinstance(order_value, dict):
        raise ValueError("expected a native forceOrder payload")
    order = _native_object(order_value)
    _check_instrument(instrument, "binance", order["s"])
    side = order["S"]
    if not isinstance(side, str) or side not in ("BUY", "SELL"):
        raise ValueError("invalid forced order side")
    if "st" in order:
        subtype = str(order["st"])
        if subtype not in ("1", "2") or (subtype == "1") != (
            instrument.economics == "linear"
        ):
            raise ValueError(
                "merged-stream subtype conflicts with instrument economics"
            )
    quantities = tuple(
        (role, _nonnegative(order[key]))
        for role, key in (("original", "q"), ("last", "l"), ("accumulated", "z"))
    )
    q, last, accumulated = (value for _, value in quantities)
    if last > accumulated or accumulated > q:
        raise ValueError("inconsistent within-order reported quantities")
    prices = tuple(
        (role, _nonnegative(order[key]))
        for role, key in (("order", "p"), ("average_execution", "ap"))
    )
    native = tuple(
        (key, str(order[key]))
        for key in ("q", "l", "z", "p", "ap", "X", "o", "f", "st", "ps")
        if key in order
    )
    return Observation(
        instrument,
        "binance.forceOrder",
        delivery,
        0,
        _fingerprint(payload),
        _ns(payload["E"]),
        _ns(order["T"]),
        side,
        "closing_order",
        "long" if side == "SELL" else "short",
        quantities,
        prices,
        native,
        "selected_order_snapshot_not_execution_tape",
        selector,
    )


def bybit_all_liquidation(
    payload: Mapping[str, object],
    *,
    instrument: Instrument,
    delivery: Delivery,
) -> tuple[Observation, ...]:
    """Keep every batch item, including identical items without economic IDs."""
    _check_instrument(instrument, "bybit", instrument.symbol)
    if payload.get("topic") != f"allLiquidation.{instrument.symbol}":
        raise ValueError(
            "expected allLiquidation; the deprecated feed is a different era"
        )
    data = payload.get("data")
    if not isinstance(data, list):
        raise ValueError("allLiquidation data must be an array")
    digest = _fingerprint(payload)
    result = []
    for index, item_value in enumerate(data):
        item = _native_object(item_value)
        _check_instrument(instrument, "bybit", item["s"])
        side = item["S"]
        if not isinstance(side, str) or side not in ("Buy", "Sell"):
            raise ValueError("invalid liquidated position side")
        result.append(
            Observation(
                instrument,
                "bybit.allLiquidation",
                delivery,
                index,
                digest,
                _ns(payload["ts"]),
                _ns(item["T"]),
                side,
                "position",
                "long" if side == "Buy" else "short",
                (("executed", _nonnegative(item["v"])),),
                (("bankruptcy", _nonnegative(item["p"])),),
                tuple((key, str(item[key])) for key in ("v", "p")),
                "source_promises_all_not_verified_delivery_completeness",
            )
        )
    return tuple(result)


@dataclass(frozen=True)
class FillScope:
    """Authorized bounded account population; label must be safe for publication."""

    label: str
    accounts: frozenset[str]
    start_ns: int
    end_ns: int
    max_records: int
    aggregate_by_time: bool = False

    def __post_init__(self) -> None:
        if any(
            type(value) is not int
            for value in (self.start_ns, self.end_ns, self.max_records)
        ):
            raise ValueError("scope bounds and record limit must be integers")
        if (
            not self.label
            or not self.accounts
            or self.start_ns < 0
            or self.end_ns <= self.start_ns
        ):
            raise ValueError("a nonempty bounded account scope is required")
        if self.max_records <= 0 or self.aggregate_by_time:
            raise ValueError("only bounded, nonaggregated native fills are supported")


def hyperliquid_fills(
    fills: Sequence[tuple[str, Mapping[str, object]]],
    *,
    instrument: Instrument,
    delivery: Delivery,
    scope: FillScope,
) -> tuple[Observation, ...]:
    """Dedup scoped fill identities, not global trades or paired-account turnover.

    Owner keys are private inputs. Only explicit liquidation objects are retained;
    signed starting position is usable only when that owner is the named victim.
    """
    if len(fills) > scope.max_records or instrument.venue != "hyperliquid":
        raise ValueError("fill scope or venue exceeded")
    result = []
    seen: dict[tuple[str, str, str, str, str], str] = {}
    for index, (owner, fill) in enumerate(fills):
        if owner not in scope.accounts:
            raise ValueError("fill owner outside declared scope")
        _check_instrument(instrument, "hyperliquid", fill["coin"])
        timestamp = _ns(fill["time"])
        if not scope.start_ns <= timestamp < scope.end_ns:
            raise ValueError("fill time outside declared scope")
        digest = _fingerprint(fill)
        identity = (
            owner,
            str(timestamp),
            instrument.symbol,
            str(fill["tid"]),
            str(fill["oid"]),
        )
        if identity in seen:
            if seen[identity] != digest:
                raise ValueError("conflicting scoped fill identity")
            continue
        seen[identity] = digest
        liquidation_value = fill.get("liquidation")
        if liquidation_value is None:
            continue
        liquidation = _native_object(liquidation_value)
        method = liquidation.get("method")
        if not isinstance(method, str) or method not in ("market", "backstop"):
            raise ValueError("invalid liquidation attribution object")
        side = fill["side"]
        if not isinstance(side, str) or side not in ("A", "B"):
            raise ValueError("invalid native fill side")
        size = _nonnegative(fill["sz"])
        start = _decode_exact(fill["startPosition"])
        victim: Side = "unknown"
        reason = "liquidated_owner_not_established"
        if liquidation.get("liquidatedUser") == owner:
            if (
                size > 0
                and size <= abs(start)
                and ((start > 0 and side == "A") or (start < 0 and side == "B"))
            ):
                victim = "long" if start > 0 else "short"
                reason = "explicit_owner_and_reducing_signed_position"
            else:
                reason = "owner_not_unambiguously_reduced"
        prices = [("execution", _nonnegative(fill["px"]))]
        if liquidation.get("markPx") is not None:
            prices.append(("liquidation_mark", _nonnegative(liquidation["markPx"])))
        result.append(
            Observation(
                instrument,
                "hyperliquid.userFills",
                delivery,
                index,
                digest,
                timestamp,
                timestamp,
                side,
                "fill_owner_transaction",
                victim,
                (("fill", size),),
                tuple(prices),
                (("method", method),),
                "bounded_account_fills_not_marketwide",
                economic_identity=identity,
                scope=scope.label,
                attribution=reason,
            )
        )
    return tuple(result)


def observation_snapshot(
    observations: Sequence[Observation],
    *,
    cutoff_ns: int,
) -> dict:
    """A readable nonadditive tape, retaining multiplicity and repeat warnings."""
    rows = []
    deliveries: dict[tuple[str, str], set[tuple[str, int]]] = {}
    identities = set()
    economic_seen: dict[tuple[str, str | None, tuple[str, ...]], Observation] = {}
    if type(cutoff_ns) is not int or cutoff_ns < 0:
        raise ValueError("cutoff must be nonnegative integer nanoseconds")
    for observation in observations:
        if observation.delivery.known_ns > cutoff_ns:
            continue
        observation_id = (
            observation.source,
            observation.delivery.session,
            observation.delivery.sequence,
            observation.index,
        )
        if observation_id in identities:
            raise ValueError("same delivery observation supplied twice")
        identities.add(observation_id)
        if observation.economic_identity is not None:
            economic_key = (
                observation.source,
                observation.scope,
                observation.economic_identity,
            )
            prior = economic_seen.get(economic_key)
            if prior is not None:
                if (
                    prior.payload_hash != observation.payload_hash
                    or prior.instrument != observation.instrument
                ):
                    raise ValueError(
                        "conflicting scoped fill identity across deliveries"
                    )
                continue
            economic_seen[economic_key] = observation
        key = (observation.source, observation.payload_hash)
        delivery_id = (observation.delivery.session, observation.delivery.sequence)
        previous = deliveries.setdefault(key, set())
        row = observation.projection()
        row["suspected_transport_repeat"] = any(
            item != delivery_id for item in previous
        )
        previous.add(delivery_id)
        rows.append(row)
    return {
        "lane": "native_observation",
        "cutoff_ns": str(cutoff_ns),
        "status": "reported_observations" if rows else "no_published_observations",
        "rows": rows,
        "marketwide_quantity": None,
        "assumptions": [
            "No publication is not proof of zero executions.",
            "No summing cumulative order reports or bankruptcy valuations.",
            "Identical payloads without stable economic IDs retain multiplicity.",
        ],
    }


def observation_bins(
    observations: Sequence[Observation],
    *,
    cutoff_ns: int,
    price_role: str,
    price_origin: Exact,
    price_width: Exact,
    price_count: int,
    time_origin_ns: int,
    time_step_ns: int,
) -> dict:
    """Price×source-trade-time bins of reports, never liquidation-amount bars."""
    origin, width = exact(price_origin), exact(price_width)
    if any(
        type(value) is not int for value in (price_count, time_origin_ns, time_step_ns)
    ):
        raise ValueError("grid counts and nanosecond times must be integers")
    if (
        origin < 0
        or width <= 0
        or price_count <= 0
        or time_origin_ns < 0
        or time_step_ns <= 0
    ):
        raise ValueError("nonnegative origins and positive grid dimensions required")
    tape = observation_snapshot(observations, cutoff_ns=cutoff_ns)
    bins: dict[tuple[str, str, str, int, int], list[dict]] = {}
    unlocated = []
    for row in tape["rows"]:
        price = row["prices"].get(price_role)
        if price is None:
            unlocated.append({"reason": "missing_price_role", "observation": row})
            continue
        p = (exact(price) - origin) // width
        if p < 0 or p >= price_count:
            unlocated.append({"reason": "out_of_grid", "observation": row})
            continue
        t = (int(row["trade_ns"]) - time_origin_ns) // time_step_ns
        instrument = row["instrument"]
        key = (row["source"], instrument["symbol"], row["liquidated_side"], t, p)
        bins.setdefault(key, []).append(row)
    return {
        "lane": "native_observation",
        "status": tape["status"],
        "cutoff_ns": str(cutoff_ns),
        "price_role": price_role,
        "bins": [
            {
                "source": source,
                "symbol": symbol,
                "side": side,
                "start_ns": str(time_origin_ns + t * time_step_ns),
                "end_ns": str(time_origin_ns + (t + 1) * time_step_ns),
                "price_low": str(origin + p * width),
                "price_high": str(origin + (p + 1) * width),
                "report_count": str(len(rows)),
                "observations": rows,
            }
            for (source, symbol, side, t, p), rows in sorted(bins.items())
        ],
        "unlocated": unlocated,
        "marketwide_quantity": None,
        "assumptions": tape["assumptions"],
    }
