"""Pure, bounded flow arithmetic. No acquisition, clock sampling or storage access.

All intervals are half open. FULL refers only to the frozen declared population
and its supplied completeness procedure, never the universe of exchange trades.
Fractions preserve inverse-contract arithmetic and do not depend on Decimal context.
"""

from dataclasses import dataclass, fields, is_dataclass
from heapq import heappop, heappush
from decimal import Decimal
from fractions import Fraction
from typing import Iterable, Literal, Mapping


Exact = Fraction | Decimal | int | str
Side = Literal["buy", "sell", "unknown"]


def exact(value: Exact) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, (Fraction, Decimal, int, str)):
        raise ValueError("an exact number, not float/bool, is required")
    try:
        return Fraction(value)
    except (ValueError, OverflowError, ZeroDivisionError) as exc:
        raise ValueError("invalid finite exact number") from exc


def _ns(value: int) -> None:
    if type(value) is not int or value < 0:
        raise ValueError("nonnegative integer nanoseconds required")


@dataclass(frozen=True)
class Limits:
    max_members: int = 32
    max_bins: int = 4096
    max_rows: int = 250_000

    def __post_init__(self):
        if any(
            type(v) is not int or v <= 0
            for v in (self.max_members, self.max_bins, self.max_rows)
        ):
            raise ValueError("positive resource caps required")


@dataclass(frozen=True)
class Member:
    id: str
    source: str
    venue: str
    family: str
    instrument: str
    leg: Literal["spot", "perp"]
    representation: Literal["trades", "aggTrades", "1m"]
    base: str
    quote: str
    native_unit: str
    valuation: Literal["base", "linear", "inverse", "unsupported"]
    multiplier: Fraction
    valid_from_ns: int
    valid_to_ns: int
    known_ns: int
    metadata_ref: str
    rpi_policy: Literal["all", "normal", "rpi"] = "all"
    product: str = "crypto"
    excluded_reason: str | None = None

    def __post_init__(self):
        for value in (self.valid_from_ns, self.valid_to_ns, self.known_ns):
            _ns(value)
        if self.valid_to_ns <= self.valid_from_ns:
            raise ValueError("invalid metadata validity")
        if not all(
            (
                self.id,
                self.source,
                self.venue,
                self.family,
                self.instrument,
                self.base,
                self.quote,
                self.native_unit,
                self.metadata_ref,
            )
        ):
            raise ValueError("explicit identity, units and metadata evidence required")
        if self.leg not in ("spot", "perp") or self.representation not in (
            "trades",
            "aggTrades",
            "1m",
        ):
            raise ValueError("unsupported leg/representation")
        if self.rpi_policy not in ("all", "normal", "rpi"):
            raise ValueError("unsupported RPI population")
        if self.valuation not in ("base", "linear", "inverse", "unsupported"):
            raise ValueError("unsupported valuation")
        object.__setattr__(self, "multiplier", exact(self.multiplier))
        if self.multiplier <= 0:
            raise ValueError("positive verified multiplier required")

    @property
    def population(self) -> tuple[str, str, str, str]:
        # Source/representation/RPI filters are NOT independent executions.
        return self.venue, self.family, self.instrument, self.leg

    @property
    def exclusion(self) -> str | None:
        if self.excluded_reason:
            return self.excluded_reason
        if self.product != "crypto":
            return "unsupported_underlying_product"
        if self.valuation == "unsupported":
            return "unsupported_contract_valuation"
        return None


@dataclass(frozen=True)
class Membership:
    id: str
    members: tuple[Member, ...]
    anchor_ns: int
    known_ns: int
    base: str
    limits: Limits = Limits()

    # Event-time metadata anchor, mandatory when the feature anchor is a
    # receive-clock value. No comparison between those clocks is inferred.
    metadata_at_ns: int | None = None

    def __post_init__(self):
        _ns(self.anchor_ns)
        _ns(self.known_ns)
        metadata_at = (
            self.anchor_ns if self.metadata_at_ns is None else self.metadata_at_ns
        )
        _ns(metadata_at)
        object.__setattr__(self, "members", tuple(self.members))
        if (
            not self.id
            or not self.base
            or not self.members
            or len(self.members) > self.limits.max_members
        ):
            raise ValueError("invalid or oversized immutable membership")
        if len({m.id for m in self.members}) != len(self.members):
            raise ValueError("duplicate member")
        if len({m.population for m in self.members}) != len(self.members):
            raise ValueError(
                "duplicate execution population: select one canonical representation"
            )
        for member in self.members:
            if member.known_ns > self.known_ns:
                raise ValueError("metadata not known at membership freeze")
            if not member.valid_from_ns <= metadata_at < member.valid_to_ns:
                raise ValueError("metadata not valid at anchor")
            if not member.exclusion and member.base != self.base:
                raise ValueError("incomparable base units")


