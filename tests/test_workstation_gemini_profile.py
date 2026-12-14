"""Opt-in Gemini metadata and authored loopback display ownership."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
import json
import socket
import time

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from src.workstation.adapter_catalog import ADAPTER_CLASSES, VenueStatus
from src.workstation.adapters import gemini as gemini_module
from src.workstation.adapters.gemini import GeminiAdapter
from src.workstation.candles import (
    FIXED_SECONDS,
    MAX_LIMIT,
    SECOND,
    parse_native,
    response,
    series_key,
    session_bucket,
    supported_intervals,
)
from src.workstation.cli import _display_profile, parser
from src.workstation.display_profile import DISPLAY_VENUES, DisplayProfile
from src.workstation.events import SubscriptionKey
from src.workstation.instruments import MetadataSnapshot
from src.workstation.transport import (
    PublicTransportError,
    _DISPLAY_POLICY,
    _EXPLICIT_METADATA_REQUEST,
)
from tools.display_fixture import AuthoredMarkets, LABEL


PRIMARY = "gemini:ws-v1:spot:BTCUSD"
ETH = "gemini:ws-v1:spot:ETHUSD"
SOL = "gemini:ws-v1:spot:SOLUSD"
_AUTHORED_PRICES = {"BTCUSD": 100, "ETHUSD": 50, "SOLUSD": 20, "LINKUSD": 10}
_AUTHORED_CANDLE_LIMIT = 120


def details(symbol, *, status="open"):
    base, quote = {
        "BTCUSD": ("BTC", "USD"),
        "ETHUSD": ("ETH", "USD"),
        "SOLUSD": ("SOL", "USD"),
        "LINKUSD": ("LINK", "USD"),
        "BTCGUSD": ("BTC", "GUSD"),
    }[symbol]
    return json.dumps(
        {
            "symbol": symbol,
            "base_currency": base,
            "quote_currency": quote,
            "tick_size": "0.00000001",
            "quote_increment": "0.01",
            "min_order_size": "0.00001",
            "status": status,
            "wrap_enabled": False,
            "product_type": "spot",
            "contract_type": "vanilla",
            "contract_price_currency": quote,
        }
    ).encode()


class GeminiAuthoredMarkets(AuthoredMarkets):
    """Injected Gemini-only metadata and native frames; never an upstream request."""

    def __init__(self):
        adapter = GeminiAdapter(primary_symbol="BTCUSD")
        adapter.symbols = ("BTCUSD", "ETHUSD", "SOLUSD", "LINKUSD")
        self._adapters = {"gemini": adapter}
        self._server = None
        self._port = None
        self._lifecycle = asyncio.Lock()
        self._sockets = {"gemini": set()}
        self.instruments = {}
        for symbol in adapter.symbols:
            item = self._authored_instrument(symbol)
            self.instruments[str(item.instrument_id)] = item
        self.seed_symbols = ("BTCUSD",)
        self.verifications = []
        self.populations = 0
        self.failure = None
        self.entered = None
        self.release = None

    def _authored_instrument(self, symbol):
        item = self._adapters["gemini"]._instrument(
            symbol, details(symbol), time.time_ns()
        )
        return replace(
            item,
            metadata_source=LABEL,
            data_access="available",
            execution_access="unsupported",
        )

    def populate(self, catalog):
        self.populations += 1
        if "gemini" not in catalog.statuses:
            return
        catalog.adapters["gemini"] = self._adapters["gemini"]
        catalog.instruments.apply_metadata(
            MetadataSnapshot(
                LABEL,
                0,
                "authored-gemini",
                tuple(
                    self.instruments[f"gemini:ws-v1:spot:{symbol}"]
                    for symbol in self.seed_symbols
                ),
            )
        )
        catalog.statuses["gemini"] = VenueStatus(
            "gemini", "available", LABEL, (("metadata", "available"),)
        )

    async def verify_gemini_product(self, symbol):
        if symbol not in self._adapters["gemini"].symbols:
            raise ValueError("outside authored Gemini listing")
        self.verifications.append(symbol)
        if self.entered is not None:
            self.entered.set()
            await self.release.wait()
        if self.failure is not None:
            raise self.failure
        item = self._authored_instrument(symbol)
        self.instruments[str(item.instrument_id)] = item
        return MetadataSnapshot(LABEL, item.metadata_asof_wall_ns, "authored", (item,))

    async def candles(self, instrument, interval, limit=300, *, before_ns=None):
        """Parse independent authored Gemini OHLCV without acquiring any history."""
        if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
            raise ValueError("invalid candle limit")
        if self.instruments.get(str(instrument.instrument_id)) != instrument:
            raise ValueError("instrument outside authored Gemini scope")
        if before_ns is not None and (
            not isinstance(before_ns, str)
            or not before_ns.isascii()
            or not before_ns.isdigit()
            or before_ns.startswith("0")
            or len(before_ns) > 19
            or int(before_ns) > 2**63 - 1
        ):
            raise ValueError("invalid candle boundary")
        now = time.time_ns()
        supported = supported_intervals(instrument)
        reasons = [
            "synthetic_authored_display_only",
            "independent_authored_venue_bars_not_retained_tape",
            "authored_recent_only",
            "closed_is_time_boundary_not_completeness",
        ]
        bars = ()
        state = "limited"
        unavailable = False
        if not instrument.streamable or instrument.data_access != "available":
            reasons.append("authored_instrument_unavailable")
            state, unavailable = "unavailable", True
        elif interval not in supported:
            reasons.append("unsupported_interval")
            state, unavailable = "unsupported", True
        elif before_ns is not None:
            reasons.append("authored_older_history_unavailable")
            unavailable = True
        else:
            middle = _AUTHORED_PRICES[instrument.native_symbol]
            width = FIXED_SECONDS[interval] * SECOND
            latest, _ = session_bucket(now, interval)
            count = min(limit, _AUTHORED_CANDLE_LIMIT)
            rows = [
                [
                    start // 1_000_000,
                    f"{middle}.00",
                    f"{middle + 1}.00",
                    f"{middle - 1}.00",
                    f"{middle}.{25 * (1 + start // width % 3):02d}",
                    f"{6 + start // width % 5}.00000000",
                ]
                for start in range(latest - (count - 1) * width, latest + 1, width)
            ]
            bars = parse_native(
                json.dumps(rows).encode(), instrument, interval, count, now
            )
        result = response(
            instrument,
            interval,
            bars,
            source="venue_ohlcv",
            now_ns=now,
            supported=supported,
            reasons=reasons,
            unavailable=unavailable,
        )
        result["series_key"] = series_key(instrument, interval)
        result["history"] = {
            "requested_before_ns": before_ns,
            "next_before_ns": None,
            "state": state,
            "pagination": "recent_only",
            "max_bars": _AUTHORED_CANDLE_LIMIT,
            "update_mode": "poll",
            "poll_interval_ms": 5000,
        }
        return result

    def connect(self, endpoint, **kwargs):
        if endpoint != "wss://ws.gemini.com":
            raise ValueError("outside authored Gemini endpoint")
        if self._server is None or self._port is None:
            raise RuntimeError("authored Gemini fixture is not started")
        return connect(
            f"ws://127.0.0.1:{self._port}/gemini",
            **{**kwargs, "proxy": None, "compression": None},
        )

    async def _serve(self, socket):
        sockets = self._sockets["gemini"]
        if socket.request.path != "/gemini" or len(sockets) >= 10:
            await socket.close(code=1008)
            return
        sockets.add(socket)
        try:
            request = json.loads(await socket.recv())
            params = request.get("params")
            if (
                set(request) != {"id", "method", "params"}
                or request["id"] != "1"
                or request["method"] != "SUBSCRIBE"
                or not isinstance(params, list)
                or not 1 <= len(params) <= 64
                or any(not isinstance(value, str) for value in params)
                or len(set(params)) != len(params)
            ):
                raise ValueError("invalid authored Gemini subscription")
            lanes = []
            for value in params:
                symbol, channel = value.split("@")
                if (
                    symbol != symbol.lower()
                    or symbol.upper() not in self._adapters["gemini"].symbols
                    or channel not in ("bookTicker", "depth20", "trade")
                ):
                    raise ValueError("unknown authored Gemini lane")
                lanes.append((symbol, channel))
            await socket.send(json.dumps({"id": "1", "status": 200}))
            tick = 0
            while True:
                tick += 1
                now = time.time_ns()
                for symbol, channel in lanes:
                    middle = _AUTHORED_PRICES[symbol.upper()]
                    bid, ask = f"{middle}.00", f"{middle + 1}.00"
                    if channel == "depth20":
                        if tick % 4 != 1:
                            continue
                        frame = {
                            "lastUpdateId": tick,
                            "bids": [[bid, "1.00000000"]],
                            "asks": [[ask, "2.00000000"]],
                        }
                    elif channel == "trade":
                        frame = {
                            "s": symbol,
                            "t": tick,
                            "p": bid,
                            "q": "0.10000000",
                            "m": False,
                            "E": now,
                        }
                    else:
                        frame = {
                            "u": tick,
                            "E": now,
                            "s": symbol,
                            "b": bid,
                            "B": "1.00000000",
                            "a": ask,
                            "A": "2.00000000",
                        }
                    await socket.send(json.dumps(frame))
                await asyncio.sleep(0.25)
        except ConnectionClosed:
            pass
        except (ValueError, KeyError, TypeError):
            await socket.close(code=1008, reason="invalid authored subscription")
        finally:
            sockets.discard(socket)


@pytest.fixture(autouse=True)
def no_provider_network(monkeypatch):
    original = socket.socket.connect
    original_ex = socket.socket.connect_ex
    original_dns = socket.getaddrinfo

    def check(host):
        assert host == "127.0.0.1", "Gemini tests permit numeric loopback only"

    def guarded(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            check(address[0])
        return original(sock, address)

    def guarded_ex(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            check(address[0])
        return original_ex(sock, address)

    def guarded_dns(host, *args, **kwargs):
        check(host)
        return original_dns(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_ex)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_dns)
    monkeypatch.setenv("WEB_CONCURRENCY", "1")
    monkeypatch.setenv("UVICORN_WORKERS", "1")


@asynccontextmanager
async def authored_profile(markets=None):
    markets = GeminiAuthoredMarkets() if markets is None else markets
    profile = DisplayProfile(("gemini",), PRIMARY, fixture=markets)
    try:
        await profile.start()
        yield markets, profile
    finally:
        await profile.close()


def ready(profile):
    profile.registry.catalog._discovery_next["gemini"] = time.monotonic() - 1


def test_cli_gemini_requires_explicit_attestation_and_keeps_authored_defaults():
    args = parser().parse_args(
        [
            "display",
            "--authorized-venue",
            "gemini",
            "--primary",
            PRIMARY,
            "--confirm-personal-display",
        ]
    )
    profile = _display_profile(args)
    assert profile.venues == ("gemini",)
    assert profile.primary == PRIMARY
    assert profile.gemini_symbols == ()
    assert profile.registry.catalog.adapters == {}
    assert "gemini" not in ADAPTER_CLASSES
    args.confirm_personal_display = False
    with pytest.raises(ValueError):
        _display_profile(args)
    authored = _display_profile(parser().parse_args(["display", "--authored"]))
    assert authored.venues == DISPLAY_VENUES
    assert authored.primary == "kraken:spot-v2:spot:BTC/USD"
    assert "gemini" not in authored.registry.catalog.statuses


@pytest.mark.parametrize(
    "venues,primary",
    [
        (["gemini"], PRIMARY),
        (("gemini", "gemini"), PRIMARY),
        (("kraken",), PRIMARY),
        (("gemini",), "gemini:ws-v1:spot:btcusd"),
        (("gemini",), "gemini:ws-v1:perpetual:BTCUSD"),
        (("gemini",), "gemini:ws-v2:spot:BTCUSD"),
        (("gemini",), "gemini:ws-v1:spot:" + "A" * 33),
        (("gemini",), None),
    ],
)
def test_typed_profile_rejects_unapproved_identity(venues, primary):
    with pytest.raises(ValueError):
        DisplayProfile(venues, primary)


@pytest.mark.asyncio
async def test_sparse_public_discovery_verifies_only_starters_and_exact_primary(
    monkeypatch, tmp_path
):
    calls = []
    primary = "gemini:ws-v1:spot:BTCGUSD"
    profile = DisplayProfile(("gemini",), primary)
    profile.registry._lock_path = tmp_path / "collector.lock"

    async def fetch(request, **kwargs):
        assert _DISPLAY_POLICY.get() is profile.transport
        assert _EXPLICIT_METADATA_REQUEST.get()
        calls.append(request.endpoint_id)
        if request.endpoint_id == GeminiAdapter.symbols_url:
            return b'["solusd","linkusd","btcgusd"]'
        return details(request.endpoint_id.rsplit("/", 1)[1])

    monkeypatch.setattr(gemini_module, "fetch_public", fetch)
    try:
        await profile.start()
        assert calls == [
            GeminiAdapter.symbols_url,
            GeminiAdapter.details_url + "SOLUSD",
            GeminiAdapter.details_url + "BTCGUSD",
        ]
        assert profile.gemini_symbols == ("SOLUSD", "LINKUSD", "BTCGUSD")
        assert profile.starter_ids == (primary, SOL)
        with pytest.raises(ValueError):
            profile.resolve(("gemini:ws-v1:spot:LINKUSD",))
        ready(profile)
        item = await profile.verify_gemini_product("LINKUSD")
        assert calls[-1] == GeminiAdapter.details_url + "LINKUSD"
        assert len(calls) == 4
        assert profile.resolve((str(item.instrument_id),)) == (item,)
        assert not profile.registry._leases
        assert not profile.monitor._owners
        ready(profile)
        await profile.refresh_listings("gemini")
        assert profile.registry.catalog.adapter("gemini").primary_symbol == "BTCGUSD"
        assert profile.resolve((primary,))[0].native_symbol == "BTCGUSD"
        assert calls[4:] == [
            GeminiAdapter.symbols_url,
            GeminiAdapter.details_url + "SOLUSD",
            GeminiAdapter.details_url + "BTCGUSD",
        ]
        with pytest.raises(ValueError):
            profile.resolve((str(item.instrument_id),))
    finally:
        await profile.close()


@pytest.mark.asyncio
async def test_missing_exact_primary_is_never_substituted(monkeypatch, tmp_path):
    profile = DisplayProfile(("gemini",), PRIMARY)
    profile.registry._lock_path = tmp_path / "collector.lock"
    calls = []

    async def fetch(request, **kwargs):
        calls.append(request.endpoint_id)
        return (
            b'["solusd","linkusd"]'
            if request.endpoint_id == GeminiAdapter.symbols_url
            else details("SOLUSD")
        )

    monkeypatch.setattr(gemini_module, "fetch_public", fetch)
    try:
        await profile.start()
        assert profile.primary == PRIMARY
        assert profile.starter_ids == (SOL,)
        with pytest.raises(ValueError):
            profile.resolve((PRIMARY,))
        assert calls == [
            GeminiAdapter.symbols_url,
            GeminiAdapter.details_url + "SOLUSD",
        ]
    finally:
        await profile.close()


@pytest.mark.asyncio
async def test_append_preserves_active_native_and_quote_owners():
    async with authored_profile() as (markets, profile):
        original = profile.resolve((PRIMARY,))[0]
        key = SubscriptionKey(
            "gemini", "ws-v1", original.instrument_id, "book", depth=20
        )
        lease = await profile.registry.acquire("gemini-profile-owner", key)
        await profile.monitor.replace("gemini-profile-quotes", (original,))
        profile.transport._start()
        before_leases = dict(profile.registry._leases)
        before_owners = dict(profile.monitor._owners)
        supervisor = profile.registry._entries[key].supervisor
        deadline = profile.transport._deadline
        item = await profile.verify_gemini_product("ETHUSD")
        assert profile.resolve((ETH,)) == (item,)
        assert profile.resolve((PRIMARY,))[0] is original
        assert profile.registry.catalog.instruments.get(PRIMARY) is original
        assert profile.registry._leases == before_leases
        assert profile.registry._entries[key].supervisor is supervisor
        assert profile.monitor._owners == before_owners
        assert profile.transport._deadline == deadline
        assert markets.verifications == ["ETHUSD"]
        assert profile.starter_ids == (PRIMARY,)
        assert profile.transport.status()["http_requests"] == 0
        with pytest.raises(ValueError):
            await profile.verify_gemini_product("ETHUSD")
        with pytest.raises(PublicTransportError, match="rate_limited"):
            await profile.verify_gemini_product("SOLUSD")
        await profile.registry.release(lease.lease_id)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "symbol", [None, True, 1, [], "ethusd", " ETHUSD", "ETH/USD", "UNKNOWNUSD"]
)
async def test_unlisted_and_malformed_products_never_acquire(symbol):
    async with authored_profile() as (markets, profile):
        with pytest.raises(ValueError):
            await profile.verify_gemini_product(symbol)
        assert markets.verifications == []
        assert profile.registry.catalog.instruments.list() == profile.resolve(
            (PRIMARY,)
        )


@pytest.mark.asyncio
async def test_verification_refuses_refresh_overlap_and_deadline_race():
    markets = GeminiAuthoredMarkets()
    markets.entered, markets.release = asyncio.Event(), asyncio.Event()
    async with authored_profile(markets) as (_, profile):
        now = [100.0]
        profile.transport._clock = lambda: now[0]
        before = profile.registry.catalog.instruments.list()
        task = asyncio.create_task(profile.verify_gemini_product("ETHUSD"))
        try:
            async with asyncio.timeout(3):
                await markets.entered.wait()
                deadline = profile.transport._deadline
                with pytest.raises(PublicTransportError, match="discovery_in_progress"):
                    await profile.verify_gemini_product("SOLUSD")
                with pytest.raises(PublicTransportError, match="discovery_in_progress"):
                    await profile.refresh_listings("gemini")
                now[0] = deadline
        finally:
            markets.release.set()
        with pytest.raises(PublicTransportError, match="expired"):
            await task
        assert profile.registry.catalog.instruments.list() == before
        assert profile.transport._deadline == deadline
        assert not profile.registry.catalog._discovery_active
        assert profile.transport.status()["http_requests"] == 0


@pytest.mark.asyncio
async def test_denial_is_terminal_without_provider_or_eligibility_fallback(monkeypatch):
    async def forbidden(*args, **kwargs):
        raise AssertionError("authored verification attempted provider fallback")

    monkeypatch.setattr(gemini_module, "fetch_public", forbidden)
    async with authored_profile() as (markets, profile):
        markets.failure = PublicTransportError("blocked", status=451)
        before = profile.registry.catalog.instruments.list()
        with pytest.raises(PublicTransportError, match="blocked"):
            await profile.verify_gemini_product("ETHUSD")
        ready(profile)
        markets.failure = None
        with pytest.raises(PublicTransportError, match="blocked"):
            await profile.verify_gemini_product("ETHUSD")
        assert markets.verifications == ["ETHUSD"]
        assert profile.registry.catalog.instruments.list() == before
        assert profile.denial_reason("gemini") == "display_blocked"
        assert profile.transport.status()["http_requests"] == 0


@pytest.mark.asyncio
async def test_refresh_tombstones_require_explicit_immutable_reverification():
    async with authored_profile() as (_, profile):
        old = await profile.verify_gemini_product("ETHUSD")
        ready(profile)
        await profile.refresh_listings("gemini")
        tombstone = profile.registry.catalog.instruments.get(ETH)
        assert tombstone.status == "unavailable"
        with pytest.raises(ValueError):
            profile.resolve((ETH,))
        primary = profile.resolve((PRIMARY,))[0]
        await profile.monitor.replace("unrelated-primary-owner", (primary,))
        ready(profile)
        new = await profile.verify_gemini_product("ETHUSD")
        assert profile.resolve((ETH,)) == (new,)
        assert new.metadata_version != old.metadata_version
        assert old.status == "active"
        assert tombstone.status == "unavailable"
        assert profile.monitor._owners["unrelated-primary-owner"] == (primary,)


@pytest.mark.asyncio
async def test_tombstone_cannot_republish_old_metadata_evidence(monkeypatch):
    async with authored_profile() as (markets, profile):
        old = await profile.verify_gemini_product("ETHUSD")
        ready(profile)
        await profile.refresh_listings("gemini")
        tombstone = profile.registry.catalog.instruments.get(ETH)
        ready(profile)

        async def old_evidence(symbol):
            return MetadataSnapshot(LABEL, 0, "old", (old,))

        monkeypatch.setattr(markets, "verify_gemini_product", old_evidence)
        with pytest.raises(ValueError):
            await profile.verify_gemini_product("ETHUSD")
        assert profile.registry.catalog.instruments.get(ETH) is tombstone
        with pytest.raises(ValueError):
            profile.resolve((ETH,))
        assert old.status == "active"


@pytest.mark.asyncio
async def test_oversized_listing_is_unavailable_without_detail_fanout(
    monkeypatch, tmp_path
):
    profile = DisplayProfile(("gemini",), PRIMARY)
    profile.registry._lock_path = tmp_path / "collector.lock"
    calls = []

    async def fetch(request, **kwargs):
        calls.append(request.endpoint_id)
        return json.dumps([f"coin{index}usd" for index in range(4097)]).encode()

    monkeypatch.setattr(gemini_module, "fetch_public", fetch)
    try:
        await profile.start()
        assert calls == [GeminiAdapter.symbols_url]
        assert profile.gemini_symbols == ()
        assert profile.starter_ids == ()
        with pytest.raises(ValueError):
            profile.resolve((PRIMARY,))
    finally:
        await profile.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", ["multiple", "wrong_symbol", "unverified"])
async def test_verification_rejects_unexpected_metadata_atomically(
    monkeypatch, mutation
):
    async with authored_profile() as (markets, profile):
        before = profile.registry.catalog.instruments.list()

        async def malformed(symbol):
            item = markets._authored_instrument(symbol)
            if mutation == "multiple":
                instruments = (item, markets._authored_instrument("SOLUSD"))
            elif mutation == "wrong_symbol":
                instruments = (markets._authored_instrument("SOLUSD"),)
            else:
                instruments = (replace(item, metadata_source="unspecified"),)
            return MetadataSnapshot(LABEL, 0, "unexpected", instruments)

        monkeypatch.setattr(markets, "verify_gemini_product", malformed)
        with pytest.raises(ValueError):
            await profile.verify_gemini_product("ETHUSD")
        assert profile.registry.catalog.instruments.list() == before
        assert profile.resolve((PRIMARY,)) == before
        with pytest.raises(ValueError):
            profile.resolve((ETH,))
        assert profile.registry._leases == {}
        assert profile.monitor._owners == {}


@pytest.mark.asyncio
async def test_suspended_verified_product_is_visible_without_subscription_eligibility(
    monkeypatch,
):
    async with authored_profile() as (markets, profile):

        async def suspended(symbol):
            item = replace(markets._authored_instrument(symbol), status="suspended")
            return MetadataSnapshot(LABEL, 0, "suspended", (item,))

        monkeypatch.setattr(markets, "verify_gemini_product", suspended)
        item = await profile.verify_gemini_product("ETHUSD")
        assert item.status == "suspended"
        assert profile.registry.catalog.instruments.get(ETH) is item
        with pytest.raises(ValueError):
            profile.resolve((ETH,))
        assert profile.monitor._owners == {}
        assert profile.registry._leases == {}


@pytest.mark.asyncio
async def test_postfetch_denial_cannot_append_and_refresh_stays_denied():
    markets = GeminiAuthoredMarkets()
    markets.entered, markets.release = asyncio.Event(), asyncio.Event()
    async with authored_profile(markets) as (_, profile):
        before = profile.registry.catalog.instruments.list()
        task = asyncio.create_task(profile.verify_gemini_product("ETHUSD"))
        try:
            async with asyncio.timeout(3):
                await markets.entered.wait()
                profile.registry.catalog._discovery_denied.add("gemini")
        finally:
            markets.release.set()
        with pytest.raises(PublicTransportError, match="blocked"):
            await task
        assert profile.registry.catalog.instruments.list() == before
        assert "gemini" in profile.transport.status()["blocked"]
        ready(profile)
        with pytest.raises(PublicTransportError, match="blocked"):
            await profile.refresh_listings("gemini")
        assert markets.verifications == ["ETHUSD"]


@pytest.mark.asyncio
async def test_verification_timeout_and_capacity_do_not_publish(monkeypatch):
    async with authored_profile() as (markets, profile):
        markets.entered, markets.release = asyncio.Event(), asyncio.Event()
        original = profile.registry.catalog.instruments.list()
        monkeypatch.setattr(profile.transport, "remaining_time", lambda: 0.01)
        with pytest.raises(PublicTransportError, match="metadata_timeout"):
            await profile.verify_gemini_product("ETHUSD")
        assert profile.registry.catalog.instruments.list() == original
        assert not profile.registry.catalog._discovery_active
        markets.entered = None
        ready(profile)
        monkeypatch.setattr("src.workstation.display_profile._MAX_VENUE_INSTRUMENTS", 1)
        with pytest.raises(PublicTransportError, match="metadata_capacity"):
            await profile.verify_gemini_product("ETHUSD")
        assert markets.verifications == ["ETHUSD"]
