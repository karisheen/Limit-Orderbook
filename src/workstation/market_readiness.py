"""Bounded, exact-channel disclosure from native evidence, not transport activity."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Literal, TypedDict

from .quality import ClockReading, EligibilityPolicy, evaluate, evaluate_trades

if TYPE_CHECKING:
    from .analytics import AnalyticsEngine
    from .book import Book
    from .events import SubscriptionKey
    from .recording import StreamSpec
    from .subscriptions import SubscriptionStatus

_POLICY = EligibilityPolicy()


class ChannelReadiness(TypedDict):
    state: str
    eligible: bool
    age_ns: str | None
    last_observed_mono_ns: str | None
    clock_id: str | None
    reasons: list[str]


class MarketReadiness(TypedDict):
    instrument_id: str
    role: Literal["primary", "comparison"]
    book: ChannelReadiness
    trades: ChannelReadiness


def _channel(
    state: str,
    reasons: list[str],
    *,
    observed: int | None = None,
    clock_id: str | None = None,
    now: ClockReading | None = None,
    eligible: bool = False,
) -> ChannelReadiness:
    age = (
        now.mono_ns - observed
        if now is not None
        and observed is not None
        and clock_id == now.clock_id
        and observed <= now.mono_ns
        else None
    )
    return {
        "state": state,
        "eligible": eligible,
        "age_ns": str(age) if age is not None else None,
        "last_observed_mono_ns": str(observed) if observed is not None else None,
        "clock_id": clock_id,
        "reasons": list(dict.fromkeys(reasons)),
    }


def _status_reasons(
    spec: StreamSpec,
    epoch: int | None,
    status_by_key: Mapping[SubscriptionKey, SubscriptionStatus] | None,
) -> list[str]:
    if status_by_key is None:
        return []
    status = status_by_key.get(spec.key)
    if status is None:
        return ["subscription_pending"]
    if status.key != spec.key or status.stream_id != spec.stream_id:
        return ["subscription_identity_mismatch"]
    reasons = []
    if epoch is not None and status.connection_epoch != epoch:
        reasons.append("connection_epoch_mismatch")
    if status.lifecycle != "live":
        reasons.append("lifecycle_" + status.lifecycle)
        if status.reason and status.reason != "none":
            reasons.append(status.reason)
    return reasons


def _state(reasons: list[str], *, observed: int | None, trade: bool) -> str:
    if any(r in reasons for r in ("data_access_blocked", "lifecycle_blocked")):
        return "blocked"
    if any(r in reasons for r in ("data_access_unsupported", "lifecycle_unsupported")):
        return "unsupported"
    if "analytics_incomplete" in reasons:
        return "incomplete"
    if any(
        r in reasons
        for r in (
            "clock_unavailable",
            "clock_mismatch",
            "clock_regression",
            "subscription_identity_mismatch",
            "instrument_mismatch",
            "instrument_metadata_unverified",
            "instrument_suspended",
            "instrument_delisted",
            "instrument_unavailable",
            "instrument_unknown",
            "lifecycle_disconnected",
        )
    ):
        return "unavailable"
    if observed is not None and any(
        r in reasons for r in ("lifecycle_starting", "lifecycle_waiting_snapshot")
    ):
        return "rebuilding"
    if any(
        r in reasons
        for r in (
            "connection_epoch_mismatch",
            "lifecycle_resynchronizing",
            "lifecycle_synchronizing",
            "integrity_invalid",
        )
    ):
        return "rebuilding"
    if "trade_continuity_reset" in reasons or "trade_clock_regression" in reasons:
        return "incomplete"
    if any(
        r in reasons
        for r in (
            "stale",
            "stale_trade_channel",
            "stale_trade_print",
            "lifecycle_stale",
        )
    ):
        return "stale"
    if "rest_snapshot_fallback" in reasons or "lifecycle_degraded" in reasons:
        return "degraded"
    if observed is None:
        return "waiting"
    return "incomplete" if trade else "degraded"


def _book_readiness(
    spec: StreamSpec,
    book: Book | None,
    now: ClockReading | None,
    status_by_key: Mapping[SubscriptionKey, SubscriptionStatus] | None,
) -> ChannelReadiness:
    reasons = _status_reasons(
        spec, book.connection_epoch if book else None, status_by_key
    )
    instrument = spec.instrument
    if book is None:
        reasons.append("no_book_observation")
        if instrument.data_access in ("blocked", "unsupported"):
            reasons.append("data_access_" + instrument.data_access)
        return _channel(_state(reasons, observed=None, trade=False), reasons)
    quality = book.quality
    observed = quality.last_healthy_observation_mono_ns
    if now is None:
        reasons.append("clock_unavailable")
    else:
        reasons.extend(evaluate(book, instrument, "comparison", now, _POLICY).reasons)
    mode = quality.recorded_source_mode or quality.source_mode
    if mode == "rest_snapshot":
        reasons.append("rest_snapshot_fallback")
    if instrument.venue == "kraken" and instrument.api_family == "spot-v2":
        # Native integrity is set only after the adapter's top-10 CRC validation.
        if quality.capabilities.checksum_scope != "top10" or mode != "ws_delta":
            reasons.append("native_checksum_required")
    eligible = not reasons
    state = "current" if eligible else _state(reasons, observed=observed, trade=False)
    # Historical loss is disclosed without poisoning a genuinely rebuilt book.
    status = status_by_key.get(spec.key) if status_by_key is not None else None
    if not quality.capture_complete or (
        status is not None and not status.capture_complete
    ):
        reasons.append("capture_incomplete")
    reasons.extend(quality.reason_codes)
    return _channel(
        state,
        reasons,
        observed=observed,
        clock_id=quality.clock_id,
        now=now,
        eligible=eligible,
    )


def _trade_readiness(
    spec: StreamSpec,
    engine: AnalyticsEngine | None,
    now: ClockReading | None,
    status_by_key: Mapping[SubscriptionKey, SubscriptionStatus] | None,
) -> ChannelReadiness:
    evidence = engine.stream_trade_evidence(spec) if engine is not None else None
    observed = evidence.last_print_mono_ns if evidence is not None else None
    clock_id = evidence.clock_id if evidence is not None else None
    reasons = _status_reasons(
        spec, evidence.connection_epoch if evidence else None, status_by_key
    )
    if now is None:
        reasons.append("clock_unavailable")
    else:
        reasons.extend(evaluate_trades(evidence, spec.instrument, now, _POLICY).reasons)
    if spec.instrument.metadata_status != "verified":
        reasons.append("instrument_metadata_unverified")
    if observed is None:
        reasons.append("waiting_for_first_trade")
    elif now is not None and clock_id == now.clock_id:
        if observed > now.mono_ns:
            reasons.append("clock_regression")
        elif now.mono_ns - observed > _POLICY.max_age_ns:
            reasons.append("stale_trade_print")
    eligible = not reasons
    state = "current" if eligible else _state(reasons, observed=observed, trade=True)
    return _channel(
        state,
        reasons,
        observed=observed,
        clock_id=clock_id,
        now=now,
        eligible=eligible,
    )


def _stream_readiness(
    specs: list[StreamSpec],
    books: Mapping[SubscriptionKey, Book],
    engine: AnalyticsEngine | None,
    now: ClockReading | None,
    status_by_key: Mapping[SubscriptionKey, SubscriptionStatus] | None,
    *,
    trade: bool,
) -> ChannelReadiness:
    if not specs:
        return _channel("unavailable", ["channel_not_requested"])
    if len(specs) != 1:
        channel = "trades" if trade else "book"
        return _channel("unavailable", ["ambiguous_" + channel + "_stream"])
    if trade:
        return _trade_readiness(specs[0], engine, now, status_by_key)
    return _book_readiness(specs[0], books.get(specs[0].key), now, status_by_key)


def market_readiness(
    primary_id: str | None,
    streams: tuple[StreamSpec, ...],
    books: tuple[Book, ...],
    engine: AnalyticsEngine | None,
    now: ClockReading | None,
    *,
    status_by_key: Mapping[SubscriptionKey, SubscriptionStatus] | None = None,
) -> list[MarketReadiness]:
    """Project only owned market streams plus the exact requested primary.

    ``now`` must be the source's server clock (including a held replay clock),
    never browser wall time. Context-only ownership does not create a market leg.
    Multiple native channel keys are ambiguous, never an invitation to pick one.
    """
    grouped: dict[str, dict[str, list[StreamSpec]]] = {}
    if primary_id is not None:
        grouped[primary_id] = {"book": [], "trades": []}
    for spec in streams:
        channel = spec.key.channel
        if channel not in ("book", "trade", "trades"):
            continue
        instrument_id = str(spec.instrument.instrument_id)
        channels = grouped.get(instrument_id)
        if channels is None:
            channels = grouped[instrument_id] = {"book": [], "trades": []}
        channels["book" if channel == "book" else "trades"].append(spec)
    native_books = {book.key: book for book in books}
    result: list[MarketReadiness] = []
    for instrument_id, channels in grouped.items():
        result.append(
            {
                "instrument_id": instrument_id,
                "role": "primary" if instrument_id == primary_id else "comparison",
                "book": _stream_readiness(
                    channels["book"],
                    native_books,
                    engine,
                    now,
                    status_by_key,
                    trade=False,
                ),
                "trades": _stream_readiness(
                    channels["trades"],
                    native_books,
                    engine,
                    now,
                    status_by_key,
                    trade=True,
                ),
            }
        )
    return result
