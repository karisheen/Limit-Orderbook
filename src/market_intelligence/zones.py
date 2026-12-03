"""Exact, offline reported-cohort and HYPOTHETICAL isolated-linear inventories.

Neither inventory is an observed liquidation tape. Stocks cannot be summed over
snapshot times, opposite sides, or alternative assumptions. OI/turnover constrain
an explicitly chosen flow allocation; they never identify positions or leverage.
"""

from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Literal, Sequence

from .liquidations import Exact, Instrument, exact


PositionSide = Literal["long", "short"]
ZERO = Fraction(0)


def _clock(value: int) -> None:
    if type(value) is not int or value < 0:
        raise ValueError("timestamps must be nonnegative integer nanoseconds")


def _fraction_fields(obj: object, *names: str) -> None:
    for name in names:
        value = getattr(obj, name)
        if value is not None:
            object.__setattr__(obj, name, exact(value))


def _side(side: str) -> None:
    if side not in ("long", "short"):
        raise ValueError("position side must be long or short")


@dataclass(frozen=True)
class MaintenanceTier:
    lower: Fraction
    upper: Fraction | None
    rate: Fraction
    deduction: Fraction

    def __post_init__(self) -> None:
        _fraction_fields(self, "lower", "upper", "rate", "deduction")
        if self.lower < 0 or self.rate < 0 or self.rate >= 1 or self.deduction < 0:
            raise ValueError("invalid maintenance tier")
        if self.upper is not None and self.upper <= self.lower:
            raise ValueError("empty maintenance tier")
        if self.rate * self.lower - self.deduction < 0:
            raise ValueError("negative maintenance at supported floor")

    def contains(self, notional: Fraction) -> bool:
        return self.lower <= notional and (self.upper is None or notional < self.upper)


@dataclass(frozen=True)
class TierSchedule:
    instrument: Instrument
    version: str
    known_ns: int
    valid_from_ns: int
    valid_until_ns: int | None
    tiers: tuple[MaintenanceTier, ...]
    provenance: str

    def __post_init__(self) -> None:
        _clock(self.known_ns)
        _clock(self.valid_from_ns)
        if self.valid_until_ns is not None:
            _clock(self.valid_until_ns)
            if self.valid_until_ns <= self.valid_from_ns:
                raise ValueError("empty schedule validity")
        if not self.version or not self.provenance or not self.tiers:
            raise ValueError("versioned schedule and provenance required")
        previous = None
        for tier in self.tiers:
            if previous is not None:
                if previous.upper != tier.lower or tier.rate < previous.rate:
                    raise ValueError(
                        "tiers must be contiguous with nondecreasing rates"
                    )
                expected = previous.deduction + tier.lower * (tier.rate - previous.rate)
                if tier.deduction != expected:
                    raise ValueError(
                        "maintenance must be continuous at tier boundaries"
                    )
            previous = tier

    def tier_at(self, notional: Fraction) -> tuple[int, MaintenanceTier] | None:
        for index, tier in enumerate(self.tiers):
            if tier.contains(notional):
                return index, tier
        return None

    def projection(self) -> dict:
        return {
            "version": self.version,
            "known_ns": str(self.known_ns),
            "valid_from_ns": str(self.valid_from_ns),
            "valid_until_ns": None
            if self.valid_until_ns is None
            else str(self.valid_until_ns),
            "provenance": self.provenance,
            "boundary": "[lower,upper)",
            "notional_unit": self.instrument.quote,
            "tiers": [
                {
                    "lower": str(t.lower),
                    "upper": None if t.upper is None else str(t.upper),
                    "rate": str(t.rate),
                    "deduction": str(t.deduction),
                }
                for t in self.tiers
            ],
        }


@dataclass(frozen=True)
class Mark:
    instrument: Instrument
    price: Fraction
    event_ns: int
    known_ns: int
    source: str

    def __post_init__(self) -> None:
        _fraction_fields(self, "price")
        _clock(self.event_ns)
        _clock(self.known_ns)
        if self.price <= 0 or not self.source:
            raise ValueError("positive identified mark required")

    def projection(self) -> dict:
        return {
            "price": str(self.price),
            "event_ns": str(self.event_ns),
            "known_ns": str(self.known_ns),
            "source": self.source,
            "role": "mark",
            "unit": f"{self.instrument.quote}/{self.instrument.base}",
        }


