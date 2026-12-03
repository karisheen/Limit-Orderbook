"""Operator-only, read-only recording access on the native delivery-index domain.

No HTTP import, session startup, replay, ingestion, or current market access. The
recording format proves complete normalized callback transactions, not the time
at which an analytics owner admitted them. UTC known-time projection is denied.
"""

from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import time

from src.market_intelligence.flow import Amounts, public_value
from src.workstation.events import Gap, Trade
from src.workstation.recording import RecordedBatch, RecordingReader, StreamSpec


class RecordingAccessError(ValueError):
    """Missing rights, resource admission, or incompatible evidence domain."""


@dataclass(frozen=True)
class RecordingGrant:
    """Explicit local authority for one immutable capture, never a default grant."""

    capture: Path
    manifest_sha256: str
    operations: frozenset[str]
    rights_reference: str
    purpose: str
    expires_ns: int
    first_delivery: int
    last_delivery: int
    max_bytes: int
    max_events: int
    max_seconds: int
    evidence_class: str
    public_summary: bool = False

    def __post_init__(self):
        if (
            not self.rights_reference
            or self.purpose != "private_local_research"
            or not self.operations
            or not self.operations <= {"read", "publish_summary"}
            or self.evidence_class not in ("controlled", "market")
            or len(self.manifest_sha256) != 64
            or any(c not in "0123456789abcdef" for c in self.manifest_sha256)
        ):
            raise RecordingAccessError("explicit bounded recording rights required")
        if (
            type(self.expires_ns) is not int
            or self.expires_ns <= 0
            or type(self.first_delivery) is not int
            or type(self.last_delivery) is not int
            or not 1 <= self.first_delivery <= self.last_delivery
            or self.last_delivery - self.first_delivery >= 10_000
            or type(self.max_bytes) is not int
            or not 0 < self.max_bytes <= 64 * 1024**2
            or type(self.max_events) is not int
            or not 0 < self.max_events <= 250_000
            or type(self.max_seconds) is not int
            or not 0 < self.max_seconds <= 30
            or type(self.public_summary) is not bool
        ):
            raise RecordingAccessError("invalid recording resource scope")
        object.__setattr__(self, "operations", frozenset(self.operations))
        object.__setattr__(self, "capture", Path(self.capture))


def _authorize(grant, operation):
    if operation not in grant.operations or time.time_ns() >= grant.expires_ns:
        raise RecordingAccessError("recording permission absent or expired")
    if operation == "publish_summary" and grant.public_summary is not True:
        raise RecordingAccessError("publication privacy permission absent")


@dataclass(frozen=True)
class RecordingSlice:
    manifest_sha256: str
    scope: str
    receipt_clock: str
    first_delivery: int
    last_delivery: int
    transactions: tuple[RecordedBatch, ...]
    streams: tuple[StreamSpec, ...]
    gaps: tuple
    evidence_class: str
    known_ns: None = None
    domain: str = "native_recorded_delivery_index"


