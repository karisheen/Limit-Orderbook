"""Explicit, volatile display acquisition with one bounded transport authority."""

import asyncio
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from typing import Any, Protocol

from .adapter_catalog import AdapterCatalog, DiscoveryReceipt, VenueStatus
from .adapters.base import Adapter, TransportRequest
from .candles import CandleService
from .display_transport import DisplayTransport
from .events import SubscriptionKey
from .ingestion import FeedSupervisor, SupervisorConfig
from .instruments import Instrument, InstrumentCatalog, MetadataSnapshot
from .ownership import join_owned
from .quote_monitor import QuoteMonitor
from .quote_protocol import validate_quote_instrument
from .subscriptions import SubscriptionRegistry
from .transport import PublicTransportError


DISPLAY_VENUES = ("kraken", "coinbase", "binance-us", "hyperliquid")
_MAX_VENUE_INSTRUMENTS = 4096
_MAX_INSTRUMENT_ID = 256
_DISPLAY_END_REASONS = {
    "expired": "display_expired",
    "exhausted": "display_exhausted",
    "closed": "display_closed",
}
_FAMILIES = {
    "kraken": ("spot-v2", ("spot",)),
    "coinbase": ("advanced-trade", ("spot",)),
    "binance-us": ("spot-v3", ("spot",)),
    "hyperliquid": ("info", ("spot", "perpetual")),
}
_SYMBOLS = {
    "kraken": r"[A-Z0-9]+/[A-Z0-9]+",
    "coinbase": r"[A-Z0-9]+-[A-Z0-9]+",
    "binance-us": r"[A-Z0-9]+",
}


class _Socket(Protocol):
    def __aiter__(self) -> AsyncIterator[str | bytes]: ...

    async def send(self, message: str) -> None: ...


class _Fixture(Protocol):
    def connect(
        self, endpoint: str, **kwargs: Any
    ) -> AbstractAsyncContextManager[_Socket]: ...

    def populate(self, catalog: AdapterCatalog) -> None: ...

    async def start(self) -> None: ...

    async def close(self) -> None: ...

    async def candles(
        self,
        instrument: Instrument,
        interval: str,
        limit: int,
        *,
        before_ns: str | None,
    ) -> dict: ...


class _ScopedCatalog(AdapterCatalog):
    """No global bootstrap or lazy allocation outside the operator's permit set."""

    def __init__(self, venues: tuple[str, ...]) -> None:
        super().__init__(include_binance_us="binance-us" in venues)
        self.statuses = {venue: VenueStatus(venue) for venue in venues}
        self.discovery_receipts = {venue: DiscoveryReceipt(venue) for venue in venues}
        self._venues = frozenset(venues)

    def adapter(self, venue: str) -> Adapter:
        if venue not in self._venues:
            raise ValueError("venue is not admitted for display")
        return super().adapter(venue)

    def seed_streaming(self) -> tuple[Instrument, ...]:
        raise ValueError("display requires exact verified venue metadata")


def _native_identity(identity: str, venues: tuple[str, ...]) -> None:
    if not isinstance(identity, str) or not 1 <= len(identity) <= _MAX_INSTRUMENT_ID:
        raise ValueError("invalid display instrument identity")
    parts = identity.split(":", 3)
    if len(parts) != 4 or parts[0] not in venues:
        raise ValueError("display instrument venue is not admitted")
    venue, family, market_type, symbol = parts
    expected_family, market_types = _FAMILIES[venue]
    if family != expected_family or market_type not in market_types:
        raise ValueError("unsupported display instrument family")
    if venue == "hyperliquid":
        pattern = (
            r"[A-Za-z0-9]+"
            if market_type == "perpetual"
            else r"(?:@[1-9][0-9]*|PURR/USDC)"
        )
    else:
        pattern = _SYMBOLS[venue]
    if re.fullmatch(pattern, symbol, re.ASCII) is None:
        raise ValueError("invalid native display symbol")
    if venue == "coinbase" and symbol.endswith("-USDC"):
        raise ValueError("Coinbase unified aliases are not admitted")


async def _deny_http(_request: TransportRequest) -> bytes:
    raise PublicTransportError("unsupported")