@dataclass(frozen=True)
class IsolatedPosition:
    side: PositionSide
    size_base: Fraction
    entry: Fraction
    collateral_quote: Fraction
    closing_reserve_rate: Fraction
    margin_mode: str = "isolated"

    def __post_init__(self) -> None:
        _side(self.side)
        _fraction_fields(
            self, "size_base", "entry", "collateral_quote", "closing_reserve_rate"
        )
        if self.size_base < 0 or self.entry <= 0 or self.closing_reserve_rate < 0:
            raise ValueError("invalid position size, entry or reserve")
        if self.margin_mode not in ("isolated", "cross", "portfolio"):
            raise ValueError("invalid margin mode")


def collateral_from_leverage(
    *,
    size_base: Exact,
    entry: Exact,
    leverage: Exact,
    extra_margin_quote: Exact,
    settled_costs_quote: Exact,
) -> Fraction:
    """An explicit allocation assumption, not an inferred account balance."""
    q, e, leverage_value = exact(size_base), exact(entry), exact(leverage)
    extra, costs = exact(extra_margin_quote), exact(settled_costs_quote)
    if q < 0 or e <= 0 or leverage_value <= 0 or extra < 0 or costs < 0:
        raise ValueError("invalid collateral allocation")
    return q * e / leverage_value + extra - costs


@dataclass(frozen=True)
class Threshold:
    status: str
    price: Fraction | None = None
    tier_index: int | None = None
    adverse_bps: Fraction | None = None
    reason: str | None = None

    def projection(self) -> dict:
        return {
            "status": self.status,
            "price": None if self.price is None else str(self.price),
            "tier_index": None if self.tier_index is None else str(self.tier_index),
            "adverse_bps": None if self.adverse_bps is None else str(self.adverse_bps),
            "reason": self.reason,
        }


def solve_threshold(
    position: IsolatedPosition,
    *,
    schedule: TierSchedule,
    mark: Mark | None,
    cutoff_ns: int,
    max_mark_age_ns: int,
) -> Threshold:
    """Solve equity = maintenance + explicit proportional closing reserve.

    M + s*q*(P-E) = (m+f)*q*P-d. Tier membership is checked at
    the exact root, not at entry or current mark. No cross/inverse fallback.
    """
    _clock(cutoff_ns)
    _clock(max_mark_age_ns)
    if not schedule.instrument.linear_base:
        return Threshold("unsupported", reason="requires_linear_base_economics")
    if position.margin_mode != "isolated":
        return Threshold(
            "unsupported", reason="cross_or_portfolio_requires_account_risk_model"
        )
    if position.size_base == 0:
        return Threshold("zero_position")
    if schedule.known_ns > cutoff_ns or not (
        schedule.valid_from_ns <= cutoff_ns
        and (schedule.valid_until_ns is None or cutoff_ns < schedule.valid_until_ns)
    ):
        return Threshold("unsupported", reason="schedule_not_known_or_not_effective")
    if any(t.rate + position.closing_reserve_rate >= 1 for t in schedule.tiers):
        return Threshold(
            "unsupported", reason="maintenance_plus_reserve_must_be_below_one"
        )
    if mark is None:
        return Threshold("missing_mark")
    if mark.instrument != schedule.instrument:
        raise ValueError("mark and schedule instrument differ")
    if mark.known_ns > cutoff_ns or mark.event_ns > cutoff_ns:
        return Threshold("missing_mark", reason="mark_not_known_at_cutoff")
    if cutoff_ns - mark.event_ns > max_mark_age_ns:
        return Threshold("stale_mark")
    q, e, margin = position.size_base, position.entry, position.collateral_quote
    sign = 1 if position.side == "long" else -1
    current = schedule.tier_at(q * mark.price)
    if current is None:
        return Threshold("unsupported", reason="current_notional_outside_schedule")
    index, tier = current
    equity = margin + sign * q * (mark.price - e)
    maintenance = (
        tier.rate + position.closing_reserve_rate
    ) * q * mark.price - tier.deduction
    if equity <= maintenance:
        return Threshold(
            "already_breached",
            tier_index=index,
            reason="known_mark_equity_at_or_below_requirement",
        )
    for index, tier in enumerate(schedule.tiers):
        root = (sign * q * e - margin - tier.deduction) / (
            q * (sign - tier.rate - position.closing_reserve_rate)
        )
        if root > 0 and tier.contains(q * root):
            proximity = 10_000 * sign * (mark.price - root) / mark.price
            return Threshold("threshold", root, index, proximity)
    # A complete floor down to zero proves this limited long model has no
    # positive trigger; a truncated schedule does not license that conclusion.
    if sign == 1 and schedule.tiers[0].lower == 0 and margin >= q * e:
        return Threshold("no_positive_root")
    return Threshold("unsupported", reason="root_outside_supported_schedule")


