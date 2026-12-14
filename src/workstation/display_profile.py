"""Explicit, volatile display acquisition with one bounded transport authority."""

import asyncio
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
from typing import TYPE_CHECKING, Any, Protocol, cast

from .adapter_catalog import AdapterCatalog, DiscoveryReceipt, VenueStatus
from .adapters.base import Adapter, TransportRequest
from .candles import CandleService
from .display_transport import DisplayTransport
from .events import SubscriptionKey
from .ingestion import FeedSupervisor, SupervisorConfig
from .instruments import (
    Instrument,
    InstrumentCatalog,
    MetadataSnapshot,
    UnknownInstrument,
)
from .ownership import join_owned
from .quote_monitor import QuoteMonitor
from .quote_protocol import validate_quote_instrument
from .subscriptions import SubscriptionRegistry
from .transport import PublicTransportError, explicit_metadata_requests


if TYPE_CHECKING:
    from .adapters.gemini import GeminiAdapter


DISPLAY_VENUES = ("kraken", "coinbase", "binance-us", "hyperliquid")
PUBLIC_DISPLAY_VENUES = (*DISPLAY_VENUES, "gemini")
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
    "gemini": ("ws-v1", ("spot",)),
}
_SYMBOLS = {
    "kraken": r"[A-Z0-9]+/[A-Z0-9]+",
    "coinbase": r"[A-Z0-9]+-[A-Z0-9]+",
    "binance-us": r"[A-Z0-9]+",
    "gemini": r"[A-Z0-9]{1,32}",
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

    def __init__(
        self,
        venues: tuple[str, ...],
        *,
        primary: str | None = None,
        coinbase_us_perps: bool = False,
    ) -> None:
        super().__init__(include_binance_us="binance-us" in venues)
        self._coinbase_us_perps = coinbase_us_perps
        self.statuses = {venue: VenueStatus(venue) for venue in venues}
        self.discovery_receipts = {venue: DiscoveryReceipt(venue) for venue in venues}
        self._venues = frozenset(venues)
        self._gemini_primary = (
            primary.split(":", 3)[3]
            if primary is not None and primary.startswith("gemini:")
            else None
        )

    def adapter(self, venue: str) -> Adapter:
        if venue not in self._venues:
            raise ValueError("venue is not admitted for display")
        if venue == "gemini" and venue not in self.adapters:
            from .adapters.gemini import GeminiAdapter

            self.adapters[venue] = GeminiAdapter(primary_symbol=self._gemini_primary)
        if (
            venue == "coinbase"
            and self._coinbase_us_perps
            and venue not in self.adapters
        ):
            from .adapters.coinbase import CoinbaseAdapter

            self.adapters[venue] = CoinbaseAdapter(include_us_perps=True)
        return super().adapter(venue)

    def seed_streaming(self) -> tuple[Instrument, ...]:
        raise ValueError("display requires exact verified venue metadata")


def _native_identity(
    identity: str, venues: tuple[str, ...], *, coinbase_us_perps: bool = False
) -> None:
    if not isinstance(identity, str) or not 1 <= len(identity) <= _MAX_INSTRUMENT_ID:
        raise ValueError("invalid display instrument identity")
    parts = identity.split(":", 3)
    if len(parts) != 4 or parts[0] not in venues:
        raise ValueError("display instrument venue is not admitted")
    venue, family, market_type, symbol = parts
    if venue == "coinbase" and family == "advanced-cde":
        if (
            not coinbase_us_perps
            or market_type != "perpetual"
            or re.fullmatch(
                r"(?:BIP|ETP|SLP|XPP)-[A-Z0-9]+(?:-[A-Z0-9]+)*-CDE",
                symbol,
                re.ASCII,
            )
            is None
        ):
            raise ValueError("unsupported Coinbase CDE display identity")
        return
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
    if (
        venue == "coinbase"
        and symbol.endswith("-USDC")
        and symbol not in ("USDT-USDC", "EURC-USDC")
    ):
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
        coinbase_us_perps: bool = False,
        perpfinder: bool = False,
    ) -> None:
        if (
            not isinstance(venues, tuple)
            or not venues
            or len(venues) > len(PUBLIC_DISPLAY_VENUES)
            or any(
                not isinstance(venue, str) or venue not in PUBLIC_DISPLAY_VENUES
                for venue in venues
            )
            or len(set(venues)) != len(venues)
        ):
            raise ValueError("display requires distinct explicitly admitted venues")
        if type(coinbase_us_perps) is not bool or type(perpfinder) is not bool:
            raise ValueError("display opt-ins must be boolean")
        if coinbase_us_perps and "coinbase" not in venues:
            raise ValueError("Coinbase US perpetuals require Coinbase authorization")
        if perpfinder and "hyperliquid" not in venues:
            raise ValueError("PerpFinder requires Hyperliquid authorization")
        _native_identity(primary, venues)
        self.coinbase_us_perps = coinbase_us_perps
        self.perpfinder = perpfinder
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
        self._listing_metadata: dict[str, Instrument] = {}
        self.starter_ids: tuple[str, ...] = ()
        if duration_seconds is None:
            duration_seconds = 900 if self.synthetic else 3600
        self.transport: DisplayTransport = DisplayTransport(
            venues,
            duration_seconds=duration_seconds,
            connector=None if fixture is None else fixture.connect,
            paced=not self.synthetic,
            perpfinder=perpfinder,
        )
        self.monitor: QuoteMonitor = QuoteMonitor(
            self.transport.connect,
            reconnect_seconds=0.25 if self.synthetic else 5.0,
        )
        catalog = _ScopedCatalog(
            venues, primary=primary, coinbase_us_perps=coinbase_us_perps
        )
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

    def _scope_metadata(
        self, catalog: AdapterCatalog | None = None
    ) -> dict[str, Instrument]:
        catalog = self.registry.catalog if catalog is None else catalog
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
                    _native_identity(
                        str(item.instrument_id),
                        self.venues,
                        coinbase_us_perps=self.coinbase_us_perps,
                    )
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
        return eligible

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
                    "gemini": f"{asset}USD",
                }[venue]
                market_type = "perpetual" if venue == "hyperliquid" else "spot"
                candidates.append(f"{venue}:{family}:{market_type}:{symbol}")
        if self.coinbase_us_perps:
            candidates.extend(
                sorted(
                    identity
                    for identity in self._eligible
                    if identity.startswith("coinbase:advanced-cde:perpetual:BIP-")
                )[:1]
            )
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
                self._eligible = self._scope_metadata()
                self._listing_metadata = {
                    str(item.instrument_id): item
                    for item in self.registry.catalog.instruments.list()
                }
                self.starter_ids = self._starters()
                self._started = True
        except BaseException:
            await self.close()
            raise

    def _listings_owned(self) -> bool:
        # Logical release precedes physical retirement. Both must settle before
        # replacing the descriptors used to construct native workers/decoders.
        registry, monitor = self.registry, self.monitor
        budget = self.transport.status()
        return bool(
            registry._entries
            or registry._leases
            or registry._closing
            or registry._client_operations
            or monitor._owners
            or monitor._running
            or monitor._desired
            or (monitor._transition is not None and not monitor._transition.done())
            or budget["connections"]
            or budget["opening"]
        )

    def _publish_listings(self, venue: str, staged: AdapterCatalog) -> None:
        catalog = self.registry.catalog
        previous = catalog.instruments.list()
        old = {item.instrument_id: item for item in previous if item.venue == venue}
        incoming = tuple(
            item for item in staged.instruments.list() if item.venue == venue
        )
        present = {item.instrument_id for item in incoming}
        if len(present | old.keys()) > _MAX_VENUE_INSTRUMENTS:
            raise PublicTransportError("metadata_capacity")
        # Keep the last provider descriptor separately from unavailable display
        # overlays. A failed refresh cannot erase immutable-version evidence.
        validated = InstrumentCatalog()
        validated.apply_metadata(
            MetadataSnapshot(
                "display-scope",
                0,
                "old",
                tuple(self._listing_metadata[identity] for identity in old),
            )
        )
        for item in incoming:
            prior = self._listing_metadata.get(item.instrument_id)
            if prior is not None:
                _native_identity(
                    str(item.instrument_id),
                    self.venues,
                    coinbase_us_perps=self.coinbase_us_perps,
                )
                validate_quote_instrument(item)
                if item.metadata_source == "unspecified":
                    raise ValueError("verified metadata source is required")
            if prior is not None and (
                prior.base != item.base
                or prior.quote != item.quote
                or prior.settlement != item.settlement
                or item.metadata_asof_wall_ns < prior.metadata_asof_wall_ns
            ):
                raise ValueError("stable native asset identity changed")
        validated.apply_metadata(MetadataSnapshot("display-scope", 0, "new", incoming))
        available = staged.statuses[venue].state in ("available", "degraded")
        stamp = time.time_ns()
        # Tombstones are presentation metadata, never edits to frozen evidence.
        # Refuse excess retained identities instead of forgetting an absent
        # product and permitting its exact ID to be repurposed on a later refresh.
        retired = tuple(
            replace(
                item,
                status="unavailable",
                metadata_version=f"display-unavailable:{stamp}",
            )
            for item in old.values()
            if item.instrument_id not in present
        )
        current = tuple(
            item
            if available or item.status != "active"
            else replace(
                item,
                status="unavailable",
                metadata_version=f"display-unavailable:{stamp}",
            )
            for item in incoming
        )
        candidate = _ScopedCatalog(
            self.venues,
            primary=self.primary,
            coinbase_us_perps=self.coinbase_us_perps,
        )
        candidate.instruments.apply_metadata(
            MetadataSnapshot(
                "display-scope",
                0,
                "display-scope",
                tuple(item for item in previous if item.venue != venue)
                + current
                + retired,
            )
        )
        candidate.adapters = dict(catalog.adapters)
        if venue in staged.adapters:
            candidate.adapters[venue] = staged.adapters[venue]
        candidate.statuses = {**catalog.statuses, venue: staged.statuses[venue]}
        candidate.discovery_receipts = {
            **catalog.discovery_receipts,
            venue: staged.discovery_receipts[venue],
        }
        eligible = self._scope_metadata(candidate)
        # One loop-owned commit: no await, no observable half-refreshed catalog.
        catalog.instruments = candidate.instruments
        catalog.adapters = candidate.adapters
        catalog.statuses = candidate.statuses
        catalog.discovery_receipts = candidate.discovery_receipts
        catalog._authoritative_families.update(staged._authoritative_families)
        self._eligible = eligible
        for item in candidate.instruments.list():
            if item.venue == venue and item.instrument_id in present:
                self._listing_metadata[str(item.instrument_id)] = validated.get(
                    item.instrument_id
                )
        self.starter_ids = self._starters()

    async def refresh_listings(self, venue: str) -> dict[str, str | int]:
        if not isinstance(venue, str) or venue not in self.venues:
            raise ValueError("venue is not admitted for display")
        catalog = self.registry.catalog
        if catalog._discovery_active or self._listings_owned():
            raise PublicTransportError("discovery_in_progress")
        remaining = catalog._discovery_next.get(venue, 0) - time.monotonic()
        if remaining > 0:
            raise PublicTransportError("rate_limited", retry_after=remaining)
        async with self._lifecycle:
            if self._closing or not self._started:
                raise PublicTransportError("closed")
            if catalog._discovery_active or self._listings_owned():
                raise PublicTransportError("discovery_in_progress")
            remaining = catalog._discovery_next.get(venue, 0) - time.monotonic()
            if remaining > 0:
                raise PublicTransportError("rate_limited", retry_after=remaining)
            catalog._discovery_active = True
            staged = _ScopedCatalog(
                (venue,),
                primary=self.primary,
                coinbase_us_perps=self.coinbase_us_perps,
            )
            staged._discovery_next = dict(catalog._discovery_next)
            staged._discovery_denied = set(catalog._discovery_denied)
            try:
                self.transport.check(venue)
                if venue in catalog._discovery_denied:
                    raise PublicTransportError("blocked")
                # Synthetic refresh is exclusively the authored population path.
                # Neither branch starts probes, subscriptions or generic discovery.
                if self._fixture is not None:
                    self.transport._start()
                    self._fixture.populate(staged)
                else:
                    with self.transport.http_scope():
                        await staged.discover_venue(
                            venue,
                            metadata_timeout=min(20, self.transport.remaining_time()),
                        )
                self.transport.check(venue)
                if staged.statuses[venue].state not in ("available", "degraded"):
                    raise PublicTransportError("unavailable")
                self._publish_listings(venue, staged)
            except (Exception, asyncio.CancelledError) as exc:
                if isinstance(exc, PublicTransportError):
                    staged._discovery_next[venue] = max(
                        staged._discovery_next.get(venue, 0),
                        time.monotonic() + max(30, exc.retry_after),
                    )
                budget = self.transport.status()
                blocked = (
                    venue in staged._discovery_denied
                    or venue in budget["blocked"]
                    or isinstance(exc, PublicTransportError)
                    and (exc.reason == "blocked" or exc.status in (401, 403, 451))
                )
                if blocked:
                    staged._discovery_denied.add(venue)
                failed = _ScopedCatalog(
                    (venue,),
                    primary=self.primary,
                    coinbase_us_perps=self.coinbase_us_perps,
                )
                failed.statuses[venue] = VenueStatus(
                    venue,
                    "blocked" if blocked else "unavailable",
                    "metadata_unavailable",
                    (("metadata", "blocked" if blocked else "unavailable"),),
                    time.time_ns(),
                )
                failed.discovery_receipts[venue] = replace(
                    staged.discovery_receipts[venue],
                    state=failed.statuses[venue].state,
                    detail="metadata_unavailable",
                    settled_wall_ns=time.time_ns(),
                )
                self._publish_listings(venue, failed)
                if isinstance(exc, asyncio.CancelledError):
                    raise
                reason = (
                    "blocked"
                    if blocked
                    else budget["state"]
                    if budget["state"] != "open"
                    else "metadata_invalid"
                    if isinstance(exc, ValueError)
                    else exc.reason
                    if isinstance(exc, PublicTransportError)
                    else "unavailable"
                )
                raise PublicTransportError(reason) from None
            finally:
                catalog._discovery_denied.update(staged._discovery_denied)
                catalog._discovery_next[venue] = max(
                    staged._discovery_next.get(venue, 0), time.monotonic() + 30
                )
                catalog._discovery_active = False
        return {
            "venue": venue,
            "active": sum(item.venue == venue for item in self._eligible.values()),
            "total": sum(item.venue == venue for item in catalog.instruments.list()),
        }

    @property
    def gemini_symbols(self) -> tuple[str, ...]:
        """Listed candidates are not verified instruments or subscription permits."""
        if "gemini" not in self.venues or self._closing or not self._started:
            return ()
        adapter = cast(
            "GeminiAdapter | None", self.registry.catalog.adapters.get("gemini")
        )
        return () if adapter is None else adapter.symbols

    def _gemini_product_owned(self, identity: str) -> bool:
        registry, monitor = self.registry, self.monitor
        if any(key.instrument_id == identity for key in registry._entries):
            return True
        if any(
            lease.key.instrument_id == identity for lease in registry._leases.values()
        ):
            return True
        if any(
            item.instrument_id == identity
            for instruments in monitor._owners.values()
            for item in instruments
        ):
            return True
        groups = [*monitor._desired.values(), *monitor._running.values()]
        for group in groups:
            while True:
                if any(item.instrument_id == identity for item in group.instruments):
                    return True
                if group.retiring is None:
                    break
                group = group.retiring
        return False

    async def verify_gemini_product(self, symbol: str) -> Instrument:
        """Verify one listed spot product without acquiring or rewriting live owners."""
        catalog = self.registry.catalog
        if "gemini" not in self.venues:
            raise ValueError("Gemini is not admitted for display")
        if (
            not isinstance(symbol, str)
            or re.fullmatch(_SYMBOLS["gemini"], symbol, re.ASCII) is None
        ):
            raise ValueError("invalid native Gemini symbol")
        identity = f"gemini:ws-v1:spot:{symbol}"

        def admit() -> Instrument | None:
            if self._closing or not self._started:
                raise PublicTransportError("closed")
            self.transport.check("gemini")
            if "gemini" in catalog._discovery_denied:
                raise PublicTransportError("blocked")
            if catalog._discovery_active:
                raise PublicTransportError("discovery_in_progress")
            if symbol not in self.gemini_symbols:
                raise ValueError("Gemini symbol was not listed")
            try:
                previous = catalog.instruments.get(identity)
            except UnknownInstrument:
                previous = None
            if previous is not None and (
                previous.status != "unavailable"
                or not previous.metadata_version.startswith("display-unavailable:")
                or self._gemini_product_owned(identity)
            ):
                raise ValueError("Gemini product is already verified or owned")
            if (
                previous is None
                and sum(
                    item.venue == "gemini" for item in self._listing_metadata.values()
                )
                >= _MAX_VENUE_INSTRUMENTS
            ):
                raise PublicTransportError("metadata_capacity")
            remaining = catalog._discovery_next.get("gemini", 0) - time.monotonic()
            if remaining > 0:
                raise PublicTransportError("rate_limited", retry_after=remaining)
            return previous

        admit()
        async with self._lifecycle:
            previous = admit()
            catalog._discovery_active = True
            retry_after = 30.0
            try:
                self.transport._start()
                async with asyncio.timeout(min(20, self.transport.remaining_time())):
                    if self._fixture is not None:
                        # Authored profiles cannot fall through to provider discovery.
                        verify = getattr(self._fixture, "verify_gemini_product", None)
                        if verify is None:
                            raise PublicTransportError("unsupported")
                        snapshot = await verify(symbol)
                    else:
                        with self.transport.http_scope(), explicit_metadata_requests():
                            adapter = cast("GeminiAdapter", catalog.adapter("gemini"))
                            snapshot = await adapter.discover_symbol(symbol)
                if len(snapshot.instruments) != 1:
                    raise ValueError("Gemini verification requires one exact product")
                instrument = snapshot.instruments[0]
                if (
                    str(instrument.instrument_id) != identity
                    or instrument.venue != "gemini"
                    or instrument.api_family != "ws-v1"
                    or instrument.market_type != "spot"
                    or instrument.native_symbol != symbol
                    or instrument.metadata_status != "verified"
                    or instrument.metadata_source == "unspecified"
                ):
                    raise ValueError("Gemini verification returned unexpected metadata")
                eligible = validate_quote_instrument(instrument)
                if previous is not None:
                    prior = self._listing_metadata[identity]
                    if (
                        prior.base != instrument.base
                        or prior.quote != instrument.quote
                        or prior.settlement != instrument.settlement
                        or instrument.metadata_version == prior.metadata_version
                        or instrument.metadata_asof_wall_ns
                        < prior.metadata_asof_wall_ns
                    ):
                        raise ValueError("stable native asset identity changed")
                    validated = InstrumentCatalog()
                    validated.apply_metadata(
                        MetadataSnapshot("display-scope", 0, "prior", (prior,))
                    )
                    validated.apply_metadata(snapshot)
                    if self._gemini_product_owned(identity):
                        raise PublicTransportError("discovery_in_progress")
                # No await after the final admission check or during publication.
                self.transport.check("gemini")
                if self._closing:
                    raise PublicTransportError("closed")
                if "gemini" in catalog._discovery_denied:
                    raise PublicTransportError("blocked")
                catalog.instruments.apply_metadata(snapshot)
                self._listing_metadata[identity] = instrument
                if eligible:
                    self._eligible[identity] = instrument
                else:
                    self._eligible.pop(identity, None)
                # Explicit additions are directory entries, not future default watches.
                return instrument
            except PublicTransportError as exc:
                retry_after = max(retry_after, exc.retry_after)
                if exc.reason == "blocked" or exc.status in (401, 403, 451):
                    catalog._discovery_denied.add("gemini")
                    self.transport._block("gemini")
                raise
            except TimeoutError:
                self.transport.check("gemini")
                raise PublicTransportError("metadata_timeout") from None
            finally:
                catalog._discovery_next["gemini"] = max(
                    catalog._discovery_next.get("gemini", 0),
                    time.monotonic() + retry_after,
                )
                catalog._discovery_active = False

    def resolve(self, ids: list[str] | tuple[str, ...]) -> tuple[Instrument, ...]:
        if self._closing or not self._started:
            raise ValueError("display metadata is unavailable")
        if not isinstance(ids, (list, tuple)) or len(ids) > 48:
            raise ValueError("display watch capacity exceeded")
        resolved: list[Instrument] = []
        seen: set[str] = set()
        for identity in ids:
            _native_identity(
                identity, self.venues, coinbase_us_perps=self.coinbase_us_perps
            )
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
        if instrument.api_family == "advanced-cde":
            raise ValueError("Coinbase CDE offers quotes only, not candles")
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
                            self._listing_metadata.clear()
                            self.starter_ids = ()

    async def close(self) -> None:
        self._closing = True
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
        await join_owned(self._close_task)