@dataclass(frozen=True)
class Amounts:
    buy: Fraction = Fraction(0)
    sell: Fraction = Fraction(0)
    unknown: Fraction = Fraction(0)

    def __post_init__(self):
        for field in ("buy", "sell", "unknown"):
            value = exact(getattr(self, field))
            if value < 0:
                raise ValueError("negative gross flow")
            object.__setattr__(self, field, value)

    def __add__(self, other: "Amounts") -> "Amounts":
        return Amounts(
            self.buy + other.buy, self.sell + other.sell, self.unknown + other.unknown
        )

    def scale(self, rate: Fraction) -> "Amounts":
        return Amounts(self.buy * rate, self.sell * rate, self.unknown * rate)

    @property
    def known_net(self) -> Fraction:
        return self.buy - self.sell

    @property
    def gross(self) -> Fraction:
        return self.buy + self.sell + self.unknown

    @property
    def strict_net(self) -> Fraction | None:
        return self.known_net if self.unknown == 0 else None

    @property
    def bounds(self) -> tuple[Fraction, Fraction]:
        return self.known_net - self.unknown, self.known_net + self.unknown

    @property
    def imbalance(self) -> Fraction | None:
        return self.known_net / self.gross if self.unknown == 0 and self.gross else None

    @property
    def sign_coverage(self) -> Fraction | None:
        return (self.buy + self.sell) / self.gross if self.gross else None


def _signed(quantity: Fraction, side: Side) -> Amounts:
    if side == "buy":
        return Amounts(buy=quantity)
    if side == "sell":
        return Amounts(sell=quantity)
    return Amounts(unknown=quantity)


@dataclass(frozen=True)
class Observation:
    member_id: str
    identity: str
    event_ns: int
    known_ns: int
    quantity: Fraction
    price: Fraction
    side: Side
    provenance: str
    evidence: Literal["archive_event_order", "arrival_only", "native_delivery"]
    receive_ns: int | None = None
    clock: str | None = None
    first_id: str | None = None
    last_id: str | None = None
    excluded_reason: str | None = None

    def __post_init__(self):
        _ns(self.event_ns)
        _ns(self.known_ns)
        if self.receive_ns is not None:
            _ns(self.receive_ns)
        if not self.member_id or not self.identity or not self.provenance:
            raise ValueError("observation identity/provenance required")
        if self.side not in ("buy", "sell", "unknown"):
            raise ValueError("invalid aggressor side")
        if self.evidence not in (
            "archive_event_order",
            "arrival_only",
            "native_delivery",
        ):
            raise ValueError("invalid time evidence")
        if self.evidence == "archive_event_order" and (
            self.receive_ns is not None or self.clock is not None
        ):
            raise ValueError("archive does not provide receipt clocks")
        if self.evidence != "archive_event_order" and (
            self.receive_ns is None or not self.clock
        ):
            raise ValueError("arrival evidence requires its actual receive clock")
        object.__setattr__(self, "quantity", exact(self.quantity))
        object.__setattr__(self, "price", exact(self.price))
        if self.quantity < 0 or self.price <= 0:
            raise ValueError("nonnegative size and positive price required")
        if (self.first_id is None) != (self.last_id is None):
            raise ValueError("incomplete aggregate component bounds")
        if (
            self.first_id is not None
            and self.last_id is not None
            and int(self.first_id) > int(self.last_id)
        ):
            raise ValueError("inverted aggregate component bounds")

    @property
    def economics(self) -> tuple:
        return (
            self.event_ns,
            self.quantity,
            self.price,
            self.side,
            self.first_id,
            self.last_id,
            self.excluded_reason,
        )