@dataclass(frozen=True)
class PriceTimeGrid:
    price_origin: Fraction
    price_width: Fraction
    price_count: int
    time_origin_ns: int
    time_step_ns: int

    def __post_init__(self) -> None:
        _fraction_fields(self, "price_origin", "price_width")
        _clock(self.time_origin_ns)
        if self.price_origin < 0 or self.price_width <= 0:
            raise ValueError("invalid price grid")
        if type(self.price_count) is not int or self.price_count <= 0:
            raise ValueError("positive integer price count required")
        if type(self.time_step_ns) is not int or self.time_step_ns <= 0:
            raise ValueError("positive integer time step required")

    def price_index(self, price: Fraction) -> int | None:
        index = (price - self.price_origin) // self.price_width
        return index if 0 <= index < self.price_count else None

    def snapshot_end(self, cutoff_ns: int) -> int:
        _clock(cutoff_ns)
        if (
            cutoff_ns < self.time_origin_ns
            or (cutoff_ns - self.time_origin_ns) % self.time_step_ns
        ):
            raise ValueError("snapshot cutoff must be a declared grid boundary")
        return cutoff_ns + self.time_step_ns

    def projection(self) -> dict:
        return {
            "price_origin": str(self.price_origin),
            "price_width": str(self.price_width),
            "price_count": str(self.price_count),
            "time_origin_ns": str(self.time_origin_ns),
            "time_step_ns": str(self.time_step_ns),
            "boundary": "[low,high)",
        }


def _bins_projection(
    bins: dict[tuple[str, int], Fraction], grid: PriceTimeGrid
) -> list[dict]:
    return [
        {
            "margin_mode": mode,
            "price_index": str(index),
            "price_low": str(grid.price_origin + index * grid.price_width),
            "price_high": str(grid.price_origin + (index + 1) * grid.price_width),
            "base_size": str(size),
        }
        for (mode, index), size in sorted(bins.items())
    ]


@dataclass(frozen=True)
class Cohort:
    """Predeclared opaque member keys; public output never publishes those keys."""

    label: str
    instrument: Instrument
    members: frozenset[tuple[str, PositionSide]]
    source: str
    provenance: str

    def __post_init__(self) -> None:
        if not self.label or not self.source or not self.provenance or not self.members:
            raise ValueError("declared cohort scope and provenance required")
        for member, side in self.members:
            if not member:
                raise ValueError("empty cohort member")
            _side(side)


@dataclass(frozen=True)
class ReportedPosition:
    member: str
    side: PositionSide
    observed_ns: int
    known_ns: int
    size: Fraction | None
    liquidation_price: Fraction | None
    margin_mode: Literal["isolated", "cross", "portfolio"]
    quantity_unit: Literal["base", "contracts"] = "base"

    def __post_init__(self) -> None:
        _side(self.side)
        _clock(self.observed_ns)
        _clock(self.known_ns)
        _fraction_fields(self, "size", "liquidation_price")
        if not self.member or (self.size is not None and self.size < 0):
            raise ValueError("invalid reported member or size")
        if self.liquidation_price is not None and self.liquidation_price < 0:
            raise ValueError("negative reported threshold")
        if self.margin_mode not in ("isolated", "cross", "portfolio"):
            raise ValueError("invalid reported margin mode")
        if self.quantity_unit not in ("base", "contracts"):
            raise ValueError("unknown quantity unit")


