"""Lazy venue catalog and explicit dependency evidence, never access by inference."""

import asyncio
from dataclasses import dataclass, replace
from importlib import import_module
import time
from typing import TYPE_CHECKING, cast

from .adapters.base import Adapter, TransportRequest
from .events import BookUpdate, RawFrame, SessionId, StreamId, SubscriptionKey, Trade
from .ingestion import FeedCallbacks, FeedSupervisor, SupervisorConfig
from .instruments import (
    Instrument,
    InstrumentCatalog,
    InstrumentQuery,
    asset_identity_metadata_version,
)
from .transport import PublicTransportError, explicit_metadata_requests, fetch_public

if TYPE_CHECKING:
    from .adapters.hyperliquid import HyperliquidAdapter
    from .adapters.kraken import KrakenAdapter


ADAPTER_CLASSES = {
    "binance-global": ("binance", "BinanceGlobalAdapter"),
    "binance-us": ("binance", "BinanceUSAdapter"),
    "coinbase": ("coinbase", "CoinbaseAdapter"),
    "kraken": ("kraken", "KrakenAdapter"),
    "bybit": ("bybit", "BybitAdapter"),
    "kucoin": ("kucoin", "KuCoinAdapter"),
    "hyperliquid": ("hyperliquid", "HyperliquidAdapter"),
    "okx": ("okx", "OKXAdapter"),
    "bitget": ("bitget", "BitgetAdapter"),
    "deribit": ("deribit", "DeribitAdapter"),
}

REFERENCE_INSTRUMENT_ID = "kraken:spot-v2:spot:BTC/USD"
REFERENCE_METADATA_URL = "https://api.kraken.com/0/public/AssetPairs?pair=XBTUSD"


@dataclass(frozen=True)
class DiscoveryReceipt:
    venue: str
    kind: str = "none"
    state: str = "unknown"
    detail: str = "not_checked_this_session"
    started_wall_ns: int | None = None
    settled_wall_ns: int | None = None
    denial_status: int | None = None
    instrument_id: str | None = None


def create_adapter(venue: str) -> Adapter:
    try:
        module, name = ADAPTER_CLASSES[venue]
    except KeyError as exc:
        raise ValueError(f"unsupported venue: {venue}") from exc
    return getattr(import_module(f".adapters.{module}", __package__), name)()


@dataclass(frozen=True)
class VenueStatus:
    venue: str
    state: str = "unknown"
    detail: str = "not_discovered"
    dependencies: tuple[tuple[str, str], ...] = ()
    checked_wall_ns: int | None = None
    # Evidence applies to this exact representative instrument, not every product.
    probed_instrument_id: str | None = None

    @property
    def fully_usable(self) -> bool:
        evidence = dict(self.dependencies)
        metadata = (
            evidence.get("metadata:product", evidence.get("metadata"))
            if self.probed_instrument_id is not None
            else evidence.get("metadata")
        )
        return metadata == "available" and all(
            evidence.get(name) == "available" for name in ("snapshot", "trades", "ws")
        )

    @property
    def streaming_ready(self) -> bool:
        """Observed book and trades for the probed product, not financial readiness."""
        return (
            self.probed_instrument_id is not None
            and dict(self.dependencies).get("ws") == "available"
        )


def metadata_status(
    venue: str,
    adapter: Adapter | None,
    *,
    state: str = "available",
    detail: str = "metadata_only",
) -> VenueStatus:
    """Keep family access evidence distinct from transport/product readiness."""
    families = getattr(adapter, "discovery_evidence", ())
    dependencies: tuple[tuple[str, str], ...] = (("metadata", state),)
    if families:
        states = {status for _, status, _ in families}
        if states == {"available"}:
            state = "available"
        elif "available" in states:
            state = "degraded"
            detail = "metadata_partial"
        else:
            state = next(iter(states)) if len(states) == 1 else "unavailable"
            detail = "metadata_unavailable"
        metadata_state = "partial" if state == "degraded" else state
        dependencies = (("metadata", metadata_state),) + tuple(
            (f"metadata:{family}", status) for family, status, _ in families
        )
        if states != {"available"}:
            detail += "; " + "; ".join(
                f"{family}: {status}: {reason}" for family, status, reason in families
            )
    return VenueStatus(venue, state, detail[:4096], dependencies, time.time_ns())


