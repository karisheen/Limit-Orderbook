"""Bounded, bitemporal protocol-inventory arithmetic (never a wallet census)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import (
    MAX_EMAX,
    MIN_EMIN,
    Context,
    Decimal,
    Inexact,
    InvalidOperation,
    Overflow,
    ROUND_HALF_EVEN,
)
from hashlib import sha256
import json
from typing import Literal

MAX_MEMBERS = 24
MAX_DEXS = 2
MAX_MARKET_CELLS = 4096
HLP_PARENT = "0xdfc24b077bc1425ad1dea75bcb6f8158e10df303"

_MarketKey = tuple[str, str, str, str, str, str, str, str]


@dataclass(frozen=True)
class ProtocolMember:
    member_id: str
    dexes: tuple[str, ...] = ("",)
    public: bool = False


# Only this reviewed protocol account is eligible for real request construction.
# Its empty default-DEX state is NOT a look-through into HLP strategy vaults.
PUBLIC_PROTOCOL_ROSTER = (ProtocolMember(HLP_PARENT, ("",), True),)


@dataclass(frozen=True)
class Membership:
    member_id: str
    effective_from_ns: int
    effective_to_ns: int | None
    known_ns: int
    revision: str
    state: Literal["active", "inactive", "exited", "tombstone"]
    reason: str


@dataclass(frozen=True)
class Position:
    coin: str
    contract_id: str
    signed_size: str
    base_unit: str
    liquidation_px: str | None = (
        None  # Restricted source fact, never exported by panel().
    )


@dataclass(frozen=True)
class Observation:
    member_id: str
    dex: str
    source_ns: int | None
    sent_ns: int
    received_ns: int
    receipt_seq: int
    status: Literal["ok", "failed", "malformed", "unknown_symbol", "unsupported_mode"]
    positions: tuple[Position, ...]
    source: str
    payload_sha256: str
    mode: str = "standard"
    revision_of: str | None = None


@dataclass(frozen=True)
class Mark:
    dex: str
    coin: str
    contract_id: str
    base_unit: str
    quote_unit: str
    price: str
    source_ns: int
    received_ns: int
    source: str
    version: str
    clock_domain: Literal["venue", "local_receipt"] = "venue"


def _decimal(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("invalid decimal") from exc
    if not value.is_finite():
        raise ValueError("nonfinite decimal")
    return value


def _text(value: Decimal) -> str:
    return format(value, "f")


def _ratio(numerator: Decimal, denominator: Decimal) -> str | None:
    if not denominator:
        return None
    # A decimal division may repeat: a rational text remains exact.
    return f"{_text(numerator)}/{_text(denominator)}"


class _ExactArithmetic:
    """Finite decimal operations with enough precision, independent of ambient context."""

    def __init__(self) -> None:
        self.context = Context(
            prec=1,
            rounding=ROUND_HALF_EVEN,
            Emin=MIN_EMIN,
            Emax=MAX_EMAX,
            clamp=0,
            traps=[Inexact, InvalidOperation, Overflow],
        )

    def add(self, left: Decimal, right: Decimal) -> Decimal:
        left_digits = len(left.as_tuple().digits)
        right_digits = len(right.as_tuple().digits)
        exponent = min(
            left.adjusted() - left_digits + 1,
            right.adjusted() - right_digits + 1,
        )
        # Align both coefficients and reserve one digit for a carry.
        self.context.prec = max(left.adjusted(), right.adjusted()) - exponent + 2
        return self.context.add(left, right)

    def multiply(self, left: Decimal, right: Decimal) -> Decimal:
        self.context.prec = len(left.as_tuple().digits) + len(right.as_tuple().digits)
        return self.context.multiply(left, right)

    def subtract(self, left: Decimal, right: Decimal) -> Decimal:
        return self.add(left, right.copy_negate())

    def sum(self, values: Iterable[Decimal]) -> Decimal:
        total = Decimal(0)
        for value in values:
            total = self.add(total, value)
        return total


def _inventory(rows, quote: str, arithmetic: _ExactArithmetic) -> dict:
    """One exact economic authority for both legacy totals and market cells."""
    long = arithmetic.sum(a for a, _, _ in rows)
    short = arithmetic.sum(b for _, b, _ in rows)
    gross = arithmetic.add(long, short)
    net = arithmetic.subtract(long, short)
    shares = [arithmetic.add(a, b) for a, b, _ in rows]
    return {
        "unit": quote,
        "long": _text(long),
        "short": _text(short),
        "gross": _text(gross),
        "net": _text(net),
        "bias": _ratio(net, gross),
        "long_share": _ratio(long, gross),
        "long_short_ratio": _ratio(long, short),
        "ratio_null_reason": "zero_short" if not short else None,
        "concentration_hhi": _ratio(
            arithmetic.sum(arithmetic.multiply(v, v) for v in shares),
            arithmetic.multiply(gross, gross),
        ),
        "largest_share": _ratio(max(shares, default=Decimal(0)), gross),
        "concentration_eligible": len(rows),
    }


def _roster(members: tuple[ProtocolMember, ...]) -> dict[str, ProtocolMember]:
    if len(members) > MAX_MEMBERS or len({m.member_id for m in members}) != len(
        members
    ):
        raise ValueError("roster exceeds cap or has duplicates")
    namespaces: set[str] = set()
    for member in members:
        if (
            not member.member_id
            or not member.dexes
            or len(member.dexes) > MAX_DEXS
            or len(set(member.dexes)) != len(member.dexes)
            or any(not isinstance(dex, str) for dex in member.dexes)
        ):
            raise ValueError("invalid bounded DEX scope")
        namespaces.update(member.dexes)
    if len(namespaces) > MAX_DEXS:
        raise ValueError("roster exceeds total DEX scope")
    return {m.member_id: m for m in members}


def _membership_at(
    records: tuple[Membership, ...], member: str, valid_ns: int, known_ns: int
) -> Membership | None:
    eligible = [
        r
        for r in records
        if r.member_id == member
        and r.known_ns <= known_ns
        and r.effective_from_ns <= valid_ns
        and (r.effective_to_ns is None or valid_ns < r.effective_to_ns)
    ]
    if not eligible:
        return None
    # A same-valid-time correction replaces the prior fact only at a later known cut.
    return max(eligible, key=lambda r: (r.effective_from_ns, r.known_ns, r.revision))


def _observation_at(
    records: tuple[Observation, ...],
    member: str,
    dex: str,
    valid_ns: int,
    known_ns: int,
) -> Observation | None:
    scoped = [
        r
        for r in records
        if r.member_id == member and r.dex == dex and r.received_ns <= known_ns
    ]
    prior = {(r.payload_sha256, r.source_ns) for r in scoped if r.sent_ns <= valid_ns}
    eligible = [
        r
        for r in scoped
        if r.sent_ns <= valid_ns
        or (r.revision_of, r.source_ns) in prior
        and r.status == "ok"
        and r.source_ns is not None
        and r.source_ns <= valid_ns
    ]
    if not eligible:
        return None
    successes = [
        r
        for r in eligible
        if r.status == "ok" and r.source_ns is not None and r.source_ns <= valid_ns
    ]
    selected = max(
        successes,
        key=lambda r: (r.source_ns, r.received_ns, r.receipt_seq),
        default=None,
    )
    # A failed *later attempt* supersedes the last success; a late old-source response
    # does not displace the latest source snapshot merely because it arrived later.
    failures = [r for r in eligible if r.status != "ok"]
    failure = max(
        failures, key=lambda r: (r.sent_ns, r.received_ns, r.receipt_seq), default=None
    )
    if failure and (
        selected is None
        or (failure.sent_ns, failure.received_ns)
        > (selected.sent_ns, selected.received_ns)
    ):
        return failure
    if selected:
        return selected
    # Future source state is explicitly different from absence or failure.
    future = [r for r in eligible if r.status == "ok" and r.source_ns is not None]
    return max(
        future, key=lambda r: (r.sent_ns, r.received_ns, r.receipt_seq), default=None
    )


def panel(
    members: tuple[ProtocolMember, ...],
    memberships: tuple[Membership, ...],
    observations: tuple[Observation, ...],
    marks: tuple[Mark, ...],
    *,
    valid_ns: int,
    known_ns: int,
    max_age_ns: int,
    max_skew_ns: int,
    min_private_cell: int = 10,
    controlled_market_cells: bool = False,
) -> dict:
    """Return aggregate-only exact quote-native inventory, with explicit exclusions.

    Members are a predeclared roster; this function performs no discovery or I/O.
    Synthetic/offline rosters are permitted for arithmetic, not source requests.
    A result is not an OI fraction or a count of people.
    Market partitions are opt-in for controlled evidence only; an aggregate
    actual-source grant does not authorize these new subpartitions.
    """
    roster = _roster(members)
    if min(valid_ns, known_ns, max_age_ns, max_skew_ns) < 0 or min_private_cell < 1:
        raise ValueError("invalid clock or release threshold")
    states = {
        mid: _membership_at(memberships, mid, valid_ns, known_ns) for mid in roster
    }
    cohort_version = sha256(
        json.dumps(
            [
                (
                    mid,
                    roster[mid].dexes,
                    membership.revision if membership is not None else None,
                    membership.state if membership is not None else None,
                )
                for mid, membership in sorted(states.items())
            ],
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    active = [
        m
        for m in members
        if (membership := states[m.member_id]) is not None
        and membership.state == "active"
    ]
    attrition = {
        state: sum(r is not None and r.state == state for r in states.values())
        for state in ("inactive", "exited", "tombstone")
    }
    expected = sum(len(m.dexes) for m in active)
    reasons: dict[str, int] = {}

    def excluded(reason: str) -> None:
        reasons[reason] = reasons.get(reason, 0) + 1

    selected: dict[tuple[str, str], tuple[Observation, int]] = {}
    attempted = 0
    fresh = 0
    empty = 0
    for member in active:
        for dex in member.dexes:
            obs = _observation_at(
                observations, member.member_id, dex, valid_ns, known_ns
            )
            if obs is None:
                excluded("absent")
                continue
            attempted += 1
            if obs.status != "ok":
                excluded(obs.status)
            elif obs.source_ns is None or obs.source_ns > valid_ns:
                excluded("future")
            elif obs.received_ns < obs.sent_ns:
                excluded("receipt_clock")
            elif valid_ns - obs.source_ns > max_age_ns or (
                obs.received_ns <= valid_ns and valid_ns - obs.received_ns > max_age_ns
            ):
                excluded("stale")
            else:
                selected[(member.member_id, dex)] = (obs, obs.source_ns)
                fresh += 1
                empty += not obs.positions
    source_times = [source_ns for _, source_ns in selected.values()]
    skew_ns = max(source_times) - min(source_times) if source_times else None
    skewed = skew_ns is not None and skew_ns > max_skew_ns
    if skewed:
        excluded("skew")

    # Marks are scoped to the same contract incarnation, units and quote. No FX
    # conversion or silent addition across different quotes is possible.
    marks_by_key: dict[tuple[str, str, str, str], Mark] = {}
    for mark in marks:
        if (
            mark.received_ns <= known_ns
            and mark.source_ns <= valid_ns
            and (mark.clock_domain != "local_receipt" or mark.received_ns <= valid_ns)
        ):
            mark_key = (mark.dex, mark.coin, mark.contract_id, mark.base_unit)
            old = marks_by_key.get(mark_key)
            if old is None or (mark.source_ns, mark.received_ns) > (
                old.source_ns,
                old.received_ns,
            ):
                marks_by_key[mark_key] = mark
    amounts: dict[str, list[tuple[Decimal, Decimal, str]]] = {}
    market_amounts: dict[_MarketKey, list[tuple[Decimal, Decimal, str]]] = {}
    market_overflow = False
    collect_markets = controlled_market_cells and not skewed
    classes = {kind: 0 for kind in ("long_only", "short_only", "mixed", "flat")}
    eligible_accounts = 0
    zero = Decimal(0)
    arithmetic = _ExactArithmetic()
    for member in active:
        obs_group = [
            cell
            for dex in member.dexes
            if (cell := selected.get((member.member_id, dex))) is not None
        ]
        if len(obs_group) != len(member.dexes):
            continue
        per_quote: dict[str, tuple[Decimal, Decimal]] = {}
        per_market: dict[_MarketKey, tuple[Decimal, Decimal]] | None = (
            {} if collect_markets and not market_overflow else None
        )
        signs: set[int] = set()
        seen: set[tuple[str, str, str]] = set()
        quantities: list[tuple[Observation, int, Position, Decimal]] = []
        quantity_valid = True
        for obs, source_ns in obs_group:
            for position in obs.positions:
                position_key = (obs.dex, position.coin, position.contract_id)
                if position_key in seen or not position.base_unit:
                    quantity_valid = False
                    break
                seen.add(position_key)
                try:
                    size = _decimal(position.signed_size)
                except ValueError:
                    quantity_valid = False
                    break
                if size:
                    signs.add(1 if size > 0 else -1)
                    quantities.append((obs, source_ns, position, size))
            if not quantity_valid:
                break
        if not quantity_valid:
            excluded("invalid_quantity")
            continue
        inventory_class = (
            "mixed"
            if len(signs) == 2
            else "long_only"
            if 1 in signs
            else "short_only"
            if -1 in signs
            else "flat"
        )
        classes[inventory_class] += 1
        market_class = (
            "Mixed" if len(signs) == 2 else "Long-only" if 1 in signs else "Short-only"
        )
        valuation_valid = True
        for obs, source_ns, position, size in quantities:
            selected_mark = marks_by_key.get(
                (obs.dex, position.coin, position.contract_id, position.base_unit)
            )
            if (
                selected_mark is None
                or (
                    valid_ns
                    - (
                        selected_mark.received_ns
                        if selected_mark.clock_domain == "local_receipt"
                        else selected_mark.source_ns
                    )
                    > max_age_ns
                )
                or (
                    abs(selected_mark.received_ns - obs.received_ns) > max_skew_ns
                    if selected_mark.clock_domain == "local_receipt"
                    else (
                        selected_mark.source_ns > source_ns
                        or source_ns - selected_mark.source_ns > max_age_ns
                    )
                )
            ):
                valuation_valid = False
                break
            try:
                price = _decimal(selected_mark.price)
            except ValueError:
                valuation_valid = False
                break
            if price <= 0 or not selected_mark.quote_unit:
                valuation_valid = False
                break
            long_value = arithmetic.multiply(max(size, zero), price)
            short_value = arithmetic.multiply(max(size.copy_negate(), zero), price)
            long, short = per_quote.get(selected_mark.quote_unit, (zero, zero))
            per_quote[selected_mark.quote_unit] = (
                arithmetic.add(long, long_value),
                arithmetic.add(short, short_value),
            )
            if per_market is not None:
                identity = (
                    market_class,
                    position.coin,
                    position.contract_id,
                    obs.dex,
                    position.base_unit,
                    selected_mark.quote_unit,
                    obs.source,
                    selected_mark.source,
                )
                per_market[identity] = (long_value, short_value)
        if not valuation_valid:
            excluded("mark_or_units")
            continue
        eligible_accounts += 1
        for quote, (long, short) in per_quote.items():
            amounts.setdefault(quote, []).append((long, short, member.member_id))
        # Commit only after the complete member passes the existing walk. A
        # missing mark/namespace never salvages a partially valued instrument.
        if per_market is not None:
            for identity, (long, short) in per_market.items():
                if (
                    identity not in market_amounts
                    and len(market_amounts) >= MAX_MARKET_CELLS
                ):
                    market_overflow = True
                    market_amounts.clear()
                    break
                market_amounts.setdefault(identity, []).append(
                    (long, short, member.member_id)
                )

    # Whole-panel suppression avoids small cells, complementary differencing and
    # a single private subject dominating the released inventory. Even public
    # protocol members are never individually exposed in this aggregate endpoint.
    private = any(not m.public for m in active)
    small_cell = private and (
        eligible_accounts < min_private_cell
        or any(0 < n < min_private_cell for n in classes.values())
        or any(0 < n < min_private_cell for n in attrition.values())
        or any(0 < len(rows) < min_private_cell for rows in amounts.values())
    )
    dominant = private and any(
        arithmetic.multiply(
            max(
                (arithmetic.add(long, short) for long, short, _ in rows),
                default=zero,
            ),
            Decimal(5),
        )
        > arithmetic.sum(arithmetic.add(long, short) for long, short, _ in rows)
        for rows in amounts.values()
        if rows and any(long or short for long, short, _ in rows)
    )
    suppressed = small_cell or dominant
    quotes = {}
    if not suppressed:
        for quote, rows in sorted(amounts.items()):
            quotes[quote] = _inventory(rows, quote, arithmetic)
    market_reason = (
        "Whole-panel suppression"
        if suppressed
        else "Market breakdown withheld: aggregate source authorization does not authorize subpartitions"
        if not controlled_market_cells
        else "Market breakdown withheld: account-state skew exceeds bound"
        if skewed
        else "Market breakdown withheld: market cell budget exceeded"
        if market_overflow
        else None
    )
    if (
        market_reason is None
        and private
        and any(
            len(rows) < min_private_cell
            or arithmetic.multiply(
                max(arithmetic.add(a, b) for a, b, _ in rows), Decimal(5)
            )
            > arithmetic.sum(arithmetic.add(a, b) for a, b, _ in rows)
            for rows in market_amounts.values()
        )
    ):
        market_reason = "Market breakdown withheld: small or dominant partition"
    market_cells = []
    if market_reason is None:
        for identity, rows in sorted(market_amounts.items()):
            kind, coin, contract, dex, base, quote, source, mark_source = identity
            market_cells.append(
                {
                    "key": sha256(
                        json.dumps(identity, separators=(",", ":")).encode()
                    ).hexdigest(),
                    "cohort": kind,
                    "market": coin,
                    "contract": contract,
                    "dex": dex,
                    "base": base,
                    "source": source,
                    "mark_source": mark_source,
                    **_inventory(rows, quote, arithmetic),
                }
            )
        if not market_cells:
            market_reason = "No eligible marked nonzero inventory; confirmed empty is distinct from missing"
    return {
        "kind": "protocol_inventory",
        "valid_ns": str(valid_ns),
        "known_ns": str(known_ns),
        "cohort_version": None if suppressed else cohort_version,
        "max_age_ns": str(max_age_ns),
        "max_skew_ns": str(max_skew_ns),
        "sources": None
        if suppressed
        else sorted({o.source for o, _ in selected.values()}),
        "mark_versions": None
        if suppressed
        else sorted({m.version for m in marks_by_key.values()}),
        "expected_cells": None if suppressed else expected,
        "attempted_cells": None if suppressed else attempted,
        "fresh_cells": None if suppressed else fresh,
        "confirmed_empty_cells": None if suppressed else empty,
        "expected_accounts": None if suppressed else len(active),
        "eligible_accounts": None if suppressed else eligible_accounts,
        "direction_eligible_accounts": None if suppressed else sum(classes.values()),
        "attrition": None if suppressed else attrition,
        "excluded_cells": None if suppressed else reasons,
        "source_range_ns": (
            [str(min(source_times)), str(max(source_times))]
            if source_times and not suppressed
            else None
        ),
        "receipt_range_ns": (
            [
                str(min(o.received_ns for o, _ in selected.values())),
                str(max(o.received_ns for o, _ in selected.values())),
            ]
            if selected and not suppressed
            else None
        ),
        "source_skew_ns": str(skew_ns)
        if skew_ns is not None and not suppressed
        else None,
        "coherent": (
            not skewed
            and fresh == expected
            and eligible_accounts == len(active)
            and expected > 0
        )
        if not suppressed
        else None,
        "scope": (
            "suppressed"
            if suppressed
            else "full"
            if not skewed
            and fresh == expected
            and eligible_accounts == len(active)
            and expected
            else "observed_subset"
        ),
        "suppressed": "small_cell"
        if small_cell
        else "dominant_member"
        if dominant
        else None,
        "inventory_classes": None if suppressed else classes,
        "quotes": quotes,
        "market_cells": market_cells,
        "market_breakdown_reason": market_reason,
        "oi_fraction": None,
    }