def reported_snapshot(
    cohort: Cohort,
    states: Sequence[ReportedPosition],
    *,
    cutoff_ns: int,
    max_age_ns: int,
    grid: PriceTimeGrid,
) -> dict:
    """Exact source-reported thresholds only, no substitution with model roots.

    A null size is unknown, never zero. Stale last-known size is a separate
    historical reservoir, never current inventory or a coverage denominator.
    """
    _clock(max_age_ns)
    end_ns = grid.snapshot_end(cutoff_ns)
    latest: dict[tuple[str, PositionSide], ReportedPosition] = {}
    for candidate in states:
        position_key = (candidate.member, candidate.side)
        if position_key not in cohort.members:
            raise ValueError("reported position outside declared cohort")
        if candidate.known_ns > cutoff_ns or candidate.observed_ns > cutoff_ns:
            continue
        previous = latest.get(position_key)
        rank = (candidate.observed_ns, candidate.known_ns)
        if (
            previous is not None
            and rank == (previous.observed_ns, previous.known_ns)
            and previous != candidate
        ):
            raise ValueError("ambiguous same-vintage reported state")
        if previous is None or rank > (previous.observed_ns, previous.known_ns):
            latest[position_key] = candidate
    sides = {}
    for side in ("long", "short"):
        counts = {
            name: 0
            for name in (
                "members",
                "missing_state",
                "missing_size",
                "stale",
                "unsupported_units",
                "zero_position",
                "null_threshold",
                "zero_threshold",
                "cross",
                "portfolio",
            )
        }
        mass = {
            name: ZERO
            for name in (
                "located_isolated",
                "located_cross",
                "located_portfolio",
                "out_of_grid",
                "null_threshold",
                "zero_threshold",
            )
        }
        bins: dict[tuple[str, int], Fraction] = {}
        eligible = ZERO
        last_known_stale = ZERO
        known_threshold = ZERO
        for member, member_side in sorted(cohort.members):
            if member_side != side:
                continue
            counts["members"] += 1
            state = latest.get((member, member_side))
            if state is None:
                counts["missing_state"] += 1
                continue
            if state.margin_mode in ("cross", "portfolio"):
                counts[state.margin_mode] += 1
            if state.size is None:
                counts["missing_size"] += 1
            if not cohort.instrument.linear_base or state.quantity_unit != "base":
                counts["unsupported_units"] += 1
                continue
            if cutoff_ns - state.observed_ns > max_age_ns:
                counts["stale"] += 1
                if state.size is not None:
                    last_known_stale += state.size
                continue
            if state.size is None:
                continue
            q = state.size
            eligible += q
            if q == 0:
                counts["zero_position"] += 1
                continue
            price = state.liquidation_price
            if price is None:
                counts["null_threshold"] += 1
                mass["null_threshold"] += q
            elif price == 0:
                # Native zero may be a venue sentinel; never turn it into a
                # positive trigger or silently call it a null/zero position.
                counts["zero_threshold"] += 1
                mass["zero_threshold"] += q
            else:
                known_threshold += q
                index = grid.price_index(price)
                if index is None:
                    mass["out_of_grid"] += q
                else:
                    mass[f"located_{state.margin_mode}"] += q
                    bin_key = (state.margin_mode, index)
                    bins[bin_key] = bins.get(bin_key, ZERO) + q
        if sum(mass.values(), ZERO) != eligible:
            raise ValueError("reported base inventory partition failed")
        incomplete = any(
            counts[name]
            for name in ("missing_state", "missing_size", "stale", "unsupported_units")
        )
        sides[side] = {
            "status": "incomplete_cohort" if incomplete else "known_cohort",
            "counts": {name: str(value) for name, value in counts.items()},
            "eligible_known_base": str(eligible),
            "known_threshold_base": str(known_threshold),
            "threshold_coverage": None
            if eligible == 0
            else str(known_threshold / eligible),
            "partition_base": {name: str(value) for name, value in mass.items()},
            "excluded_last_reported_stale_base": str(last_known_stale),
            "bins": _bins_projection(bins, grid),
        }
    return {
        "lane": "reported_cohort",
        "label": "SOURCE-REPORTED / coverage-limited",
        "scope": cohort.label,
        "source": cohort.source,
        "provenance": cohort.provenance,
        "instrument": cohort.instrument.projection(),
        "quantity_unit": cohort.instrument.base,
        "start_ns": str(cutoff_ns),
        "end_ns": str(end_ns),
        "grid": grid.projection(),
        "sides": sides,
        "marketwide_quantity": None,
        "assumptions": [
            "Only fresh latest known states of the predeclared cohort are eligible.",
            "Cross/portfolio bins are conditional account-wide source estimates, not isolated roots.",
            "Null, zero-threshold, missing-size and stale states are distinct.",
            "No population expansion; do not sum stocks across time or sides.",
        ],
    }