class _DisplaySupervisor(FeedSupervisor):
    def __init__(self, *args: Any, authority: DisplayTransport, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._authority = authority

    async def _terminal(self, reason: str) -> bool:
        # A revoked display permit cannot be recovered by native retry timers.
        # Temporary capacity failures leave the authority open and keep their
        # ordinary lifecycle; a venue denial never terminates another venue.
        try:
            self._authority.check(self.instrument.venue)
        except PublicTransportError:
            reason = "blocked"
        return await super()._terminal(reason)


class DisplayProfile:
    """Named venues must already be authorized by the calling human operator.

    Construction never discovers products or opens a socket. Authored fixtures
    own their only connector; the public path has no alternate transport.
    """

    def __init__(
        self,
        venues: tuple[str, ...],
        primary: str,
        *,
        duration_seconds: int | None = None,
        fixture: _Fixture | None = None,
    ) -> None:
        if (
            not isinstance(venues, tuple)
            or not venues
            or len(venues) > len(DISPLAY_VENUES)
            or any(
                not isinstance(venue, str) or venue not in DISPLAY_VENUES
                for venue in venues
            )
            or len(set(venues)) != len(venues)
        ):
            raise ValueError("display requires distinct explicitly admitted venues")
        _native_identity(primary, venues)
        self.primary: str = primary
        self.synthetic: bool = fixture is not None
        self.venues = venues
        self._fixture = fixture
        self._temporary: TemporaryDirectory[str] | None = None
        self._lifecycle = asyncio.Lock()
        self._started = False
        self._closing = False
        self._close_task: asyncio.Task[None] | None = None
        self._display_book_executor: ThreadPoolExecutor | None = None
        self._eligible: dict[str, Instrument] = {}
        self.starter_ids: tuple[str, ...] = ()
        if duration_seconds is None:
            duration_seconds = 900 if self.synthetic else 3600
        self.transport: DisplayTransport = DisplayTransport(
            venues,
            duration_seconds=duration_seconds,
            connector=None if fixture is None else fixture.connect,
            paced=not self.synthetic,
        )
        self.monitor: QuoteMonitor = QuoteMonitor(
            self.transport.connect,
            reconnect_seconds=0.25 if self.synthetic else 5.0,
        )
        catalog = _ScopedCatalog(venues)
        config = SupervisorConfig(
            ws_failures_before_rest=1000,
            queue_bytes=8 * 1024 * 1024,
            backoff_base=0.25 if self.synthetic else 0.5,
            backoff_max=1 if self.synthetic else 30,
        )
        # Allocate the authored private lock only at start. Public profiles share
        # the existing process/OS collector lock with every normal live collector.
        self.registry: SubscriptionRegistry = SubscriptionRegistry(
            catalog,
            config=config,
            supervisor_factory=self._supervisor,
            max_clients=4,
        )

    def _supervisor(
        self,
        adapter: Adapter,
        instrument: Instrument,
        key: SubscriptionKey,
        **kwargs: Any,
    ) -> FeedSupervisor:
        if self.resolve((str(instrument.instrument_id),))[0] != instrument:
            raise ValueError("display instrument metadata mismatch")
        if adapter is not self.registry.catalog.adapter(instrument.venue):
            raise ValueError("display adapter mismatch")
        if (
            key.venue == "hyperliquid"
            and key.channel == "book"
            and self._display_book_executor is None
        ):
            # Construction starts no thread. Only an eligible bounded book frame
            # submits work, shared by this profile's admitted serial consumers.
            self._display_book_executor = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="display-hyperliquid-book"
            )
        return _DisplaySupervisor(
            adapter,
            instrument,
            key,
            authority=self.transport,
            display_book_executor=self._display_book_executor,
            ws_connect=self.transport.connect,
            http_fetch=_deny_http,
            **kwargs,
        )

    def _scope_metadata(self) -> None:
        catalog = self.registry.catalog
        admitted = InstrumentCatalog()
        rows = catalog.instruments.list()
        eligible: dict[str, Instrument] = {}
        for venue in self.venues:
            previous = catalog.statuses.get(venue, VenueStatus(venue))
            metadata_available = previous.state in ("available", "degraded")
            products = tuple(item for item in rows if item.venue == venue)
            bounded = len(products) <= _MAX_VENUE_INSTRUMENTS
            verified: list[Instrument] = []
            for item in products if bounded else ():
                if (
                    len(item.instrument_id) > _MAX_INSTRUMENT_ID
                    or item.metadata_source == "unspecified"
                ):
                    continue
                try:
                    quote_available = validate_quote_instrument(item)
                except ValueError:
                    continue
                # Suspended verified products remain visible as unavailable,
                # but never acquire a quote or native feed lease.
                verified.append(item)
                if metadata_available and quote_available:
                    eligible[str(item.instrument_id)] = item
            if verified:
                admitted.apply_metadata(
                    MetadataSnapshot(
                        "display-scope", 0, "display-scope", tuple(verified)
                    )
                )
            usable = any(item.instrument_id in eligible for item in verified)
            state = previous.state if bounded else "unavailable"
            if not usable and state not in ("blocked", "unsupported"):
                state = "unavailable"
            detail = (
                "metadata_capacity"
                if not bounded
                else "synthetic_authored_metadata"
                if self.synthetic and usable
                else "metadata_only"
                if usable
                else "metadata_unavailable"
            )
            dependencies = tuple(
                (
                    name,
                    value
                    if value
                    in (
                        "available",
                        "partial",
                        "blocked",
                        "unsupported",
                        "unavailable",
                        "unknown",
                    )
                    else "unavailable",
                )
                for name, value in previous.dependencies
                if name == "metadata" or name.startswith("metadata:")
            )
            catalog.statuses[venue] = replace(
                previous,
                state=state,
                detail=detail,
                dependencies=(
                    dependencies if bounded else (("metadata", "unavailable"),)
                ),
            )
            receipt = catalog.discovery_receipts.get(venue, DiscoveryReceipt(venue))
            catalog.discovery_receipts[venue] = replace(
                receipt, state=state, detail=detail
            )
        catalog.instruments = admitted
        catalog.adapters = {
            venue: adapter
            for venue, adapter in catalog.adapters.items()
            if venue in self.venues
        }
        catalog.statuses = {venue: catalog.statuses[venue] for venue in self.venues}
        catalog.discovery_receipts = {
            venue: catalog.discovery_receipts[venue] for venue in self.venues
        }
        self._eligible = eligible

    def _starters(self) -> tuple[str, ...]:
        candidates = [self.primary]
        for venue in self.venues:
            family, _ = _FAMILIES[venue]
            for asset in ("BTC", "ETH", "SOL"):
                symbol = {
                    "kraken": f"{asset}/USD",
                    "coinbase": f"{asset}-USD",
                    "binance-us": f"{asset}USDT",
                    "hyperliquid": asset,
                }[venue]
                market_type = "perpetual" if venue == "hyperliquid" else "spot"
                candidates.append(f"{venue}:{family}:{market_type}:{symbol}")
        return tuple(
            dict.fromkeys(item for item in candidates if item in self._eligible)
        )[:16]

    async def start(self) -> None:
        try:
            async with self._lifecycle:
                if self._closing:
                    raise RuntimeError("display profile is closed")
                if self._started:
                    return
                if self.synthetic:
                    self._temporary = TemporaryDirectory(
                        prefix="limit-orderbook-display-"
                    )
                    self.registry._lock_path = (
                        Path(self._temporary.name) / "collector.lock"
                    )
                # Claim before metadata, fixture listeners, or any provider I/O.
                self.registry._claim_collector()
                if self._fixture is not None:
                    await self._fixture.start()
                    self._fixture.populate(self.registry.catalog)
                else:
                    with self.transport.http_scope():
                        for venue in self.venues:
                            await self.registry.catalog.discover_venue(venue)
                self._scope_metadata()
                self.starter_ids = self._starters()
                self._started = True
        except BaseException:
            await self.close()
            raise

    def resolve(self, ids: list[str] | tuple[str, ...]) -> tuple[Instrument, ...]:
        if self._closing or not self._started:
            raise ValueError("display metadata is unavailable")
        if not isinstance(ids, (list, tuple)) or len(ids) > 48:
            raise ValueError("display watch capacity exceeded")
        resolved: list[Instrument] = []
        seen: set[str] = set()
        for identity in ids:
            _native_identity(identity, self.venues)
            if identity in seen or identity not in self._eligible:
                raise ValueError("display instrument is not admissible")
            seen.add(identity)
            resolved.append(self._eligible[identity])
        return tuple(resolved)

    def denial_reason(
        self, venue: str | None = None, *, budget: dict | None = None
    ) -> str | None:
        budget = self.transport.status() if budget is None else budget
        state = budget["state"]
        if state != "open":
            return _DISPLAY_END_REASONS.get(state, "display_unavailable")
        if venue is not None and venue in budget["blocked"]:
            return "display_blocked"
        return None

    async def venue_candles(
        self,
        service: CandleService,
        instrument: Instrument,
        interval: str,
        limit: int,
        *,
        before_ns: str | None,
    ) -> dict:
        self.transport.check(instrument.venue)
        if self.resolve((str(instrument.instrument_id),))[0] != instrument:
            raise ValueError("display instrument metadata mismatch")
        if before_ns is not None:
            raise ValueError("display does not admit older venue history")
        if self._fixture is not None:
            result = await self._fixture.candles(
                instrument, interval, limit, before_ns=before_ns
            )
        else:
            with self.transport.http_scope():
                result = await service.query(
                    instrument, interval, limit, before_ns=before_ns
                )
        # Cache hits and authored history have no HTTP admission of their own.
        # Neither may publish current presentation after the permit ends.
        self.transport.check(instrument.venue)
        return result

    async def _close(self) -> None:
        async with self._lifecycle:
            try:
                try:
                    await self.monitor.close()
                finally:
                    await self.registry.close()
            finally:
                try:
                    await self.transport.close()
                finally:
                    try:
                        if self._fixture is not None:
                            await self._fixture.close()
                    finally:
                        try:
                            if self._display_book_executor is not None:
                                # Registry retirement has joined every decode;
                                # shutdown only joins the now-idle private worker.
                                self._display_book_executor.shutdown(wait=True)
                                self._display_book_executor = None
                        finally:
                            if self._temporary is not None:
                                self._temporary.cleanup()
                                self._temporary = None
                            self._eligible.clear()
                            self.starter_ids = ()

    async def close(self) -> None:
        self._closing = True
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
        await join_owned(self._close_task)