@dataclass(frozen=True)
class DeliveryTransaction:
    """A supplied real, admitted owner transaction, not a sensor arrival batch."""

    scope: str
    clock: str
    cursor: int
    completed_ns: int
    expected_count: int
    receipts: tuple[Observation, ...]
    provenance: str
    complete: bool
    admitted: bool

    def __post_init__(self):
        _ns(self.cursor)
        _ns(self.completed_ns)
        object.__setattr__(self, "receipts", tuple(self.receipts))
        if self.complete is not True or self.admitted is not True:
            raise ValueError(
                "only complete admitted delivery transactions are eligible"
            )
        if not self.scope or not self.clock or not self.provenance:
            raise ValueError("real delivery scope, clock and evidence required")
        if type(self.expected_count) is not int or self.expected_count != len(
            self.receipts
        ):
            raise ValueError("incomplete transaction payload")
        for receipt in self.receipts:
            if receipt.evidence != "native_delivery" or receipt.clock != self.clock:
                raise ValueError(
                    "sensor/archive arrivals are not owner delivery evidence"
                )
            if receipt.known_ns > self.completed_ns:
                raise ValueError("transaction completes before receipt knowledge")


@dataclass(frozen=True)
class Coverage:
    member_id: str
    start_ns: int
    end_ns: int
    known_ns: int
    status: Literal["full", "partial", "unknown", "gap"]
    procedure: str
    provenance: str
    basis: Literal["event", "receive"] = "event"
    clock: str | None = None

    def __post_init__(self):
        for value in (self.start_ns, self.end_ns, self.known_ns):
            _ns(value)
        if self.end_ns <= self.start_ns or self.status not in (
            "full",
            "partial",
            "unknown",
            "gap",
        ):
            raise ValueError("invalid coverage interval/status")
        if not self.procedure or not self.provenance or not self.member_id:
            raise ValueError("named completeness procedure and evidence required")
        if self.basis not in ("event", "receive") or (
            self.basis == "receive" and not self.clock
        ):
            raise ValueError("invalid coverage clock")


@dataclass(frozen=True)
class FlowBin:
    """One disjoint, already aggregated physical archive SQL bin.

    B/S/U are sums, not mean-price approximations. Quote sums must be actual
    sum(price * base_quantity); None means unavailable. One row per member/bin;
    upstream partitions must first be deduplicated/reconciled by their manifest.
    """

    member_id: str
    start_ns: int
    end_ns: int
    known_ns: int
    native: Amounts
    base: Amounts | None
    quote: Amounts | None
    provenance: tuple[str, ...]
    evidence: str = "archive_event_order"

    def __post_init__(self):
        for value in (self.start_ns, self.end_ns, self.known_ns):
            _ns(value)
        object.__setattr__(self, "provenance", tuple(self.provenance))
        if self.end_ns <= self.start_ns or not self.member_id or not self.provenance:
            raise ValueError("invalid physical bin")
        if self.evidence != "archive_event_order":
            raise ValueError("pre-aggregated input is archive event-time evidence only")
        for amounts in (self.base, self.quote):
            if amounts is not None and any(
                (getattr(self.native, side) == 0) != (getattr(amounts, side) == 0)
                for side in ("buy", "sell", "unknown")
            ):
                raise ValueError(
                    "physical B/S/U sign populations disagree across units"
                )


@dataclass(frozen=True)
class NativeRow:
    membership_id: str
    member_id: str
    start_ns: int
    end_ns: int
    cutoff_ns: int
    basis: str
    clock: str | None
    native_unit: str
    base_unit: str
    quote_unit: str
    native: Amounts
    base: Amounts | None
    quote: Amounts | None
    observed: bool
    coverage: str
    eligible: bool
    reasons: tuple[str, ...]
    evidence: tuple[str, ...]
    provenance: tuple[str, ...]
    member: Member
    delivery_scope: str | None = None
    delivery_highwater: int | None = None


@dataclass(frozen=True)
class FX:
    source_unit: str
    target_unit: str
    rate: Fraction
    valid_from_ns: int
    valid_to_ns: int
    known_ns: int
    max_age_ns: int
    source: str
    convention: str
    path: tuple[str, ...]

    def __post_init__(self):
        for value in (
            self.valid_from_ns,
            self.valid_to_ns,
            self.known_ns,
            self.max_age_ns,
        ):
            _ns(value)
        object.__setattr__(self, "rate", exact(self.rate))
        object.__setattr__(self, "path", tuple(self.path))
        if self.rate <= 0 or self.valid_to_ns <= self.valid_from_ns:
            raise ValueError("invalid FX rate/validity")
        if (
            not self.source
            or not self.convention
            or not self.path
            or not self.source_unit
            or not self.target_unit
        ):
            raise ValueError("FX source, direction, convention and path required")


