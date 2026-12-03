"""Nonadditive native forced reports and explicitly hypothetical inventories."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from hashlib import sha256

from . import liquidations as native, zones
from .cohort import HLP_PARENT
from .position_view import (
    MAX_AGE_NS,
    RISK_COLUMNS,
    _risk_rows,
    label_risk_rows,
    normalize_tiles,
    utc_label,
)
from .view_model import MAX_ROWS, ViewLimit, lane, row


def _time_cell(timestamp, resolution):
    day = 86_400_000_000_000
    if resolution == "year":
        epoch = datetime(1970, 1, 1, tzinfo=UTC)
        year = (epoch + timedelta(seconds=timestamp // 1_000_000_000)).year
        start = (datetime(year, 1, 1, tzinfo=UTC) - epoch).days * day
        end = (datetime(year + 1, 1, 1, tzinfo=UTC) - epoch).days * day
        return start, end - start
    step = {
        "minute": 60_000_000_000,
        "hour": 3_600_000_000_000,
        "day": day,
        "week": 7 * day,
    }[resolution]
    shift = 3 * day if resolution == "week" else 0
    start = (timestamp + shift) // step * step - shift
    return max(0, start), step + min(0, start)


def _forced_observations(records, request, check):
    observations: list[native.Observation] = []
    knowledge: dict[tuple[str, str, str, str], int] = {}
    latest: dict[str, dict] = {}
    for record in records:
        previous = latest.get(record["key"])
        if previous is None or record["known_ns"] > previous["known_ns"]:
            latest[record["key"]] = record
    for record in latest.values():
        check()
        p = record["payload"]
        instrument = native.Instrument(
            p["venue"],
            p["symbol"],
            p["base"],
            p["quote"],
            p.get("economics", "linear"),
            p.get("quantity_unit", "base"),
        )
        delivery = native.Delivery(**p["delivery"])
        values: tuple[native.Observation, ...]
        if instrument.venue == "binance":
            values = (
                native.binance_force_order(
                    p["message"],
                    instrument=instrument,
                    delivery=delivery,
                    selector=native.BinanceSelector(**p["selector"]),
                ),
            )
        elif instrument.venue == "bybit":
            values = native.bybit_all_liquidation(
                p["message"], instrument=instrument, delivery=delivery
            )
        else:
            scope = p["scope"]
            controlled = record["evidence_class"] == "controlled"

            def owner(token):
                if not controlled and token == "hlp-parent":
                    return HLP_PARENT
                return token

            fills = [(owner(who), message) for who, message in p["message"]]
            values = native.hyperliquid_fills(
                fills,
                instrument=instrument,
                delivery=delivery,
                scope=native.FillScope(
                    "authorized aggregate scope",
                    frozenset(owner(who) for who in scope["accounts"]),
                    scope["start_ns"],
                    scope["end_ns"],
                    scope["max_records"],
                    scope.get("aggregate_by_time", False),
                ),
            )
        for observation in values:
            if (
                request.start_ns <= observation.trade_ns < request.valid_ns
                and observation.event_ns < request.valid_ns
                and observation.delivery.known_ns <= request.known_ns
            ):
                if len(observations) >= MAX_ROWS:
                    raise ViewLimit("forced observation bound exceeded")
                observations.append(observation)
                knowledge[
                    (
                        observation.source,
                        delivery.session,
                        str(delivery.sequence),
                        str(observation.index),
                    )
                ] = record["known_ns"]
    return observations, knowledge


def forced_lane(records, request, check):
    groups: dict[tuple[str, str], list[dict]] = {}
    for record in records:
        groups.setdefault((record["source"], record["evidence_class"]), []).append(
            record
        )
    rows: list[dict] = []
    tiles = []
    unlocated = 0
    for group_index, ((source, evidence_class), group) in enumerate(
        sorted(groups.items())
    ):
        observations, knowledge = _forced_observations(group, request, check)
        tape = native.observation_snapshot(observations, cutoff_ns=request.known_ns)
        # Whitelist economic roles, never serialize native_fields, delivery IDs,
        # hashes, scope members, or attribution identities from native projections.
        for index, report in enumerate(tape["rows"]):
            check()
            for kind, unit, fields in (
                (
                    "quantity",
                    report["instrument"]["base"]
                    if report["instrument"]["quantity_unit"] == "base"
                    else "contracts",
                    report["quantities"],
                ),
                ("price", report["price_unit"], report["prices"]),
                (
                    "reported-price valuation",
                    report["valuation_unit"],
                    report["reported_price_valuations"],
                ),
            ):
                for role, value in fields.items():
                    if len(rows) >= MAX_ROWS:
                        raise ViewLimit("forced row bound exceeded")
                    selector = report["selector"]
                    uncertainty = report["publication"] + "; " + report["attribution"]
                    if selector:
                        uncertainty += f"; documented={selector['documented']}; effective={selector['effective']}; document={selector['document_version']}"
                    if report["suspected_transport_repeat"]:
                        uncertainty += (
                            "; suspected transport repeat, multiplicity retained"
                        )
                    rows.append(
                        row(
                            f"forced:{group_index}:{index}:{kind}:{role}",
                            [
                                report["instrument"]["symbol"],
                                report["liquidated_side"],
                                report["native_side"],
                                report["side_semantics"],
                                kind,
                                role,
                                value,
                                unit,
                                report["trade_ns"],
                                report["event_ns"],
                                report["received_ns"],
                                None,
                                None,
                                None,
                                uncertainty,
                                report["price_unit"],
                            ],
                            status="observed",
                            source=f"{report['source']} / {evidence_class}",
                            reason="Tape row, not a time-price histogram cell",
                            valid_ns=int(report["trade_ns"]),
                            known_ns=knowledge[
                                (report["source"], *report["observation_id"])
                            ],
                        )
                    )
        roles = sorted({role for o in observations for role, _ in o.prices})
        for role in roles:
            # Instruments and units remain distinct even when symbols collide.
            instruments = sorted(
                {o.instrument for o in observations},
                key=lambda i: (i.venue, i.symbol, i.base, i.quote),
            )
            for instrument_index, instrument in enumerate(instruments):
                selected = [
                    o
                    for o in observations
                    if o.instrument == instrument and role in dict(o.prices)
                ]
                if not selected:
                    continue
                prices = [dict(o.prices)[role] for o in selected]
                origin = min(prices)
                width = max(Fraction(1), (max(prices) - origin) / 32)
                time_groups: dict[tuple[int, int], list[native.Observation]] = {}
                for observation in selected:
                    time_groups.setdefault(
                        _time_cell(observation.trade_ns, request.resolution), []
                    ).append(observation)
                bins = []
                for (time_origin, step), time_observations in sorted(
                    time_groups.items()
                ):
                    check()
                    histogram = native.observation_bins(
                        time_observations,
                        cutoff_ns=request.known_ns,
                        price_role=role,
                        price_origin=origin,
                        price_width=width,
                        price_count=33,
                        time_origin_ns=time_origin,
                        time_step_ns=step,
                    )
                    bins.extend(histogram["bins"])
                    unlocated += len(histogram["unlocated"])
                for index, cell in enumerate(bins):
                    if len(rows) >= MAX_ROWS:
                        raise ViewLimit("forced histogram row bound exceeded")
                    key = f"forced:{group_index}:histogram:{role}:{instrument_index}:{index}"
                    series = f"{cell['source']}:{evidence_class}:{instrument.symbol}:{role}:{cell['side']}"
                    state = (
                        "partial"
                        if int(cell["start_ns"]) < request.start_ns
                        or int(cell["end_ns"]) > request.valid_ns
                        else "observed"
                    )
                    rows.append(
                        row(
                            key,
                            [
                                instrument.symbol,
                                cell["side"],
                                None,
                                None,
                                "report-count histogram",
                                role,
                                cell["report_count"],
                                "reports",
                                cell["start_ns"],
                                None,
                                None,
                                cell["end_ns"],
                                cell["price_low"],
                                cell["price_high"],
                                "Reports are not additive liquidation volume; final interval may be partial",
                                f"{instrument.quote}/{instrument.base}",
                            ],
                            status=state,
                            source=f"{cell['source']} / {evidence_class}",
                            reason="Report-count bin has no single native side, event or receipt",
                            valid_ns=int(cell["start_ns"]),
                            known_ns=max(
                                knowledge[(r["source"], *r["observation_id"])]
                                for r in cell["observations"]
                            ),
                        )
                    )
                    tiles.append(
                        {
                            "key": key,
                            "series": series,
                            "time": int(cell["start_ns"]),
                            "time_end": int(cell["end_ns"]),
                            "price_low": Fraction(cell["price_low"]),
                            "price_high": Fraction(cell["price_high"]),
                            "price_unit": f"{instrument.quote}/{instrument.base}",
                            "amount": Fraction(cell["report_count"]),
                            "value": cell["report_count"],
                            "state": state,
                        }
                    )
    for item in rows:
        item["values"].extend(
            (utc_label(item["values"][8]), utc_label(item["values"][11]))
        )
    rows.sort(key=lambda item: item["values"][4] != "report-count histogram")
    return lane(
        "forced",
        "Source-native forced reports",
        status="ready" if rows else "unavailable",
        source="Source-specific native adapters; never a market census",
        unit="Explicit native roles; histograms count reports",
        formula="Native q/l/z and p/ap remain separate; per-report price valuations only",
        coverage=f"Publication selection and delivery completeness unknown; unlocated reports={unlocated}",
        note="No report is not zero executions. Binance selected order snapshots, Bybit bankruptcy prices, Hyperliquid authorized scoped fills are not interchangeable. x=UTC time (ns); y=source-role price in the row's Price unit; intensity=report count; separate unsummed source/role/side series. Exact [start,end) time and [low,high) price bins; geometry clips to the query, not the exact rows. Shared price domain per price unit across alternatives/pages.",
        columns=[
            "Instrument",
            "Side",
            "Native side",
            "Side semantics",
            "Kind",
            "Role",
            "Value",
            "Unit",
            "Time start ns",
            "Event ns",
            "Received ns",
            "Time end ns",
            "Price low",
            "Price high",
            "Uncertainty",
            "Price unit",
            "Time start UTC",
            "Time end UTC",
        ],
        rows=rows,
        tiles=normalize_tiles(tiles, request),
        offset=request.offset,
        limit=request.limit,
    )


def _scenario_family(payload):
    """Stable structural identity, never snapshot prose or private lot IDs."""
    schedule = payload["schedule"]
    structure = {
        "instrument": native.Instrument(**payload["instrument"]).projection(),
        "population": payload["population"],
        "input_vintage": payload["input_vintage"],
        "schedule": {
            key: value for key, value in schedule.items() if key != "known_ns"
        },
        "price_role": "modeled_liquidation_threshold",
        "mark_source": None if payload["mark"] is None else payload["mark"]["source"],
        "grid": payload["grid"],
    }
    return sha256(
        json.dumps(structure, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:16]


def scenario_lane(records, request, check):
    selected: dict[tuple[str, str, str, str, int], dict] = {}
    for record in records:
        p = record["payload"]
        if (
            record["valid_ns"] > request.valid_ns
            or record["valid_ns"] + p["grid"]["time_step_ns"] <= request.start_ns
        ):
            continue
        key = (
            record["source"],
            record["evidence_class"],
            p["scenario_id"],
            _scenario_family(p),
            record["valid_ns"],
        )
        prior = selected.get(key)
        if prior is None or record["known_ns"] > prior["known_ns"]:
            selected[key] = record
        elif prior["known_ns"] == record["known_ns"] and prior["payload"] != p:
            raise ValueError("ambiguous same-vintage hypothetical scenario")
    rows: list[dict] = []
    tiles = []
    alternatives: dict[tuple[str, str, str], list[dict]] = {}
    for index, (identity, record) in enumerate(sorted(selected.items())):
        check()
        if len(rows) >= MAX_ROWS:
            raise ViewLimit("scenario row bound exceeded")
        p = record["payload"]
        source = f"{record['source']} / {record['evidence_class']} / hypothetical"
        instrument = native.Instrument(**p["instrument"])
        inventory = zones.ScenarioInventory(
            p["scenario_id"],
            instrument,
            p["population"],
            p["cutoff_ns"],
            p["known_ns"],
            p["input_vintage"],
            p["oi_base"],
            tuple(zones.ScenarioLot(**lot) for lot in p["lots"]),
            tuple(p["assumptions"]),
        )
        schedule = zones.TierSchedule(
            instrument=instrument,
            **{k: v for k, v in p["schedule"].items() if k != "tiers"},
            tiers=tuple(
                zones.MaintenanceTier(**tier) for tier in p["schedule"]["tiers"]
            ),
        )
        mark = (
            None
            if p["mark"] is None
            else zones.Mark(instrument=instrument, **p["mark"])
        )
        grid = zones.PriceTimeGrid(**p["grid"])
        cutoff = record["valid_ns"]
        vintage = sha256(p["input_vintage"].encode()).hexdigest()[:8]
        series = f"{record['source']}:{p['scenario_id']}:{schedule.version}:{vintage}:family-{identity[3]}"
        if (
            max(
                inventory.known_ns,
                schedule.known_ns,
                mark.known_ns if mark else 0,
                mark.event_ns if mark else 0,
            )
            > cutoff
        ):
            rows.append(
                row(
                    f"zones:{index}:unknown",
                    [
                        series,
                        "both",
                        str(cutoff),
                        str(cutoff),
                        None,
                        None,
                        None,
                        f"hypothetical {instrument.base}",
                        "not_known_at_cutoff",
                        None,
                        None,
                        "No historical as-known reconstruction from later inputs",
                    ],
                    status="unavailable",
                    source=source,
                    reason="Model inventory, schedule or mark was not known at this valid cutoff",
                    valid_ns=cutoff,
                    known_ns=record["known_ns"],
                )
            )
            continue
        snapshot = zones.hypothetical_snapshot(
            inventory,
            schedule=schedule,
            mark=mark,
            cutoff_ns=cutoff,
            max_mark_age_ns=MAX_AGE_NS,
            grid=grid,
        )
        assumptions = f"Price unit {instrument.quote}/{instrument.base}; inventory state={inventory.cutoff_ns}; input vintage={inventory.input_vintage}; prior-conditional, not confidence intervals"
        values, geometry = _risk_rows(
            snapshot,
            series=series,
            source=source,
            known_ns=record["known_ns"],
            schedule=schedule.version,
            mark=None if mark is None else str(mark.price),
            assumptions=assumptions,
            prefix=f"zones:{index}",
        )
        for assumption_index, assumption in enumerate(p["assumptions"]):
            values.append(
                row(
                    f"zones:{index}:assumption:{assumption_index}",
                    [
                        series,
                        "both",
                        snapshot["start_ns"],
                        snapshot["end_ns"],
                        None,
                        None,
                        None,
                        snapshot["quantity_unit"],
                        "assumption",
                        schedule.version,
                        None if mark is None else str(mark.price),
                        assumption,
                    ],
                    status="hypothetical",
                    source=source,
                    reason="Model assumption, not a price-bin quantity",
                    valid_ns=cutoff,
                    known_ns=record["known_ns"],
                )
            )
        if len(rows) + len(values) > MAX_ROWS:
            raise ViewLimit("scenario row bound exceeded")
        rows.extend(values)
        tiles.extend(geometry)
        # Compare only genuinely compatible alternatives; a new mark or source
        # is a separate uncertainty slice, not a quantity to sum.
        comparison_fields = (
            "instrument",
            "population",
            "input_vintage",
            "inventory_state_ns",
            "start_ns",
            "end_ns",
            "grid",
            "oi_one_side_base",
            "proximity_bps",
            "mark",
            "quantity_unit",
        )
        signature = (
            record["source"],
            record["evidence_class"],
            json.dumps([snapshot[k] for k in comparison_fields], sort_keys=True),
        )
        # Range comparisons identify alternatives, not just scenario names:
        # one scenario may have distinct structural schedule families.
        snapshot["scenario_id"] = series
        alternatives.setdefault(signature, []).append(snapshot)
    for index, snapshots in enumerate(alternatives.values()):
        if len(snapshots) < 2:
            continue
        comparison = zones.alternative_ranges(snapshots)
        for side, values in comparison["sides"].items():
            bounds = values["within_adverse_bps_base"]
            rows.append(
                row(
                    f"zones:range:{index}:{side}",
                    [
                        "Alternative range (not additive)",
                        side,
                        comparison["start_ns"],
                        comparison["end_ns"],
                        None,
                        None,
                        None,
                        snapshots[0]["quantity_unit"],
                        f"near threshold min={bounds['min']}; max={bounds['max']}",
                        "alternative schedules",
                        None,
                        "Sensitivity range, not a confidence interval; no summing alternatives",
                    ],
                    status="hypothetical",
                    source="Versioned scenario alternatives",
                    reason="Range summary, no single price bin, mass or mark",
                    valid_ns=int(comparison["start_ns"]),
                    known_ns=request.known_ns,
                )
            )
    label_risk_rows(rows)
    return lane(
        "zones",
        "Hypothetical threshold scenarios",
        status="ready"
        if any(item["status"] != "unavailable" for item in rows)
        else "unavailable",
        source="Versioned model assumptions, never discovered positions",
        unit="hypothetical base; price quote/base per row",
        formula="Equity=maintenance+explicit closing reserve, solved in the root's tier",
        coverage="Non-identified prior-conditional scenarios; no inference of entries/leverage from OI/turnover",
        note="x=UTC time (ns); y=price in the row's Price unit; intensity=hypothetical base size. Time intervals [start,end), prices [low,high), using each declared grid step, not inferred persistence. Geometry clips to the query; exact row intervals remain unchanged. Shared price domain per price unit across alternatives/pages. Separate unsummed scenario/side/mode series; stocks are not additive over time. Marks classify risk, never execute inventory. Null, unsupported, breached, no-positive-root and stale states remain explicit partition rows.",
        columns=RISK_COLUMNS,
        rows=rows,
        tiles=normalize_tiles(tiles, request),
        offset=request.offset,
        limit=request.limit,
    )