@dataclass(frozen=True)
class ScenarioLot:
    lot_id: str
    side: PositionSide
    created_ns: int
    size_base: Fraction
    entry: Fraction | None
    collateral_quote: Fraction | None
    closing_reserve_rate: Fraction
    margin_mode: Literal["isolated", "cross", "portfolio"] = "isolated"

    def __post_init__(self) -> None:
        _side(self.side)
        _clock(self.created_ns)
        _fraction_fields(
            self, "size_base", "entry", "collateral_quote", "closing_reserve_rate"
        )
        if not self.lot_id or self.size_base < 0 or self.closing_reserve_rate < 0:
            raise ValueError("invalid synthetic account lot")
        if self.entry is not None and self.entry <= 0:
            raise ValueError("entry must be positive or explicitly unknown")
        if self.margin_mode not in ("isolated", "cross", "portfolio"):
            raise ValueError("invalid synthetic margin mode")


@dataclass(frozen=True)
class ScenarioInventory:
    scenario_id: str
    instrument: Instrument
    population: str
    cutoff_ns: int
    known_ns: int
    input_vintage: str
    oi_base: Fraction
    lots: tuple[ScenarioLot, ...]
    assumptions: tuple[str, ...]

    def __post_init__(self) -> None:
        _clock(self.cutoff_ns)
        _clock(self.known_ns)
        if self.known_ns < self.cutoff_ns:
            raise ValueError("inventory cannot be known before its state cutoff")
        _fraction_fields(self, "oi_base")
        if not all(
            (self.scenario_id, self.population, self.input_vintage, self.assumptions)
        ):
            raise ValueError(
                "scenario identity, data vintage and explicit priors required"
            )
        if not self.instrument.linear_base or self.oi_base < 0:
            raise ValueError(
                "hypothetical inventory requires nonnegative linear base OI"
            )
        ids = set()
        sums = {"long": ZERO, "short": ZERO}
        for lot in self.lots:
            if lot.lot_id in ids or lot.created_ns > self.cutoff_ns:
                raise ValueError("duplicate lot ID or future lot")
            ids.add(lot.lot_id)
            sums[lot.side] += lot.size_base
        if any(value != self.oi_base for value in sums.values()):
            raise ValueError(
                "each side must conserve one-sided OI, including unknown-entry reservoirs"
            )


@dataclass(frozen=True)
class TurnoverInterval:
    instrument: Instrument
    population: str
    start_ns: int
    end_ns: int
    known_ns: int
    oi_start_base: Fraction
    oi_end_base: Fraction
    turnover_base: Fraction
    input_vintage: str
    complete: bool
    oi_convention: str = "one_side"
    turnover_convention: str = "each_trade_once"
    interval_kind: str = "fixed"

    def __post_init__(self) -> None:
        for value in (self.start_ns, self.end_ns, self.known_ns):
            _clock(value)
        _fraction_fields(self, "oi_start_base", "oi_end_base", "turnover_base")
        if (
            not self.instrument.linear_base
            or not self.population
            or not self.input_vintage
        ):
            raise ValueError("matched linear instrument/population/vintage required")
        if self.end_ns <= self.start_ns or self.known_ns < self.end_ns:
            raise ValueError("invalid completed interval")
        if (
            self.complete is not True
            or self.oi_convention != "one_side"
            or self.turnover_convention != "each_trade_once"
            or self.interval_kind != "fixed"
        ):
            raise ValueError(
                "complete fixed interval, one-side OI and once-counted turnover required"
            )
        if min(self.oi_start_base, self.oi_end_base, self.turnover_base) < 0:
            raise ValueError("OI and turnover must be nonnegative")
        if self.turnover_base < abs(self.oi_end_base - self.oi_start_base):
            raise ValueError("turnover cannot support the OI change")


