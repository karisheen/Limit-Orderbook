"""Aggregate-only, as-known protocol inventory and source-reported risk views."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from hashlib import sha256
from typing import Literal

from . import cohort, zones
from .liquidations import Instrument
from .view_model import lane, row

MAX_AGE_NS = 60_000_000_000
MAX_SKEW_NS = 5_000_000_000
_ThresholdKey = (
    tuple[Literal["side", "known_threshold"], zones.PositionSide]
    | tuple[Literal["partition"], zones.PositionSide, str]
    | tuple[Literal["bin"], zones.PositionSide, str, int]
)

RISK_COLUMNS = [
    "Series",
    "Side",
    "Time start ns",
    "Time end ns",
    "Price low",
    "Price high",
    "Base size",
    "Unit",
    "State",
    "Schedule",
    "Mark",
    "Assumptions",
    "Price unit",
    "Time start UTC",
    "Time end UTC",
]


def utc_label(ns):
    if ns is None:
        return None
    seconds, nanos = divmod(int(ns), 1_000_000_000)
    instant = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)
    return instant.strftime("%Y-%m-%dT%H:%M:%S") + f".{nanos:09d}Z"


def label_risk_rows(rows):
    for item in rows:
        if len(item["values"]) == 12:
            item["values"].append(None)
        item["values"].extend(
            (utc_label(item["values"][2]), utc_label(item["values"][3]))
        )
    # Plot-bearing cells precede explanatory partitions; all remain paginated.
    rows.sort(key=lambda item: item["values"][4] is None)


def _inputs(records, request, *, as_known=False):
    """Consume independently authorized, byte-verified canonical source fields."""
    controlled = records[0]["evidence_class"] == "controlled"
    cut = min(request.known_ns, request.valid_ns) if as_known else request.known_ns
    roster_records: dict[str, dict] = {}
    for record in records:
        if (
            record["kind"] != "roster"
            or record["known_ns"] > request.known_ns
            or record["valid_ns"] > request.valid_ns
        ):
            continue
        if as_known and not controlled and record["known_ns"] > cut:
            continue
        member = record["payload"]["member_id"]
        previous = roster_records.get(member)
        if previous is None or (record["valid_ns"], record["known_ns"]) > (
            previous["valid_ns"],
            previous["known_ns"],
        ):
            roster_records[member] = record
    members = {}
    for member, record in roster_records.items():
        p = record["payload"]
        if p["public"] is not True:
            raise ValueError(
                "only independently approved public protocol rosters are supported"
            )
        members[member] = cohort.ProtocolMember(member, tuple(p["dexes"]), True)
    # The fixed roster is a published fact, not a fixture list or a requester
    # discovery operation. Reuse domain caps for members and total DEX scope.
    cohort._roster(tuple(members.values()))
    memberships, observations, marks, details = [], [], [], {}
    for record in records:
        if record["known_ns"] > request.known_ns or (
            as_known and not controlled and record["known_ns"] > cut
        ):
            continue
        p = record["payload"]
        kind = record["kind"]
        if kind == "mark":
            marks.append(cohort.Mark(**p))
            continue
        if kind not in ("membership", "account"):
            continue
        member = p["member_id"]
        if member not in members:
            # An authorized source state before roster admission is not yet a
            # cohort observation. The reader, not this projection, admits rights.
            continue
        if kind == "membership":
            memberships.append(cohort.Membership(**p))
        elif p["dex"] in members[member].dexes:
            positions = tuple(
                cohort.Position(**{k: v for k, v in pos.items() if k != "margin_mode"})
                for pos in p["positions"]
            )
            obs = cohort.Observation(
                **{
                    k: p[k]
                    for k in (
                        "member_id",
                        "dex",
                        "source_ns",
                        "sent_ns",
                        "received_ns",
                        "receipt_seq",
                        "status",
                        "source",
                        "payload_sha256",
                        "mode",
                    )
                },
                positions=positions,
                revision_of=p.get("revision_of"),
            )
            observations.append(obs)
            details[(member, obs.dex, obs.payload_sha256)] = p["positions"]
    # Select the newest membership event BEFORE testing expiry. Filtering expired
    # intervals first would resurrect an older open-ended authorization.
    selected_memberships = []
    for member in members:
        candidates = [
            m
            for m in memberships
            if m.member_id == member
            and m.known_ns <= cut
            and m.effective_from_ns <= request.valid_ns
        ]
        if candidates:
            selected = max(
                candidates, key=lambda m: (m.effective_from_ns, m.known_ns, m.revision)
            )
            if (
                selected.effective_to_ns is not None
                and request.valid_ns >= selected.effective_to_ns
            ):
                selected = replace(selected, state="exited", effective_to_ns=None)
            selected_memberships.append(selected)
    return (
        tuple(members.values()),
        tuple(selected_memberships),
        tuple(observations),
        tuple(marks),
        details,
        cut,
    )


def _risk_rows(
    snapshot,
    *,
    series,
    source,
    known_ns,
    schedule="source-reported",
    mark=None,
    assumptions="No population expansion; conditional account risk",
    prefix="threshold",
):
    result, tiles = [], []
    for side, values in snapshot["sides"].items():
        for state, amount in values["partition_base"].items():
            result.append(
                row(
                    f"{prefix}:partition:{side}:{state}",
                    [
                        series,
                        side,
                        snapshot["start_ns"],
                        snapshot["end_ns"],
                        None,
                        None,
                        amount,
                        snapshot["quantity_unit"],
                        state,
                        schedule,
                        mark,
                        assumptions,
                    ],
                    status=state,
                    source=source,
                    reason="Partition summary has no price interval; mark is not required for source-reported thresholds",
                    valid_ns=int(snapshot["start_ns"]),
                    known_ns=known_ns,
                )
            )
        for index, cell in enumerate(values["bins"]):
            key = f"{prefix}:bin:{side}:{index}"
            result.append(
                row(
                    key,
                    [
                        series,
                        side,
                        snapshot["start_ns"],
                        snapshot["end_ns"],
                        cell["price_low"],
                        cell["price_high"],
                        cell["base_size"],
                        snapshot["quantity_unit"],
                        cell["margin_mode"],
                        schedule,
                        mark,
                        assumptions,
                    ],
                    status=cell["margin_mode"],
                    source=source,
                    reason="Source-reported threshold does not require a model mark"
                    if mark is None
                    else None,
                    valid_ns=int(snapshot["start_ns"]),
                    known_ns=known_ns,
                )
            )
            tiles.append(
                {
                    "key": key,
                    "series": f"{series}:{side}:{cell['margin_mode']}",
                    "time": int(snapshot["start_ns"]),
                    "time_end": int(snapshot["end_ns"]),
                    "price_low": Fraction(cell["price_low"]),
                    "price_high": Fraction(cell["price_high"]),
                    "price_unit": f"{snapshot['instrument']['quote']}/{snapshot['instrument']['base']}",
                    "amount": Fraction(cell["base_size"]),
                    "value": cell["base_size"],
                    "state": cell["margin_mode"],
                }
            )
    for item in result:
        item["values"].append(
            f"{snapshot['instrument']['quote']}/{snapshot['instrument']['base']}"
        )
    return result, tiles


def normalize_tiles(tiles, request):
    """Clip exact cells; share domains within price units before paging."""
    if not tiles:
        return []
    domains = {}
    for tile in tiles:
        unit = tile["price_unit"]
        if unit not in domains:
            domains[unit] = (tile["price_low"], tile["price_high"], tile["amount"])
        else:
            low, high, peak = domains[unit]
            domains[unit] = (
                min(low, tile["price_low"]),
                max(high, tile["price_high"]),
                max(peak, tile["amount"]),
            )
    span = max(1, request.valid_ns - request.start_ns)
    result = []
    for tile in tiles:
        low, high, peak = domains[tile["price_unit"]]
        x0 = max(0, min(1000, (tile["time"] - request.start_ns) * 1000 // span))
        x1 = max(0, min(1000, (tile["time_end"] - request.start_ns) * 1000 // span))
        y0 = int((tile["price_low"] - low) * 1000 // (high - low))
        y1 = int((tile["price_high"] - low) * 1000 // (high - low))
        result.append(
            {
                "key": tile["key"],
                "series": tile["series"],
                "x": (x0 + x1) // 2,
                "y": (y0 + y1) // 2,
                "x0": x0,
                "x1": x1,
                "y0": y0,
                "y1": y1,
                "magnitude": 0 if not peak else int(tile["amount"] * 1000 // peak),
                "value": tile["value"],
                "state": tile["state"],
            }
        )
    return result


def _releasable_thresholds(
    positions: Sequence[zones.ReportedPosition], grid: zones.PriceTimeGrid
) -> bool:
    """Release no actual-source bin or complementary partition small cell."""
    groups: dict[_ThresholdKey, dict[str, Fraction]] = {}
    for position in positions:
        size = position.size
        if size is None or size == 0:
            continue
        keys: list[_ThresholdKey] = [("side", position.side)]
        price = position.liquidation_price
        if price is None:
            partition = "null_threshold"
        elif price == 0:
            partition = "zero_threshold"
        else:
            keys.append(("known_threshold", position.side))
            index = grid.price_index(price)
            partition = (
                "out_of_grid" if index is None else f"located_{position.margin_mode}"
            )
            if index is not None:
                keys.append(("bin", position.side, position.margin_mode, index))
        keys.append(("partition", position.side, partition))
        for key in keys:
            contributors = groups.setdefault(key, {})
            contributors[position.member] = (
                contributors.get(position.member, Fraction(0)) + size
            )
    return bool(groups) and all(
        len(contributors) >= 10
        and max(contributors.values()) * 5 <= sum(contributors.values(), Fraction(0))
        for contributors in groups.values()
    )


def project_positions(records, request, check):
    groups: dict[tuple[str, str], list[dict]] = {}
    for record in records:
        groups.setdefault((record["source"], record["evidence_class"]), []).append(
            record
        )
    inventory_rows, threshold_rows, threshold_tiles = [], [], []
    market_rows = []
    notes = []
    for group_index, ((source, evidence_class), group) in enumerate(
        sorted(groups.items())
    ):
        check()
        source_label = f"{source} / {evidence_class}"
        members, memberships, observations, marks, _, cut = _inputs(group, request)
        report = cohort.panel(
            members,
            memberships,
            observations,
            marks,
            valid_ns=request.valid_ns,
            known_ns=cut,
            max_age_ns=MAX_AGE_NS,
            max_skew_ns=MAX_SKEW_NS,
            controlled_market_cells=evidence_class == "controlled",
        )
        coverage = "; ".join(
            f"{k}={report[k]}"
            for k in (
                "expected_cells",
                "attempted_cells",
                "fresh_cells",
                "confirmed_empty_cells",
                "eligible_accounts",
            )
        )
        coverage += (
            "; attrition="
            + json.dumps(report["attrition"], sort_keys=True)
            + "; exclusions="
            + json.dumps(report["excluded_cells"], sort_keys=True)
        )
        if report["market_breakdown_reason"]:
            coverage += "; " + report["market_breakdown_reason"]
        notes.append(f"{source_label}: {coverage}")
        for quote, values in report["quotes"].items():
            inventory_rows.append(
                row(
                    f"cohort:{group_index}:{quote}",
                    [
                        quote,
                        values["long"],
                        values["short"],
                        values["gross"],
                        values["net"],
                        values["bias"],
                        values["long_share"],
                        values["long_short_ratio"],
                        values["concentration_hhi"],
                        values["largest_share"],
                        str(values["concentration_eligible"]),
                        coverage,
                        "quote summary",
                        None,
                        None,
                        None,
                        None,
                        None,
                    ],
                    status=report["scope"],
                    source=source_label,
                    reason=(
                        "Quote summary; cohort, market, contract, DEX and base dimensions are not applicable"
                        + (
                            "; Zero denominator; ratios are undefined"
                            if any(
                                values[k] is None
                                for k in (
                                    "bias",
                                    "long_share",
                                    "long_short_ratio",
                                    "concentration_hhi",
                                    "largest_share",
                                )
                            )
                            else ""
                        )
                    ),
                    valid_ns=request.valid_ns,
                    known_ns=request.known_ns,
                )
            )
        if not report["quotes"]:
            inventory_rows.append(
                row(
                    f"cohort:{group_index}:coverage",
                    [None] * 11 + [coverage, "coverage"] + [None] * 5,
                    status="unavailable",
                    source=source_label,
                    reason=(
                        "Coverage summary; quote, inventory metrics and market dimensions are not applicable; "
                        + (
                            report["suppressed"]
                            or "No eligible marked nonzero inventory; confirmed empty is distinct from missing"
                        )
                    ),
                    valid_ns=request.valid_ns,
                    known_ns=request.known_ns,
                )
            )
        for cell in report["market_cells"]:
            market_key = sha256(
                json.dumps(
                    [source, evidence_class, cell["key"]], separators=(",", ":")
                ).encode()
            ).hexdigest()
            market_rows.append(
                row(
                    f"cohort:market:{market_key}",
                    [
                        cell["unit"],
                        cell["long"],
                        cell["short"],
                        cell["gross"],
                        cell["net"],
                        cell["bias"],
                        cell["long_share"],
                        cell["long_short_ratio"],
                        cell["concentration_hhi"],
                        cell["largest_share"],
                        str(cell["concentration_eligible"]),
                        coverage,
                        "market cell",
                        cell["cohort"],
                        cell["market"],
                        cell["contract"],
                        '(default DEX: "")' if cell["dex"] == "" else cell["dex"],
                        cell["base"],
                    ],
                    status=report["scope"],
                    source=source_label,
                    reason="Zero denominator; ratios are undefined"
                    if cell["long_short_ratio"] is None
                    else None,
                    valid_ns=request.valid_ns,
                    known_ns=request.known_ns,
                )
            )

        members, memberships, observations, marks, details, cut = _inputs(
            group, request, as_known=True
        )
        active = {m.member_id for m in memberships if m.state == "active"}
        states: dict[tuple[str, str, str, str], list[zones.ReportedPosition]] = {}
        for member in members:
            if member.member_id not in active:
                continue
            for dex in member.dexes:
                # The audited selector handles late responses, corrections and
                # failed later attempts. Never scan older successful states here.
                obs = cohort._observation_at(
                    observations, member.member_id, dex, request.valid_ns, cut
                )
                if (
                    obs is None
                    or obs.status != "ok"
                    or obs.source_ns is None
                    or not 0 <= request.valid_ns - obs.source_ns <= MAX_AGE_NS
                    or obs.received_ns < obs.sent_ns
                    or obs.received_ns > cut
                    or (
                        obs.received_ns <= request.valid_ns
                        and request.valid_ns - obs.received_ns > MAX_AGE_NS
                    )
                ):
                    continue
                raw = {
                    (p["coin"], p["contract_id"]): p
                    for p in details[(member.member_id, dex, obs.payload_sha256)]
                }
                for position in obs.positions:
                    size = Fraction(position.signed_size)
                    p = raw[(position.coin, position.contract_id)]
                    if not size:
                        continue
                    if p.get("margin_mode") not in ("isolated", "cross", "portfolio"):
                        notes.append(
                            "Unsupported source margin mode; threshold mass withheld"
                        )
                        continue
                    identity = (
                        dex,
                        position.coin,
                        position.contract_id,
                        position.base_unit,
                    )
                    states.setdefault(identity, []).append(
                        zones.ReportedPosition(
                            member.member_id,
                            "long" if size > 0 else "short",
                            obs.source_ns,
                            obs.received_ns,
                            abs(size),
                            None
                            if position.liquidation_px is None
                            else Fraction(position.liquidation_px),
                            p["margin_mode"],
                        )
                    )
        source_times = [
            p.observed_ns for positions in states.values() for p in positions
        ]
        if source_times and max(source_times) - min(source_times) > MAX_SKEW_NS:
            notes.append(
                "Source-reported thresholds withheld: account-state skew exceeds bound"
            )
            states.clear()
        for instrument_index, ((dex, coin, contract, base), positions) in enumerate(
            sorted(states.items())
        ):
            matching_marks = [
                m
                for m in marks
                if (m.dex, m.coin, m.contract_id, m.base_unit)
                == (dex, coin, contract, base)
                and m.received_ns <= cut
                and m.source_ns <= request.valid_ns
            ]
            if not matching_marks:
                notes.append("Threshold quote/contract metadata unavailable")
                continue
            selected_mark = max(
                matching_marks, key=lambda m: (m.source_ns, m.received_ns)
            )
            instrument = Instrument("hyperliquid", coin, base, selected_mark.quote_unit)
            width = max(Fraction(1), Fraction(selected_mark.price) / 20)
            grid = zones.PriceTimeGrid(Fraction(0), width, 1000, request.valid_ns, 1)
            if evidence_class != "controlled" and not _releasable_thresholds(
                positions, grid
            ):
                notes.append(
                    "Source-reported thresholds suppressed: small or dominant authorized cell"
                )
                continue
            risk_cohort = zones.Cohort(
                "approved protocol aggregate",
                instrument,
                frozenset((p.member, p.side) for p in positions),
                source,
                "authorized selected account state",
            )
            snapshot = zones.reported_snapshot(
                risk_cohort,
                positions,
                cutoff_ns=request.valid_ns,
                max_age_ns=MAX_AGE_NS,
                grid=grid,
            )
            series = f"{source_label}:reported:{coin}:{instrument_index}"
            rows, tiles = _risk_rows(
                snapshot,
                series=series,
                source=source_label,
                known_ns=request.known_ns,
                assumptions=f"Snapshot at valid cutoff; 1 ns pulse, not persistence. No population expansion; conditional account risk; price unit {instrument.quote}/{base}",
                prefix=f"threshold:{group_index}:{instrument_index}",
            )
            threshold_rows.extend(rows)
            threshold_tiles.extend(tiles)
            for side, metrics in snapshot["sides"].items():
                notes.append(
                    f"{source_label} {coin} {side}: eligible_base={metrics['eligible_known_base']}; known_threshold_base={metrics['known_threshold_base']}; threshold_coverage={metrics['threshold_coverage']}"
                )
    shared_note = "Age <=60000000000 ns; skew <=5000000000 ns. Public protocol inventory is not people or market OI. No eligible state is unavailable, not zero. Coverage and attrition are shown per source."
    for index, note in enumerate(notes):
        threshold_rows.append(
            row(
                f"threshold:coverage:{index}",
                [
                    "Coverage",
                    "both",
                    str(request.valid_ns),
                    str(request.valid_ns),
                    None,
                    None,
                    None,
                    "base",
                    "coverage",
                    "source-reported",
                    None,
                    note,
                ],
                status="coverage",
                source="Authorized protocol aggregate",
                reason="Coverage summary, no price interval, mass or model mark",
                valid_ns=request.valid_ns,
                known_ns=request.known_ns,
            )
        )
    label_risk_rows(threshold_rows)
    # Preserve every legacy quote-summary index before appending the new cells.
    inventory_rows.extend(market_rows)
    cohort_lane = lane(
        "cohort",
        "Protocol cohort inventory",
        status="ready"
        if any(r["status"] != "unavailable" for r in inventory_rows)
        else "unavailable",
        source="Approved protocol sources; controlled and market kept separate",
        unit="native quote; no FX",
        formula="gross=long+short; net=long-short; bias=net/gross; HHI=sum(gross shares squared)",
        coverage="Authorized observed subset, never market coverage",
        note=shared_note
        + " Market cells classify complete eligible inventory as Long-only, Short-only or Mixed across all contracts/quotes, not people. Only controlled evidence permits this breakdown. Quote summaries and market cells are alternative views, not additive. Cells are withheld on excessive snapshot skew or partition budget; exact metrics never come from geometry.",
        columns=[
            "Quote",
            "Long",
            "Short",
            "Gross",
            "Net",
            "Bias",
            "Long share",
            "Long/short",
            "HHI",
            "Largest share",
            "Eligible accounts",
            "Coverage and attrition",
            "Row kind",
            "Cohort",
            "Market",
            "Contract",
            "DEX",
            "Base",
        ],
        rows=inventory_rows,
        offset=request.offset,
        limit=request.limit,
    )
    threshold_lane = lane(
        "thresholds",
        "Source-reported cohort thresholds",
        status="ready"
        if any(r["status"] != "coverage" for r in threshold_rows)
        else "unavailable",
        source="Approved account-state aggregate",
        unit="base; price native quote/base per row",
        formula="Sum fresh selected source-reported size by side/margin mode/[price low,price high)",
        coverage="As-known at valid cutoff; no later receipt, stale/failure resurrection, or population expansion",
        note=shared_note
        + " x=UTC time (ns); y=price; intensity=base size. Source-reported snapshot at valid cutoff: 1 ns pulse, not persistence or a five-minute density. Geometry clips to the query; exact row intervals remain unchanged. Shared price domain per price unit across alternatives/pages. Stocks are not additive across time/sides. Missing margin mode unsupported. Actual source bins/partitions with <10 contributors or >20% single-member mass withheld.",
        columns=RISK_COLUMNS,
        rows=threshold_rows,
        tiles=normalize_tiles(threshold_tiles, request),
        offset=request.offset,
        limit=request.limit,
    )
    return cohort_lane, threshold_lane