def _family_denial_status(adapter: Adapter | None) -> int | None:
    """Family aggregation may raise an earlier error than a later access denial."""
    return next(
        (
            code
            for _, state, evidence in getattr(adapter, "discovery_evidence", ())
            if state == "blocked"
            for code in (401, 403, 451)
            if f"(HTTP {code})" in evidence
        ),
        None,
    )


class AdapterCatalog:
    def __init__(self, *, include_binance_us: bool = False):
        self.instruments = InstrumentCatalog()
        self.include_binance_us = include_binance_us
        self.adapters: dict[str, Adapter] = {}
        self.statuses: dict[str, VenueStatus] = {
            venue: VenueStatus(venue)
            for venue in ADAPTER_CLASSES
            if include_binance_us or venue != "binance-us"
        }
        self._authoritative_families: set[tuple[str, str]] = set()
        self.discovery_receipts = {
            venue: DiscoveryReceipt(venue) for venue in self.statuses
        }
        self._discovery_active = False
        self._discovery_next: dict[str, float] = {}
        self._discovery_denied: set[str] = set()
        self._reference_settled = False

    async def discover_reference(
        self, *, metadata_timeout: float = 20
    ) -> tuple[VenueStatus, ...]:
        """Settle one exact reference request, once; never claim family coverage."""
        if not self._reference_settled:
            await self._discover_scoped(
                "kraken", reference=True, metadata_timeout=metadata_timeout
            )
        return self.snapshot()

    async def discover_venue(
        self, venue: str, *, metadata_timeout: float = 20
    ) -> VenueStatus:
        """Explicit operator metadata discovery, with no probes or subscriptions."""
        return await self._discover_scoped(
            venue, reference=False, metadata_timeout=metadata_timeout
        )

    async def _discover_scoped(
        self, venue: str, *, reference: bool, metadata_timeout: float
    ) -> VenueStatus:
        if venue not in self.statuses:
            raise ValueError("venue is not admitted")
        if venue in self._discovery_denied:
            raise PublicTransportError("blocked")
        if self._discovery_active:
            raise PublicTransportError("discovery_in_progress")
        remaining = self._discovery_next.get(venue, 0) - time.monotonic()
        if remaining > 0:
            raise PublicTransportError("rate_limited", retry_after=remaining)
        if not 0 < metadata_timeout <= 20:
            raise ValueError(
                "metadata timeout must be greater than zero and at most 20"
            )
        self._discovery_active = True
        receipt = DiscoveryReceipt(
            venue,
            "reference" if reference else "venue",
            "loading",
            "metadata_pending",
            time.time_ns(),
            instrument_id=REFERENCE_INSTRUMENT_ID if reference else None,
        )
        self.discovery_receipts[venue] = receipt
        adapter = None
        try:
            with explicit_metadata_requests():
                async with asyncio.timeout(metadata_timeout):
                    adapter = self.adapter(venue)
                    if reference:
                        raw = await fetch_public(
                            TransportRequest("GET", REFERENCE_METADATA_URL), attempts=1
                        )
                        # A reference payload is small; reject broad/unexpected responses
                        # before admitting any product or complete-family evidence.
                        if len(raw) > 65536:
                            raise ValueError(
                                "reference metadata exceeds response budget"
                            )
                        snapshot = cast("KrakenAdapter", adapter).parse_metadata(
                            raw, fetch_wall_ns=time.time_ns()
                        )
                        if len(snapshot.instruments) != 1:
                            raise ValueError(
                                "reference metadata must contain one exact product"
                            )
                        instrument = snapshot.instruments[0]
                        if (
                            str(instrument.instrument_id) != REFERENCE_INSTRUMENT_ID
                            or instrument.native_asset_id not in ("XXBTZUSD", "XBTUSD")
                            or instrument.base.native_token_id != "XXBT"
                            or instrument.quote.native_token_id != "ZUSD"
                            or instrument.metadata_status != "verified"
                        ):
                            raise ValueError(
                                "reference metadata does not match Kraken BTC/USD"
                            )
                        snapshot = replace(
                            snapshot,
                            source=REFERENCE_METADATA_URL,
                            instruments=(
                                replace(
                                    instrument, metadata_source=REFERENCE_METADATA_URL
                                ),
                            ),
                        )
                        self.instruments.apply_metadata(snapshot)
                        status = VenueStatus(
                            venue,
                            "available",
                            "reference_metadata_only",
                            (("metadata:product", "available"),),
                            time.time_ns(),
                            REFERENCE_INSTRUMENT_ID,
                        )
                    else:
                        discover_metadata = getattr(adapter, "discover_metadata", None)
                        if venue == "hyperliquid":
                            snapshot = await cast(
                                "HyperliquidAdapter", adapter
                            ).discover(metadata_only=True)
                        elif discover_metadata is None:
                            snapshot = await adapter.discover()
                        else:
                            snapshot = await discover_metadata(timeout=metadata_timeout)
                        self._apply_discovery(venue, adapter, snapshot)
                        status = metadata_status(venue, adapter)
            self.statuses[venue] = status
            if status.state == "blocked" or any(
                state == "blocked" for _, state in status.dependencies
            ):
                self._discovery_denied.add(venue)
            self.discovery_receipts[venue] = replace(
                receipt,
                state=status.state,
                detail=status.detail,
                settled_wall_ns=time.time_ns(),
                denial_status=_family_denial_status(adapter),
            )
        except (Exception, asyncio.CancelledError) as exc:
            reason = (
                exc.reason if isinstance(exc, PublicTransportError) else "unavailable"
            )
            denial = (
                exc.status
                if isinstance(exc, PublicTransportError)
                and exc.status in (401, 403, 451)
                else None
            )
            families = getattr(adapter, "discovery_evidence", ())
            blocked = any(state == "blocked" for _, state, _ in families)
            if denial in (401, 403, 451) or reason == "blocked" or blocked:
                self._discovery_denied.add(venue)
                reason = "blocked"
            if isinstance(exc, PublicTransportError):
                self._discovery_next[venue] = time.monotonic() + max(
                    30, exc.retry_after
                )
            detail = (
                "metadata_cancelled"
                if isinstance(exc, asyncio.CancelledError)
                else "metadata_timeout"
                if isinstance(exc, TimeoutError)
                else str(exc)[:4096]
            )
            if families:
                detail += "; " + "; ".join(
                    f"{family}: {state}: {evidence}"
                    for family, state, evidence in families
                )
                # Family discovery aggregates errors and may raise the first
                # (ordinary) failure although a later family was declined.
                if denial not in (401, 403, 451):
                    denial = _family_denial_status(adapter)
            dependencies = (
                ("metadata:product" if reference else "metadata", reason),
            ) + tuple((f"metadata:{family}", state) for family, state, _ in families)
            status = VenueStatus(
                venue,
                reason if reason in ("blocked", "unsupported") else "unavailable",
                detail[:4096],
                dependencies,
                time.time_ns(),
                REFERENCE_INSTRUMENT_ID if reference else None,
            )
            self.statuses[venue] = status
            self.discovery_receipts[venue] = replace(
                receipt,
                state=status.state,
                detail=status.detail,
                settled_wall_ns=time.time_ns(),
                denial_status=denial,
            )
            if isinstance(exc, asyncio.CancelledError):
                raise
        finally:
            self._discovery_active = False
            self._discovery_next[venue] = max(
                self._discovery_next.get(venue, 0), time.monotonic() + 30
            )
            if reference:
                self._reference_settled = True
        return status

    def seed_streaming(self) -> tuple[Instrument, ...]:
        """Explicitly publish candidates without overwriting discovery evidence."""
        from .streaming_bootstrap import streaming_snapshot

        snapshot = streaming_snapshot()
        existing = {item.instrument_id for item in self.instruments.list()}
        candidates = tuple(
            item
            for item in snapshot.instruments
            if item.instrument_id not in existing
            and (item.venue, item.api_family) not in self._authoritative_families
        )
        return self.instruments.apply_metadata(
            replace(snapshot, instruments=candidates)
        )

    def _apply_discovery(self, venue, adapter, snapshot):
        """Retire complete-family absences with captured identity-policy versions."""
        evidence = getattr(adapter, "discovery_evidence", ())
        completed = [family for family, state, _ in evidence if state == "available"]
        family_snapshots = getattr(adapter, "discovery_snapshots", None)
        if family_snapshots is not None:
            families = dict(zip(completed, family_snapshots, strict=True))
        else:
            families = {
                family: snapshot
                for family in (
                    completed
                    if evidence
                    else {item.api_family for item in snapshot.instruments}
                )
            }
        present = {item.instrument_id for item in snapshot.instruments}
        missing = tuple(
            replace(
                item,
                status="unavailable",
                metadata_version=asset_identity_metadata_version(
                    f"missing:{families[item.api_family].payload_hash}:"
                    f"{families[item.api_family].fetch_wall_ns}",
                    item.base,
                    item.quote,
                    item.settlement,
                ),
                metadata_asof_wall_ns=families[item.api_family].fetch_wall_ns,
                metadata_source=families[item.api_family].source,
            )
            for item in self.instruments.list(InstrumentQuery(venue=venue))
            if item.api_family in families
            and item.instrument_id not in present
            and item.metadata_asof_wall_ns <= families[item.api_family].fetch_wall_ns
        )
        self.instruments.apply_metadata(
            replace(snapshot, instruments=snapshot.instruments + missing)
        )
        self._authoritative_families.update((venue, family) for family in families)

    def adapter(self, venue: str) -> Adapter:
        if venue == "binance-us" and not self.include_binance_us:
            raise ValueError("Binance.US is an explicit opt-in distinct venue")
        if venue not in self.adapters:
            self.adapters[venue] = create_adapter(venue)
        return self.adapters[venue]

    @staticmethod
    def canonical_key(
        key: SubscriptionKey, instrument: Instrument | None = None
    ) -> SubscriptionKey:
        """Resolve implicit bounded book depth without changing explicit choices."""
        if key.channel != "book" or key.depth is not None:
            return key
        depths = {
            "binance-global": 5000,
            "binance-us": 20,
            "kraken": 25,
            "bybit": 50,
            "kucoin": 20,
            "hyperliquid": 20,
            "okx": 5,
            "bitget": 5,
            "deribit": 20,
        }
        depth = depths.get(key.venue)
        if key.venue == "binance-global" and (
            key.api_family == "usdm-v1"
            or (
                key.api_family == "spot-v3"
                and instrument is not None
                and instrument.metadata_status == "streaming_only"
            )
        ):
            depth = 20
        if key.venue == "hyperliquid" and dict(key.aggregation).get("fast") == "true":
            depth = 5
        return replace(key, depth=depth) if depth is not None else key

    async def discover(
        self, *, probe_dependencies: bool = False, metadata_timeout: float = 30
    ) -> tuple[VenueStatus, ...]:
        """Publish real metadata within independent venue/family time budgets.

        Family-aware adapters retain reachable complete families when another
        family fails or times out. Product probes remain separate evidence.
        """

        async def one(venue: str):
            adapter = None
            metadata_received = False
            try:
                adapter = self.adapter(venue)
                discover_metadata = getattr(adapter, "discover_metadata", None)
                if discover_metadata is None:
                    async with asyncio.timeout(metadata_timeout):
                        snapshot = await adapter.discover()
                else:
                    snapshot = await discover_metadata(timeout=metadata_timeout)
                metadata_received = True
                self._apply_discovery(venue, adapter, snapshot)
                self.statuses[venue] = metadata_status(venue, adapter)
                if probe_dependencies and venue in ("binance-global", "binance-us"):
                    products = self.instruments.list(
                        InstrumentQuery(venue=venue, status="active")
                    )
                    if products:
                        preferred = next(
                            (
                                p
                                for p in products
                                if p.base.ticker == "BTC" and p.quote.ticker == "USDT"
                            ),
                            products[0],
                        )
                        await self.probe(preferred)
            except Exception as exc:
                reason = (
                    exc.reason
                    if isinstance(exc, PublicTransportError)
                    else type(exc).__name__
                )
                state = (
                    reason if reason in ("blocked", "unsupported") else "unavailable"
                )
                self.statuses[venue] = metadata_status(
                    venue,
                    None if metadata_received else adapter,
                    state=state,
                    detail="metadata_timeout"
                    if isinstance(exc, TimeoutError)
                    else str(exc)[:4096],
                )

        await asyncio.gather(*(one(venue) for venue in self.statuses))
        return self.snapshot()

    async def probe(
        self, instrument: Instrument, *, timeout: float = 25
    ) -> VenueStatus:
        """Probe exact product REST book/trades and synchronized WS book + trade.

        Access evidence is not execution eligibility or a venue-wide guarantee.
        Every temporary owner is cancelled and awaited. Normal registry streams
        should be acquired instead when a collector is already running.
        """
        adapter = self.adapter(instrument.venue)
        previous = self.statuses.get(instrument.venue, VenueStatus(instrument.venue))
        evidence = dict(previous.dependencies)
        # Discovery may have upgraded this ID while the session still pins a
        # non-financial streaming candidate. Family access cannot upgrade that pin.
        evidence["metadata:product"] = (
            evidence.get(
                f"metadata:{instrument.api_family}", evidence.get("metadata", "unknown")
            )
            if instrument.metadata_status == "verified"
            else instrument.metadata_status
        )
        book_key = self.canonical_key(
            SubscriptionKey.for_instrument(instrument), instrument
        )
        trade_key = SubscriptionKey.for_instrument(instrument, channel="trades")
        for name, key in (("snapshot", book_key), ("trades", trade_key)):
            request = adapter.snapshot_request(instrument, key)
            if request is None:
                evidence[name] = "unsupported"
                continue
            try:
                payload = await fetch_public(request)
                frame = RawFrame(
                    SessionId("capability-probe"),
                    StreamId(name),
                    name,
                    0,
                    "probe-clock",
                    1,
                    time.time_ns(),
                    time.monotonic_ns(),
                    "rest",
                    request.endpoint_id,
                    payload,
                )
                result = adapter.decode(frame, instrument, key)
                payload_type = BookUpdate if name == "snapshot" else Trade
                evidence[name] = (
                    "available"
                    if result.error is None
                    and any(isinstance(e.payload, payload_type) for e in result.events)
                    else "unavailable"
                )
            except Exception as exc:
                evidence[name] = (
                    exc.reason
                    if isinstance(exc, PublicTransportError)
                    and exc.reason in ("blocked", "unsupported")
                    else "unavailable"
                )
        ready_book, ready_trade = asyncio.Event(), asyncio.Event()

        def book_ready(book):
            if (
                book.quality.integrity == "valid"
                and book.quality.source_mode != "rest_snapshot"
            ):
                ready_book.set()

        def trades_ready(events):
            if any(
                isinstance(event.payload, Trade)
                and event.source_mode != "rest_snapshot"
                for event in events
            ):
                ready_trade.set()

        config = SupervisorConfig(ws_failures_before_rest=1000)
        supervisors = (
            FeedSupervisor(
                adapter,
                instrument,
                book_key,
                callbacks=FeedCallbacks(book=book_ready),
                config=config,
            ),
            FeedSupervisor(
                adapter,
                instrument,
                trade_key,
                callbacks=FeedCallbacks(events=trades_ready),
                config=config,
            ),
        )
        tasks = [asyncio.create_task(supervisor.run()) for supervisor in supervisors]
        try:
            async with asyncio.timeout(timeout):
                await asyncio.gather(ready_book.wait(), ready_trade.wait())
            evidence["ws"] = "available"
        except TimeoutError:
            evidence["ws"] = "unavailable"
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        evidence["ws:book"] = "available" if ready_book.is_set() else "unavailable"
        evidence["ws:trades"] = "available" if ready_trade.is_set() else "unavailable"
        status = VenueStatus(
            instrument.venue,
            "degraded",
            (
                "product_dependency_probe; "
                + previous.detail.removeprefix("product_dependency_probe; ")
            )[:4096],
            tuple(sorted(evidence.items())),
            time.time_ns(),
            str(instrument.instrument_id),
        )
        if status.fully_usable:
            status = replace(status, state="available")
        self.statuses[instrument.venue] = status
        return status

    @property
    def preferred_binance(self) -> str | None:
        # Never reinterpret Binance.US as global or switch an existing lease.
        for venue in ("binance-global", "binance-us"):
            status = self.statuses.get(venue)
            if status is not None and status.fully_usable:
                return venue
        return None

    def snapshot(self) -> tuple[VenueStatus, ...]:
        return tuple(self.statuses.values())