@dataclass(frozen=True)
class FlowAllocation:
    paired_closings: Fraction
    long_transfers: Fraction

    def __post_init__(self) -> None:
        _fraction_fields(self, "paired_closings", "long_transfers")
        if self.paired_closings < 0 or self.long_transfers < 0:
            raise ValueError("flow allocations must be nonnegative")

    def resolve(self, interval: TurnoverInterval) -> dict[str, Fraction]:
        delta = interval.oi_end_base - interval.oi_start_base
        d = self.paired_closings
        u = d + delta
        x_long = self.long_transfers
        x_short = interval.turnover_base - u - d - x_long
        if min(u, d, x_long, x_short) < 0:
            raise ValueError("allocation incompatible with OI/turnover constraints")
        if max(d + x_long, d + x_short) > interval.oi_start_base:
            raise ValueError(
                "close-before-open allocation exceeds pre-interval inventory"
            )
        return {
            "paired_openings": u,
            "paired_closings": d,
            "long_transfers": x_long,
            "short_transfers": x_short,
        }


def advance_inventory(
    inventory: ScenarioInventory,
    interval: TurnoverInterval,
    allocation: FlowAllocation,
    *,
    entrants: Sequence[ScenarioLot],
    scenario_id: str,
    assumptions: tuple[str, ...],
) -> ScenarioInventory:
    """Explicit prior, FIFO closures then entrants; no mark-implied executions.

    Partial closure retains collateral proportionally. Each lot is a synthetic
    account: tiering is never applied to an aggregate price/leverage bin.
    """
    if (
        inventory.instrument != interval.instrument
        or inventory.population != interval.population
        or inventory.cutoff_ns != interval.start_ns
        or inventory.oi_base != interval.oi_start_base
    ):
        raise ValueError("inventory and flow scope/endpoints do not match")
    if inventory.known_ns > interval.known_ns:
        raise ValueError("interval cutoff cannot backdate prior inventory knowledge")
    if not assumptions:
        raise ValueError(
            "entry/collateral and flow-allocation assumptions must be explicit"
        )
    flows = allocation.resolve(interval)
    d, u = flows["paired_closings"], flows["paired_openings"]
    transfers = {"long": flows["long_transfers"], "short": flows["short_transfers"]}
    ids = {lot.lot_id for lot in inventory.lots}
    entered = {"long": ZERO, "short": ZERO}
    for lot in entrants:
        if lot.lot_id in ids or lot.created_ns != interval.end_ns:
            raise ValueError(
                "entrants need distinct IDs and creation at interval cutoff"
            )
        ids.add(lot.lot_id)
        entered[lot.side] += lot.size_base
    if any(entered[side] != u + transfers[side] for side in entered):
        raise ValueError("entrant sizes do not match the chosen opening allocation")
    survivors = []
    for side in ("long", "short"):
        remaining = d + transfers[side]
        for lot in sorted(
            (lot for lot in inventory.lots if lot.side == side),
            key=lambda lot: (lot.created_ns, lot.lot_id),
        ):
            closed = min(remaining, lot.size_base)
            remaining -= closed
            size = lot.size_base - closed
            if size == 0:
                continue
            if closed == 0:
                survivors.append(lot)
            else:
                collateral = (
                    None
                    if lot.collateral_quote is None
                    else lot.collateral_quote * size / lot.size_base
                )
                survivors.append(
                    replace(lot, size_base=size, collateral_quote=collateral)
                )
        if remaining:
            raise ValueError("closure exceeds available side inventory")
    flow_description = ", ".join(f"{key}={value} base" for key, value in flows.items())
    return ScenarioInventory(
        scenario_id,
        inventory.instrument,
        inventory.population,
        interval.end_ns,
        interval.known_ns,
        interval.input_vintage,
        interval.oi_end_base,
        tuple(survivors) + tuple(entrants),
        inventory.assumptions
        + assumptions
        + (
            flow_description,
            "FIFO by creation cutoff then lot ID; proportional collateral retention.",
            "Close pre-interval lots before adding entrants; within-interval entrant churn excluded.",
        ),
    )