def read_recorded_flow(
    grant: RecordingGrant, *, domain="native_recorded_delivery_index", check=None
):
    """Read every event of every granted completed transaction, in stored order.

    No caller-supplied known timestamp can convert this into a UTC availability
    history. Receipt wall/monotonic clocks and process publication are preserved
    privately, but none is promoted to owner completion time.
    """
    _authorize(grant, "read")
    if domain != "native_recorded_delivery_index":
        raise RecordingAccessError(
            "native completed-known UTC domain unavailable; use recorded delivery cursor"
        )
    deadline = time.monotonic() + grant.max_seconds

    def bounded():
        _authorize(grant, "read")
        if time.monotonic() >= deadline:
            raise RecordingAccessError("recording read deadline exceeded")
        if check is not None:
            check()

    root = grant.capture
    if root.is_symlink() or not root.is_dir():
        raise RecordingAccessError("recording must be an existing nonsymlink directory")
    # Bound verification before invoking the strict native reader. It must verify
    # the entire capture, including files not selected by the delivery frontier.
    size = 0
    count = 0
    pending = [root]
    while pending:
        bounded()
        for path in pending.pop().iterdir():
            bounded()
            count += 1
            if count > 10_000 or path.is_symlink():
                raise RecordingAccessError(
                    "recording file scope exceeded or symlink found"
                )
            if path.is_dir():
                pending.append(path)
            elif path.is_file():
                size += path.stat().st_size
                if size > grant.max_bytes:
                    raise RecordingAccessError("recording byte budget exceeded")
            else:
                raise RecordingAccessError("nonregular recording object")
    manifest_path = root / "manifest.json"
    with manifest_path.open("rb") as handle:
        manifest_bytes = handle.read(min(grant.max_bytes, 16 * 1024**2) + 1)
    digest = sha256(manifest_bytes).hexdigest()
    if digest != grant.manifest_sha256:
        raise RecordingAccessError("recording manifest outside granted identity")
    bounded()
    transactions = []
    event_count = 0
    with RecordingReader(root, verify=True, allow_incomplete=False) as reader:
        bounded()
        if reader.manifest.merge_order != "normalized_callback_delivery_index":
            raise RecordingAccessError("incompatible recording delivery domain")
        if grant.last_delivery > reader.manifest.batch_count:
            raise RecordingAccessError("requested delivery frontier is not completed")
        for batch in reader.iter_batches(
            start_delivery=grant.first_delivery, stop_delivery=grant.last_delivery
        ):
            bounded()
            if batch.delivery_index != grant.first_delivery + len(transactions):
                raise RecordingAccessError("recorded delivery cursor has a gap")
            event_count += len(batch.events)
            if event_count > grant.max_events:
                raise RecordingAccessError("recording event budget exceeded")
            transactions.append(batch)
        if len(transactions) != grant.last_delivery - grant.first_delivery + 1:
            raise RecordingAccessError("incomplete requested transaction prefix")
        # Do not alias session/clock identifiers to UTC or another capture's clock.
        scope = "recording:" + digest
        clock = sha256(
            (reader.manifest.session_id + ":" + reader.manifest.clock_id).encode()
        ).hexdigest()
        streams = reader.manifest.streams
        controlled = any(
            spec.instrument.metadata_source == "synthetic" for spec in streams
        ) or any(
            event.source_mode == "demo"
            for batch in transactions
            for event in batch.events
        )
        if controlled and grant.evidence_class != "controlled":
            raise RecordingAccessError(
                "controlled recording cannot be labeled market evidence"
            )
        gaps = tuple(
            event
            for batch in transactions
            for event in batch.events
            if isinstance(event.payload, Gap)
        )
    with manifest_path.open("rb") as handle:
        if sha256(handle.read(len(manifest_bytes) + 1)).hexdigest() != digest:
            raise RecordingAccessError("recording changed during verified read")
    bounded()
    return RecordingSlice(
        digest,
        scope,
        clock,
        grant.first_delivery,
        grant.last_delivery,
        tuple(transactions),
        streams,
        gaps,
        grant.evidence_class,
    )


