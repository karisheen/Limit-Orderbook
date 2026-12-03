"""Observed public prints, never reconstructed native delivery or archive flow."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from fractions import Fraction

from .evidence import read_records
from .flow import (
    Coverage,
    Member,
    Membership,
    compute_native_rows,
    project_rows,
    public_value,
)
from .flow_adapters import binance_sensor_trade, bybit_sensor_trades
from .view_model import lane, row


_STEPS = {"minute": 60, "hour": 3600, "day": 86400, "week": 604800}
_COLUMNS = (
    "scope",
    "start_ns",
    "end_ns",
    "observed_net_BTC",
    "full_net_BTC",
    "CVD_BTC",
    "divergence",
    "observed_net_USDT",
    "expected_members",
    "observed_members",
    "segment",
    "anchor_ns",
    "clock",
    "start_utc",
    "end_utc",
)
_SOURCE = "Binance and Bybit public prints; exchange-event bins; arrival-only evidence"


def _members():
    return tuple(
        Member(
            f"{venue}-{leg}",
            f"{venue}_sensor",
            venue,
            ("spot" if leg == "spot" else "um" if venue == "binance" else "linear"),
            "BTCUSDT",
            leg,
            "aggTrades" if venue == "binance" else "trades",
            "BTC",
            "USDT",
            "BTC",
            "base" if leg == "spot" else "linear",
            Fraction(1),
            0,
            2**63 - 1,
            0,
            "fixed-btcusdt-public-flow-v1",
        )
        for venue in ("binance", "bybit")
        for leg in ("spot", "perp")
    )


def _empty(request, reason):
    return lane(
        "flow",
        "Observed signed flow",
        status="unavailable",
        source=_SOURCE,
        unit="BTC; USDT separately; dimensionless divergence",
        formula="B-S; segmented sum(B-S); spot imbalance minus perp imbalance",
        coverage="Fixed Binance/Bybit spot + linear BTCUSDT population",
        note=reason,
        columns=_COLUMNS,
        rows=(),
        offset=request.offset,
        limit=request.limit,
    )


def observed_flow_lane(catalog, bundle, request, check):
    """Join independently supplied coverage and prints at the same knowledge cut.

    The observed HTTP basis uses exchange event time, NOT a receive-time or native
    delivery frontier. Coverage on another basis cannot certify these bins.
    """
    check()
    if request.resolution not in _STEPS:
        return _empty(
            request,
            "Observed flow requires fixed minute/hour/day/week bins; calendar-year bins unavailable.",
        )
    step = _STEPS[request.resolution] * 1_000_000_000
    start = ((request.start_ns + step - 1) // step) * step
    end = (request.valid_ns // step) * step
    if end <= start:
        return _empty(
            request, "No complete requested interval; partial edge bins omitted."
        )
    if (end - start) // step * 9 > 4096:
        return _empty(
            request,
            "Observed window exceeds the 4096-row bound across nine populations; choose a narrower window.",
        )
    members = _members()
    by_id = {member.id: member for member in members}
    observations = []
    supplied_coverage = []
    clocks: dict[str, set[tuple[str, str]]] = {member.id: set() for member in members}
    evidence_classes = set()
    for record in read_records(
        catalog, bundle, request, check, kinds=("print", "flow_coverage")
    ):
        check()
        if record["known_ns"] > request.known_ns:
            continue
        payload = record["payload"]
        member = by_id.get(f"{payload['venue']}-{payload['leg']}")
        if member is None:
            raise ValueError(
                "observed packet outside the fixed Binance/Bybit population"
            )
        provenance = record["fact_sha256"]
        evidence_classes.add(record["evidence_class"])
        if record["kind"] == "print":
            if payload["evidence"] != "arrival_only":
                raise ValueError("public print packets cannot assert native delivery")
            if payload["representation"] != member.representation:
                raise ValueError("print differs from fixed canonical representation")
            kwargs = dict(
                known_ns=record["known_ns"],
                receive_ns=payload["received_ns"],
                clock=payload["clock"],
                provenance=provenance,
            )
            prints = (
                (binance_sensor_trade(member, payload["message"], **kwargs),)
                if member.venue == "binance"
                else bybit_sensor_trades(member, payload["message"], **kwargs)
            )
            for observation in prints:
                if start <= observation.event_ns < end:
                    if (
                        observation.clock is None
                        or observation.clock != payload["clock"]
                    ):
                        raise ValueError(
                            "sensor arrival requires the supplied source clock"
                        )
                    observations.append(observation)
                    clocks[member.id].add((record["source"], observation.clock))
            if len(observations) > 250_000:
                raise ValueError("observed input row cap exceeded")
        else:
            if payload["basis"] != "event":
                continue
            if payload["end_ns"] <= start or payload["start_ns"] >= end:
                continue
            supplied_coverage.append((record, member))
    coverage = []
    for record, member in supplied_coverage:
        check()
        payload = record["payload"]
        compatible = not clocks[member.id] or clocks[member.id] == {
            (record["source"], payload["clock"])
        }
        coverage.append(
            Coverage(
                member.id,
                payload["start_ns"],
                payload["end_ns"],
                record["known_ns"],
                payload["status"] if compatible else "unknown",
                payload["procedure"]
                if compatible
                else "incomparable_receipt_provenance",
                record["fact_sha256"],
                basis="event",
            )
        )
    if not observations and not coverage:
        return _empty(
            request,
            "No admissible observed print/coverage evidence; archives and native receipt clocks are not substitutes.",
        )
    membership = Membership("observed-btcusdt-v1", members, start, 0, "BTC")
    native = compute_native_rows(
        membership,
        observations,
        start_ns=start,
        end_ns=end,
        step_ns=step,
        cutoff_ns=request.known_ns,
        coverage=coverage,
    )
    # Subgroups reuse the same exact native computation, not independently rounded totals.
    groups = [(member.id, (member,)) for member in members]
    groups += [
        (venue, tuple(m for m in members if m.venue == venue))
        for venue in ("binance", "bybit")
    ]
    groups += [
        ("consolidated-spot", tuple(m for m in members if m.leg == "spot")),
        ("consolidated-perp", tuple(m for m in members if m.leg == "perp")),
        ("consolidated", members),
    ]
    output = []
    tile_values = []
    full = True
    label = "+".join(sorted(evidence_classes)) + "; arrival_only; exchange-event"
    for name, subset in groups:
        check()
        scoped = replace(membership, members=subset)
        identifiers = {member.id for member in subset}
        projected = project_rows(
            scoped,
            (item for item in native if item.member_id in identifiers),
            quote_unit="USDT",
        )
        for item in projected:
            check()
            full = full and item.status == "full"
            key = f"observed:{name}:{item.start_ns}"
            values = [
                name,
                str(item.start_ns),
                str(item.end_ns),
                public_value(item.observed_base.known_net)
                if item.observed_base
                else None,
                public_value(item.full_base.strict_net) if item.full_base else None,
                public_value(item.cvd_strict),
                public_value(item.divergence),
                public_value(item.observed_quote.known_net)
                if item.observed_quote
                else None,
                str(len(item.expected_members)),
                str(len(item.observed_members)),
                str(item.segment),
                public_value(item.anchor_ns),
                label,
                (
                    datetime(1970, 1, 1, tzinfo=timezone.utc)
                    + timedelta(seconds=item.start_ns // 1_000_000_000)
                ).isoformat(),
                (
                    datetime(1970, 1, 1, tzinfo=timezone.utc)
                    + timedelta(seconds=item.end_ns // 1_000_000_000)
                ).isoformat(),
            ]
            reasons = list(item.reasons)
            if item.divergence is None:
                reasons.append("divergence requires both fully covered nonzero legs")
            if item.cvd_strict is None:
                reasons.append("strict CVD unavailable across gaps or unknown signs")
            output.append(
                row(
                    key,
                    values,
                    status=item.status,
                    source=_SOURCE,
                    reason="; ".join(reasons) or None,
                    valid_ns=item.end_ns,
                    known_ns=request.known_ns,
                )
            )
            tile_values.append((key, name, item))
    # The first page must show every fixed population, not just one long leg.
    output.sort(key=lambda item: int(item["valid_ns"]))
    maximum = max(
        (
            abs(item.cvd_strict)
            for _, _, item in tile_values
            if item.cvd_strict is not None
        ),
        default=Fraction(0),
    )
    tiles = []
    for key, name, item in tile_values:
        x = (item.start_ns - start) * 1000 // max(step, end - start - step)
        value = item.cvd_strict
        tiles.append(
            dict(
                key=key,
                series=f"{name}:observed_CVD_BTC:segment:{item.segment}",
                x=x,
                y=500
                if value is None or not maximum
                else 500 + int(value * 500 / maximum),
                magnitude=0 if value is None else 500,
                value=public_value(value),
                state="gap" if value is None else item.status,
            )
        )
        if name in ("binance", "bybit", "consolidated"):
            divergence = item.divergence
            tiles.append(
                dict(
                    key=key,
                    series=f"{name}:divergence",
                    x=x,
                    y=500 if divergence is None else 500 + int(divergence * 250),
                    magnitude=0 if divergence is None else int(abs(divergence) * 500),
                    value=public_value(divergence),
                    state="gap" if divergence is None else item.status,
                )
            )
    return lane(
        "flow",
        "Observed signed flow",
        status="ready" if full else "partial",
        source=_SOURCE,
        unit="BTC; USDT separately; dimensionless divergence",
        formula="B-S; segmented sum(B-S); spot imbalance minus perp imbalance",
        coverage="Fixed Binance/Bybit spot + linear BTCUSDT; full totals withheld for missing members",
        note=(
            "No native-delivery claim. CVD anchors at requested complete-window start; gaps reset segments. "
            "Edges outside complete bins omitted. Independent Hyperliquid recordings are not folded into USDT. "
            "CVD tiles share a symmetric server-normalized scale; divergence scale is [-2,2]."
        ),
        columns=_COLUMNS,
        rows=output,
        tiles=tiles,
        offset=request.offset,
        limit=request.limit,
    )