def hypothetical_snapshot(
    inventory: ScenarioInventory,
    *,
    schedule: TierSchedule,
    mark: Mark | None,
    cutoff_ns: int,
    max_mark_age_ns: int,
    grid: PriceTimeGrid,
    proximity_bps: Exact = "600",
) -> dict:
    """Separate exact price×time histogram per explicitly assumed inventory."""
    end_ns = grid.snapshot_end(cutoff_ns)
    _clock(max_mark_age_ns)
    distance = exact(proximity_bps)
    if distance < 0:
        raise ValueError("adverse proximity band must be nonnegative")
    if inventory.instrument != schedule.instrument:
        raise ValueError("scenario and schedule instrument mismatch")
    if inventory.known_ns > cutoff_ns or inventory.cutoff_ns > cutoff_ns:
        raise ValueError("scenario inventory not known at snapshot cutoff")
    if schedule.known_ns > cutoff_ns:
        raise ValueError("schedule not known at snapshot cutoff")
    if mark is not None:
        if mark.instrument != inventory.instrument:
            raise ValueError("mark and scenario instrument mismatch")
        if mark.known_ns > cutoff_ns or mark.event_ns > cutoff_ns:
            raise ValueError("mark not known at snapshot cutoff")
    # A later publication may render only from its known time, never backdate
    # its historical state. Its state time remains explicit in the projection.
    sides = {}
    for side in ("long", "short"):
        bins: dict[tuple[str, int], Fraction] = {}
        partition = {
            name: ZERO
            for name in (
                "located",
                "unknown_entry_or_collateral",
                "unsupported_margin",
                "unsupported",
                "no_positive_root",
                "already_breached",
                "out_of_grid",
                "missing_mark",
                "stale_mark",
            )
        }
        near = ZERO
        rows = []
        for lot in inventory.lots:
            if lot.side != side:
                continue
            if lot.size_base == 0:
                threshold = Threshold("zero_position")
            elif lot.margin_mode != "isolated":
                threshold = Threshold(
                    "unsupported_margin", reason="account_wide_risk_not_modeled"
                )
            elif lot.entry is None or lot.collateral_quote is None:
                threshold = Threshold("unknown_entry_or_collateral")
            else:
                threshold = solve_threshold(
                    IsolatedPosition(
                        side,
                        lot.size_base,
                        lot.entry,
                        lot.collateral_quote,
                        lot.closing_reserve_rate,
                        lot.margin_mode,
                    ),
                    schedule=schedule,
                    mark=mark,
                    cutoff_ns=cutoff_ns,
                    max_mark_age_ns=max_mark_age_ns,
                )
            if threshold.status == "threshold":
                price = threshold.price
                adverse_bps = threshold.adverse_bps
                # Successful roots always include price and signed proximity.
                assert price is not None and adverse_bps is not None
                index = grid.price_index(price)
                if index is None:
                    partition["out_of_grid"] += lot.size_base
                else:
                    partition["located"] += lot.size_base
                    key = ("isolated", index)
                    bins[key] = bins.get(key, ZERO) + lot.size_base
                if 0 <= adverse_bps <= distance:
                    near += lot.size_base
            elif threshold.status != "zero_position":
                partition[threshold.status] += lot.size_base
            rows.append(
                {
                    "synthetic_lot_id": lot.lot_id,
                    "base_size": str(lot.size_base),
                    "created_ns": str(lot.created_ns),
                    "margin_mode": lot.margin_mode,
                    "entry": None if lot.entry is None else str(lot.entry),
                    "collateral_quote": None
                    if lot.collateral_quote is None
                    else str(lot.collateral_quote),
                    "closing_reserve_rate": str(lot.closing_reserve_rate),
                    "threshold": threshold.projection(),
                }
            )
        if sum(partition.values(), ZERO) != inventory.oi_base:
            raise ValueError("hypothetical side base-mass conservation failed")
        sides[side] = {
            "assumed_base": str(inventory.oi_base),
            "partition_base": {name: str(value) for name, value in partition.items()},
            "within_adverse_bps_base": str(near),
            "bins": _bins_projection(bins, grid),
            "lots": rows,
        }
    return {
        "lane": "hypothetical",
        "label": "HYPOTHETICAL / NON-IDENTIFIED / prior-conditional",
        "scenario_id": inventory.scenario_id,
        "instrument": inventory.instrument.projection(),
        "population": inventory.population,
        "input_vintage": inventory.input_vintage,
        "inventory_state_ns": str(inventory.cutoff_ns),
        "inventory_known_ns": str(inventory.known_ns),
        "start_ns": str(cutoff_ns),
        "end_ns": str(end_ns),
        "grid": grid.projection(),
        "quantity_unit": f"hypothetical {inventory.instrument.base}",
        "oi_one_side_base": str(inventory.oi_base),
        "proximity_bps": str(distance),
        "mark": None if mark is None else mark.projection(),
        "schedule": schedule.projection(),
        "sides": sides,
        "assumptions": list(inventory.assumptions)
        + [
            "Frozen size, entry and isolated collateral, after already-settled costs.",
            "Closing reserve is explicit and must not duplicate settled costs or venue reserves.",
            "Continuous nondecreasing maintenance tiers; tier membership evaluated at exact root.",
            "Mark crossings classify risk but never execute or remove inventory.",
            "Stocks are nonadditive across time, sides, scenarios and observation lanes.",
            "OI and turnover do not identify these accounts, entries, collateral or leverage.",
        ],
    }