@dataclass(frozen=True)
class Reset:
    at_ns: int
    known_ns: int
    provenance: str

    def __post_init__(self):
        _ns(self.at_ns)
        _ns(self.known_ns)
        if not self.provenance:
            raise ValueError("reset evidence required")


def _bounded(values: Iterable, limit: int):
    for index, value in enumerate(values):
        if index >= limit:
            raise ValueError("flow input resource cap exceeded")
        yield value


def compute_native_rows(
    membership: Membership,
    observations: Iterable[Observation] = (),
    *,
    start_ns: int,
    end_ns: int,
    step_ns: int,
    cutoff_ns: int,
    coverage: Iterable[Coverage] = (),
    bins: Iterable[FlowBin] = (),
    transactions: Iterable[DeliveryTransaction] = (),
    basis: Literal["event", "receive"] = "event",
    clock: str | None = None,
    delivery_scope: str | None = None,
    delivery_highwater: int | None = None,
) -> tuple[NativeRow, ...]:
    """Compute native lanes in O(input + members*bins), bounded independently.

    Receive bins require one explicitly shared clock. Delivery transactions retain
    supplied cursor order, never event-time sorting. Knowledge is the completed
    transaction time; standalone native-delivery claims are rejected.
    """
    for value in (start_ns, end_ns, cutoff_ns):
        _ns(value)
    if (
        type(step_ns) is not int
        or step_ns <= 0
        or end_ns <= start_ns
        or (end_ns - start_ns) % step_ns
    ):
        raise ValueError("a nonempty aligned fixed grid is required")
    if (end_ns - start_ns) // step_ns > membership.limits.max_bins:
        raise ValueError("flow bin cap exceeded")
    if cutoff_ns < membership.known_ns:
        raise ValueError("membership not known at cutoff")
    if basis not in ("event", "receive") or (basis == "receive" and not clock):
        raise ValueError("receive projection requires an explicit common clock")
    if basis == "receive" and membership.metadata_at_ns is None:
        raise ValueError(
            "receive membership requires an explicit event-time metadata anchor"
        )
    if (delivery_scope is None) != (delivery_highwater is None):
        raise ValueError("delivery scope and highwater must be specified together")
    if delivery_highwater is not None:
        _ns(delivery_highwater)
    members = {m.id: m for m in membership.members}
    count = 0

    def admit_member(member_id):
        nonlocal count
        count += 1
        if count > membership.limits.max_rows:
            raise ValueError("flow input resource cap exceeded")
        if member_id not in members:
            raise ValueError("unannounced basket member")

    def cell(time):
        return start_ns + ((time - start_ns) // step_ns) * step_ns

    # All state is bounded by the request caps. Conflicting IDs are removed from
    # arithmetic in every affected bin rather than selecting the last arrival.
    unique: dict[tuple[str, str], Observation] = {}
    conflicts: set[tuple[str, int]] = set()
    bad_ids: set[tuple[str, str]] = set()
    origins: dict[tuple[str, int], set[str]] = {}
    evidence: dict[tuple[str, int], set[str]] = {}
    reasons: dict[tuple[str, int], set[str]] = {}

    def ingest(
        row: Observation, known_ns: int, transaction_ref: str | None = None
    ) -> None:
        admit_member(row.member_id)
        if known_ns > cutoff_ns:
            return
        if members[row.member_id].representation == "1m":
            raise ValueError(
                "kline populations require physical volume bins, not trade receipts"
            )
        if basis == "event":
            time = row.event_ns
        else:
            if row.receive_ns is None or row.clock != clock:
                raise ValueError("incomparable/missing receive clock")
            time = row.receive_ns
        if start_ns <= time < end_ns:
            bin_key = (row.member_id, cell(time))
            origins.setdefault(bin_key, set()).add(row.provenance)
            if transaction_ref:
                origins[bin_key].add(transaction_ref)
            evidence.setdefault(bin_key, set()).add(row.evidence)
        key = (row.member_id, row.identity)
        previous = unique.get(key)
        if previous is not None and previous.economics != row.economics:
            old_time = previous.event_ns if basis == "event" else previous.receive_ns
            # Stored observations already passed the receive-clock admission.
            assert old_time is not None
            if start_ns <= old_time < end_ns:
                conflicts.add((row.member_id, cell(old_time)))
                origins.setdefault((row.member_id, cell(old_time)), set()).add(
                    row.provenance
                )
            bad_ids.add(key)
        if key in bad_ids:
            if start_ns <= time < end_ns:
                conflicts.add((row.member_id, cell(time)))
            return
        if previous is None:
            unique[key] = row

    for row in _bounded(observations, membership.limits.max_rows):
        if row.evidence == "native_delivery":
            raise ValueError(
                "native receipts require the complete admitted transaction"
            )
        ingest(row, row.known_ns)
    previous_cursor = -1
    previous_completed = -1
    transaction_clock = None
    admitted_highwater = None
    for tx in _bounded(transactions, membership.limits.max_rows):
        if delivery_scope is None or tx.scope != delivery_scope:
            raise ValueError("explicit matching delivery scope required")
        if tx.cursor <= previous_cursor or tx.completed_ns < previous_completed:
            raise ValueError("delivery cursor/completion order regressed")
        if transaction_clock is not None and transaction_clock != tx.clock:
            raise ValueError("delivery clock changed without a new scope")
        previous_cursor, previous_completed, transaction_clock = (
            tx.cursor,
            tx.completed_ns,
            tx.clock,
        )
        if tx.cursor > delivery_highwater or tx.completed_ns > cutoff_ns:
            continue
        admitted_highwater = tx.cursor
        for row in tx.receipts:
            ingest(row, tx.completed_ns, tx.provenance)

    totals: dict[tuple[str, int], tuple[Amounts, Amounts | None, Amounts | None]] = {}
    observed: set[tuple[str, int]] = set()
    for observation_key, row in unique.items():
        time = row.event_ns if basis == "event" else row.receive_ns
        # Every retained observation has a timestamp in the admitted basis.
        assert time is not None
        if not start_ns <= time < end_ns or observation_key in bad_ids:
            continue
        bin_key = (row.member_id, cell(time))
        member = members[row.member_id]
        if row.excluded_reason:
            reasons.setdefault(bin_key, set()).add(row.excluded_reason)
            continue
        native = _signed(row.quantity, row.side)
        if not member.valid_from_ns <= row.event_ns < member.valid_to_ns:
            base = quote = None
            reasons.setdefault(bin_key, set()).add("metadata_invalid_for_observation")
        elif member.exclusion:
            base = quote = None
        elif member.valuation == "inverse":
            quote = native.scale(member.multiplier)
            base = quote.scale(1 / row.price)
        elif member.valuation in ("base", "linear"):
            base = native.scale(member.multiplier)
            quote = base.scale(row.price)
        else:
            base = quote = None
        old = totals.get(bin_key)
        totals[bin_key] = (
            (native, base, quote)
            if old is None
            else (
                old[0] + native,
                old[1] + base if old[1] is not None and base is not None else None,
                old[2] + quote if old[2] is not None and quote is not None else None,
            )
        )
        observed.add(bin_key)

    physical_keys = set()
    for row in _bounded(bins, membership.limits.max_rows):
        admit_member(row.member_id)
        if row.known_ns > cutoff_ns or row.end_ns <= start_ns or row.start_ns >= end_ns:
            continue
        if basis != "event":
            raise ValueError("archive bins have no receive clock")
        if (
            row.start_ns < start_ns
            or row.end_ns > end_ns
            or row.end_ns - row.start_ns != step_ns
            or cell(row.start_ns) != row.start_ns
        ):
            raise ValueError("physical bin does not match exact query boundaries")
        bin_key = row.member_id, row.start_ns
        if bin_key in totals or bin_key in physical_keys or bin_key in origins:
            raise ValueError(
                "overlapping physical bins/receipts: choose one canonical input"
            )
        member = members[row.member_id]
        if member.valuation in ("base", "linear") and row.base != row.native.scale(
            member.multiplier
        ):
            raise ValueError("physical base sums contradict native units")
        if member.valuation == "inverse" and row.quote != row.native.scale(
            member.multiplier
        ):
            raise ValueError("physical quote sums contradict inverse units")
        if member.valuation == "unsupported" and (
            row.base is not None or row.quote is not None
        ):
            raise ValueError(
                "unsupported contracts cannot supply normalized physical sums"
            )
        physical_keys.add(bin_key)
        totals[bin_key] = row.native, row.base, row.quote
        observed.add(bin_key)
        origins[bin_key] = set(row.provenance)
        evidence[bin_key] = {row.evidence}

    # Coverage is joined to the exact grid, not inferred from timestamps or rows.
    proofs: dict[tuple[str, int], list[Coverage]] = {}
    for proof in _bounded(coverage, membership.limits.max_rows):
        admit_member(proof.member_id)
        if proof.known_ns > cutoff_ns:
            continue
        if proof.basis != basis or (basis == "receive" and proof.clock != clock):
            raise ValueError("coverage and observation clocks differ")
        first = max(start_ns, cell(proof.start_ns))
        stop = min(end_ns, proof.end_ns)
        for at in range(first, stop, step_ns):
            proofs.setdefault((proof.member_id, at), []).append(proof)
            # Bound interval expansion too, not only input record count.
            count += 1
            if count > membership.limits.max_rows:
                raise ValueError("coverage expansion cap exceeded")

    result = []
    for at in range(start_ns, end_ns, step_ns):
        for member in membership.members:
            key = member.id, at
            why = reasons.get(key, set()).copy()
            applicable = proofs.get(key, ())
            full = any(
                p.status == "full" and p.start_ns <= at and p.end_ns >= at + step_ns
                for p in applicable
            )
            gaps = any(p.status == "gap" for p in applicable)
            partial = any(p.status in ("partial", "unknown") for p in applicable)
            status = (
                "gap"
                if gaps
                else "partial"
                if partial
                else "full"
                if full
                else "unknown"
            )
            if status != "full":
                why.add("coverage_" + status)
            if key in conflicts:
                why.add("conflicting_identity")
            if member.exclusion:
                why.add(member.exclusion)
            if basis == "event" and (
                not member.valid_from_ns <= at or at + step_ns > member.valid_to_ns
            ):
                why.add("metadata_invalid_for_interval")
            present = key in observed or (full and not gaps and not partial)
            native, base, quote = totals.get(
                key,
                (
                    Amounts(),
                    Amounts() if present else None,
                    Amounts() if present else None,
                ),
            )
            if member.exclusion or "metadata_invalid_for_interval" in why:
                base = quote = None
            if base is None:
                why.add("base_valuation_unavailable")
            elif base.unknown:
                why.add("unknown_aggressor")
            refs = (
                origins.get(key, set())
                | {p.provenance for p in applicable}
                | {member.metadata_ref}
            )
            result.append(
                NativeRow(
                    membership.id,
                    member.id,
                    at,
                    at + step_ns,
                    cutoff_ns,
                    basis,
                    clock,
                    member.native_unit,
                    member.base,
                    member.quote,
                    native,
                    base,
                    quote,
                    present,
                    status,
                    not (why - {"excluded_rpi_population"}),
                    tuple(sorted(why)),
                    tuple(sorted(evidence.get(key, ()))),
                    tuple(sorted(refs)),
                    member,
                    delivery_scope,
                    admitted_highwater,
                )
            )
    return tuple(result)


@dataclass(frozen=True)
class ProjectionRow:
    membership_id: str
    start_ns: int
    end_ns: int
    cutoff_ns: int
    basis: str
    base_unit: str
    quote_unit: str | None
    expected_members: tuple[str, ...]
    observed_members: tuple[str, ...]
    excluded_members: tuple[tuple[str, str], ...]
    status: str
    reasons: tuple[str, ...]
    observed_base: Amounts | None
    full_base: Amounts | None
    observed_quote: Amounts | None
    full_quote: Amounts | None
    spot_base: Amounts | None
    perp_base: Amounts | None
    divergence: Fraction | None
    segment: int
    anchor_ns: int | None
    cvd_known: Fraction | None
    cvd_strict: Fraction | None
    cvd_bounds: tuple[Fraction, Fraction] | None
    provenance: tuple[str, ...]
    native_rows: tuple[NativeRow, ...]


class _FXCursor:
    """Monotone interval join: each bounded rate enters/leaves heaps once."""

    def __init__(self, rates):
        self.rates = sorted(rates, key=lambda rate: rate.valid_from_ns)
        self.position = 0
        self.expirations = []
        self.starts = []
        self.active = {}

    def at(self, start, end):
        while self.position < len(self.rates):
            rate = self.rates[self.position]
            if rate.valid_from_ns > start:
                break
            index = self.position
            self.position += 1
            group = self.active.setdefault(rate.valid_from_ns, {})
            if not group:
                heappush(self.starts, -rate.valid_from_ns)
            group[index] = rate
            expiry = min(rate.valid_to_ns, rate.valid_from_ns + rate.max_age_ns + 1)
            heappush(self.expirations, (expiry, index, rate.valid_from_ns))
        while self.expirations and self.expirations[0][0] < end:
            _, index, valid_from = heappop(self.expirations)
            self.active[valid_from].pop(index)
        while self.starts and not self.active[-self.starts[0]]:
            heappop(self.starts)
        if not self.starts:
            return None
        group = self.active[-self.starts[0]]
        return next(iter(group.values())) if len(group) == 1 else None


def project_rows(
    membership: Membership,
    rows: Iterable[NativeRow],
    *,
    quote_unit: str | None = None,
    fx: Iterable[FX] = (),
    resets: Iterable[Reset] = (),
) -> tuple[ProjectionRow, ...]:
    """Project synchronized increments, subset totals, and gap-reset CVD.

    Unknown side leaves observed bounds but poisons strict segment CVD until a
    reset. Missing members break continuity; the next fully covered bin starts
    a fresh segment. No pre-anchor flow is accumulated. FX never assumes parity.
    """
    members = {m.id: m for m in membership.members}
    expected = tuple(m.id for m in membership.members if not m.exclusion)
    excluded = tuple((m.id, m.exclusion) for m in membership.members if m.exclusion)
    grouped: dict[int, dict[str, NativeRow]] = {}
    signature: tuple[int, str, str | None, str | None, int | None] | None = None
    step: int | None = None
    for row in _bounded(
        rows, membership.limits.max_bins * membership.limits.max_members
    ):
        if row.membership_id != membership.id or row.member_id not in members:
            raise ValueError("native row does not belong to frozen membership")
        member = members[row.member_id]
        if row.member != member:
            raise ValueError("native row metadata differs from frozen membership")
        if (row.native_unit, row.base_unit, row.quote_unit) != (
            member.native_unit,
            member.base,
            member.quote,
        ):
            raise ValueError("native row units differ from frozen membership")
        if row.cutoff_ns < membership.known_ns:
            raise ValueError("membership not known at native row cutoff")
        current = (
            row.cutoff_ns,
            row.basis,
            row.clock,
            row.delivery_scope,
            row.delivery_highwater,
        )
        if signature is not None and signature != current:
            raise ValueError("incomparable native row cuts/clocks/delivery prefixes")
        signature = current
        width = row.end_ns - row.start_ns
        if width <= 0 or (step is not None and width != step):
            raise ValueError("unaligned native intervals")
        step = width
        group = grouped.setdefault(row.start_ns, {})
        if row.member_id in group:
            raise ValueError("duplicate native member/bin")
        group[row.member_id] = row
        if len(grouped) > membership.limits.max_bins:
            raise ValueError("projection bin cap exceeded")
    if signature is None or step is None:
        return ()
    cutoff = signature[0]
    basis = signature[1]
    rates: dict[tuple[str, str], list[FX]] = {}
    for rate in _bounded(fx, membership.limits.max_rows):
        if rate.known_ns <= cutoff:
            rates.setdefault((rate.source_unit, rate.target_unit), []).append(rate)
    rate_cursors = {pair: _FXCursor(values) for pair, values in rates.items()}
    reset_times: dict[int, set[str]] = {}
    for reset in _bounded(resets, membership.limits.max_rows):
        if reset.known_ns <= cutoff:
            reset_times.setdefault(reset.at_ns, set()).add(reset.provenance)
    first = min(grouped)
    if any((at - first) % step for at in grouped):
        raise ValueError("native rows do not share a synchronized grid")
    if any(
        first < at < max(grouped) + step and (at - first) % step for at in reset_times
    ):
        raise ValueError("reset splits a bin; request aligned native bins")
    if (
        first < membership.anchor_ns < max(grouped) + step
        and (membership.anchor_ns - first) % step
    ):
        raise ValueError("anchor splits a bin; request aligned native bins")
    output = []
    segment = 0
    anchor = None
    cumulative = Amounts()
    previous_end = None
    pending_reanchor = False
    for at in sorted(grouped):
        group = grouped[at]
        why = set()
        refs = set(reset_times.get(at, ()))
        converted_rates = {}
        base_total = Amounts()
        quote_total = Amounts()
        has_base = has_quote = False
        full = bool(expected)
        quote_full = bool(expected) and quote_unit is not None
        coverage_continuous = bool(expected)
        observed_members = []
        leg_totals = {"spot": Amounts(), "perp": Amounts()}
        leg_present = set()
        leg_full = {"spot": True, "perp": True}
        for member_id in expected:
            member = members[member_id]
            row = group.get(member_id)
            if row is None or not row.observed:
                why.add("missing_member:" + member_id)
                full = quote_full = coverage_continuous = False
                leg_full[member.leg] = False
                continue
            observed_members.append(member_id)
            refs.update(row.provenance)
            if not row.eligible:
                full = False
                leg_full[member.leg] = False
                why.update(member_id + ":" + reason for reason in row.reasons)
            # Unknown side is not a gap: keep uncertainty accumulated, but never
            # restore strict net by merely observing a later known-side print.
            if any(
                reason not in ("unknown_aggressor", "excluded_rpi_population")
                for reason in row.reasons
            ):
                coverage_continuous = False
            if row.base is not None:
                base_total += row.base
                leg_totals[member.leg] += row.base
                leg_present.add(member.leg)
                has_base = True
            if quote_unit is not None:
                converted = row.quote
                if member.quote != quote_unit and basis != "event":
                    converted = None
                    why.add("fx_requires_event_time_bins:" + member_id)
                if member.quote != quote_unit and converted is not None:
                    pair = member.quote, quote_unit
                    if pair not in converted_rates:
                        cursor = rate_cursors.get(pair)
                        converted_rates[pair] = (
                            cursor.at(at, at + step) if cursor else None
                        )
                    rate = converted_rates[pair]
                    if rate is None:
                        converted = None
                        why.add("missing_or_ambiguous_fx:" + member_id)
                    else:
                        converted = converted.scale(rate.rate)
                        refs.add(rate.source)
                if converted is None:
                    quote_full = False
                    why.add("quote_valuation_unavailable:" + member_id)
                else:
                    quote_total += converted
                    has_quote = True
        if not expected:
            why.add("no_eligible_members")
        quote_full = quote_full and full
        divergence = None
        if (
            leg_present == {"spot", "perp"}
            and all(leg_full.values())
            and (quote_unit is None or quote_full)
        ):
            spot_i, perp_i = leg_totals["spot"].imbalance, leg_totals["perp"].imbalance
            if spot_i is not None and perp_i is not None:
                divergence = spot_i - perp_i
        # A requested window starting after the anchor has no evidence for the
        # omitted prefix; it cannot claim that original cumulative level.
        discontinuity = previous_end is not None and previous_end != at
        if at == membership.anchor_ns or at in reset_times or discontinuity:
            anchor = at if at >= membership.anchor_ns else None
            cumulative = Amounts()
            pending_reanchor = False
            if anchor is not None:
                segment += 1
        if not coverage_continuous or at < membership.anchor_ns:
            anchor = None
            cumulative = Amounts()
            pending_reanchor = True
        elif anchor is None and pending_reanchor and at >= membership.anchor_ns:
            anchor = at
            cumulative = Amounts()
            pending_reanchor = False
            segment += 1
        if anchor is not None:
            cumulative += base_total
        output.append(
            ProjectionRow(
                membership.id,
                at,
                at + step,
                cutoff,
                basis,
                membership.base,
                quote_unit,
                expected,
                tuple(observed_members),
                excluded,
                "full"
                if full and (quote_unit is None or quote_full)
                else "partial"
                if has_base
                else "unknown",
                tuple(sorted(why)),
                base_total if has_base else None,
                base_total if full else None,
                quote_total if has_quote else None,
                quote_total if quote_full else None,
                leg_totals["spot"] if "spot" in leg_present else None,
                leg_totals["perp"] if "perp" in leg_present else None,
                divergence,
                segment,
                anchor,
                cumulative.known_net if anchor is not None else None,
                cumulative.strict_net if anchor is not None else None,
                cumulative.bounds if anchor is not None else None,
                tuple(sorted(refs)),
                tuple(group[m.id] for m in membership.members if m.id in group),
            )
        )
        previous_end = at + step
    return tuple(output)


def public_value(value):
    """Exact JSON-compatible output, including derived bounds/qualification.

    Integers (including nanoseconds, cursors and segment IDs) are strings. This
    serializer performs no rights decision; callers still gate publication.
    """
    if isinstance(value, Amounts):
        return {
            key: public_value(getattr(value, key))
            for key in (
                "buy",
                "sell",
                "unknown",
                "known_net",
                "strict_net",
                "bounds",
                "imbalance",
                "sign_coverage",
            )
        }
    if is_dataclass(value):
        return {
            field.name: public_value(getattr(value, field.name))
            for field in fields(value)
        }
    if isinstance(value, (Fraction, Decimal)) or type(value) is int:
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): public_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [public_value(item) for item in value]
    if isinstance(value, float):
        raise ValueError("public quantitative values cannot be floats")
    return value