def public_summary(snapshot: RecordingSlice, grant: RecordingGrant):
    """Explicitly authorized bounded aggregates only; no raw event/stream identities.

    Hyperliquid stays an independent native-quote population. Subscription history
    and reference/book snapshots are not executed live flow. Missing health is not
    full market coverage, and these sums are not a UTC CVD or an admission replay.
    """
    _authorize(grant, "publish_summary")
    if (
        snapshot.manifest_sha256 != grant.manifest_sha256
        or snapshot.evidence_class != grant.evidence_class
        or snapshot.first_delivery < grant.first_delivery
        or snapshot.last_delivery > grant.last_delivery
    ):
        raise RecordingAccessError("summary outside granted capture frontier")
    if (
        snapshot.domain != "native_recorded_delivery_index"
        or snapshot.known_ns is not None
        or snapshot.scope != "recording:" + snapshot.manifest_sha256
        or not snapshot.receipt_clock
    ):
        raise RecordingAccessError("native delivery scope and receipt clock required")
    if (
        snapshot.first_delivery < 1
        or snapshot.last_delivery < snapshot.first_delivery
        or len(snapshot.transactions)
        != snapshot.last_delivery - snapshot.first_delivery + 1
    ):
        raise RecordingAccessError("incomplete summary delivery prefix")
    specs = {spec.stream_id: spec for spec in snapshot.streams}
    totals = {}
    seen = {}
    population_streams = {}
    excluded = 0
    deadline = time.monotonic() + grant.max_seconds
    for delivery, batch in enumerate(
        snapshot.transactions, start=snapshot.first_delivery
    ):
        _authorize(grant, "publish_summary")
        if time.monotonic() >= deadline:
            raise RecordingAccessError("recording summary deadline exceeded")
        if batch.delivery_index != delivery or not batch.events:
            raise RecordingAccessError("incomplete summary delivery transaction")
        first = batch.events[0]
        if (
            sha256((first.session_id + ":" + first.clock_id).encode()).hexdigest()
            != snapshot.receipt_clock
        ):
            raise RecordingAccessError("summary receipt clock provenance mismatch")
        for event in batch.events:
            if event.session_id != first.session_id or event.clock_id != first.clock_id:
                raise RecordingAccessError("summary receipt clock provenance mismatch")
            trade = event.payload
            if not isinstance(trade, Trade):
                continue
            spec = specs[event.stream_id]
            instrument = spec.instrument
            if (
                trade.is_subscription_history
                or event.source_mode == "rest_snapshot"
                or instrument.venue not in ("binance", "bybit", "hyperliquid")
                or str(instrument.base.asset_id) != "BTC"
                or instrument.metadata_status != "verified"
                or instrument.market_type not in ("spot", "perpetual")
                or instrument.inverse
                or instrument.quantity_unit != "base"
                or trade.quantity_unit != "base"
                or instrument.contract_multiplier != 1
            ):
                excluded += 1
                continue
            key = (
                instrument.venue,
                instrument.api_family,
                instrument.native_symbol,
                instrument.dex_namespace or "",
                instrument.market_type,
                str(instrument.base.asset_id),
                str(instrument.quote.asset_id),
            )
            previous_stream = population_streams.setdefault(key, event.stream_id)
            if previous_stream != event.stream_id:
                raise RecordingAccessError("overlapping recorded execution populations")
            identity = (event.stream_id, trade.trade_id or trade.dedup_key)
            economics = (
                trade.price,
                trade.quantity,
                trade.taker_side,
                event.exchange_event_wall_ns,
            )
            if identity in seen:
                if seen[identity] != economics:
                    raise RecordingAccessError("conflicting recorded trade identity")
                continue
            seen[identity] = economics
            amounts, quote = totals.get(key, (Amounts(), Amounts()))
            quantity = Fraction(trade.quantity)
            signed = Amounts(**{trade.taker_side: quantity})
            totals[key] = amounts + signed, quote + signed.scale(Fraction(trade.price))
    rows = [
        dict(
            venue=key[0],
            family=key[1],
            instrument=key[2],
            dex=key[3],
            market_type=key[4],
            base=key[5],
            quote=key[6],
            observed_base=public_value(amounts),
            observed_quote=public_value(quote),
        )
        for key, (amounts, quote) in sorted(totals.items())
    ]
    return dict(
        schema="recorded-flow.v1",
        domain=snapshot.domain,
        evidence="verified_recorded_full_transactions",
        manifest_sha256=snapshot.manifest_sha256,
        evidence_class=snapshot.evidence_class,
        first_delivery=str(snapshot.first_delivery),
        last_delivery=str(snapshot.last_delivery),
        known_ns=None,
        utc_asof="unavailable",
        analytics_admission="not_recorded",
        coverage="observed subset only; delivery continuity is not market completeness",
        gaps=str(len(snapshot.gaps)),
        excluded_history_or_unsupported=str(excluded),
        rows=rows,
    )