def alternative_ranges(snapshots: Sequence[dict]) -> dict:
    """Sensitivity ranges of comparable alternative assumptions, never their sum."""
    if not snapshots:
        raise ValueError("at least one hypothetical alternative required")
    fields = (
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
    first = snapshots[0]
    ids = set()
    for snapshot in snapshots:
        if snapshot.get("lane") != "hypothetical":
            raise ValueError(
                "observed and reported lanes cannot be alternative scenarios"
            )
        if any(snapshot[field] != first[field] for field in fields):
            raise ValueError("incompatible scenario scopes, facts, times or grids")
        if snapshot["scenario_id"] in ids:
            raise ValueError("alternative scenario IDs must be distinct")
        ids.add(snapshot["scenario_id"])
    sides = {}
    for side in ("long", "short"):
        near = [
            exact(snapshot["sides"][side]["within_adverse_bps_base"])
            for snapshot in snapshots
        ]
        indexes = sorted(
            {
                int(cell["price_index"])
                for snapshot in snapshots
                for cell in snapshot["sides"][side]["bins"]
            }
        )
        maps = [
            {
                int(cell["price_index"]): exact(cell["base_size"])
                for cell in snapshot["sides"][side]["bins"]
            }
            for snapshot in snapshots
        ]
        partitions = first["sides"][side]["partition_base"]
        partition_ranges = {}
        for name in partitions:
            values = [
                exact(snapshot["sides"][side]["partition_base"][name])
                for snapshot in snapshots
            ]
            partition_ranges[name] = {"min": str(min(values)), "max": str(max(values))}
        sides[side] = {
            "within_adverse_bps_base": {"min": str(min(near)), "max": str(max(near))},
            "partition_ranges_base": partition_ranges,
            "bins": [
                {
                    "price_index": str(index),
                    "min_base": str(min(mapping.get(index, ZERO) for mapping in maps)),
                    "max_base": str(max(mapping.get(index, ZERO) for mapping in maps)),
                }
                for index in indexes
            ],
        }
    return {
        "lane": "hypothetical_alternatives",
        "label": "Sensitivity ranges, not confidence intervals",
        "scenario_ids": [snapshot["scenario_id"] for snapshot in snapshots],
        "instrument": first["instrument"],
        "start_ns": first["start_ns"],
        "end_ns": first["end_ns"],
        "grid": first["grid"],
        "sides": sides,
        "additive": False,
        "assumptions": [
            {
                "scenario_id": snapshot["scenario_id"],
                "assumptions": snapshot["assumptions"],
                "schedule": snapshot["schedule"],
            }
            for snapshot in snapshots
        ],
    }
