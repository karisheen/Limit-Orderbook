"""Fail-closed, operator-supplied research rights and bounded acquisition.

Constructing a grant is not rights clearance. No grants are installed implicitly.
Only the fixed historical archive and separately cleared public HLP routes exist.
"""

from __future__ import annotations

import asyncio
import calendar
import json
import re
import shutil
import threading
import time
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import AsyncGenerator


PRIVATE_RESEARCH = "private_local_research"
BINANCE_ARCHIVE = "binance_archive"
HYPERLIQUID_HLP = "hyperliquid_hlp"
HLP_ADDRESS = "0xdfc24b077bc1425ad1dea75bcb6f8158e10df303"
HLP_POPULATION = f"{HLP_ADDRESS}:default_dex"


class PolicyError(ValueError):
    code = "denied"


class UnknownPermission(PolicyError):
    code = "unknown"


class PermissionDenied(PolicyError):
    code = "denied"


class PermissionExpired(PolicyError):
    code = "expired"


class ResourceLimit(PolicyError):
    code = "resource_limit"


def _integer(value: int, name: str, *, positive: bool = False) -> None:
    if type(value) is not int or value < int(positive):
        raise ValueError(
            f"{name} must be a {'positive' if positive else 'nonnegative'} integer"
        )


def admit_space(path: Path, incremental_bytes: int, partition_bytes: int) -> None:
    """Admit incremental *peak* bytes, including staging, against actual free space.

    The inclusive reserve is max(ceil(capacity / 5), 2 * largest partition).
    The supplied path must already exist on the actual destination filesystem.
    There is deliberately no capacity override, force flag, or small-data bypass.
    """
    _integer(incremental_bytes, "incremental_bytes")
    _integer(partition_bytes, "partition_bytes")
    usage = shutil.disk_usage(Path(path).resolve(strict=True))
    reserve = max((usage.total + 4) // 5, 2 * partition_bytes)
    if usage.free < incremental_bytes + reserve:
        raise ResourceLimit(
            f"disk reserve unmet: free={usage.free}, peak={incremental_bytes}, "
            f"reserve={reserve}, capacity={usage.total}"
        )


@dataclass(frozen=True, slots=True)
class Grant:
    """Externally established rights, never inferred from public accessibility.

    Dates are inclusive start/exclusive end. Operations and populations must be
    exact source-specific values; destination_root is an existing private root.
    Limits cover this grant's lifetime, except max_seconds/max_request_bytes
    (per operation) and staging/partition (concurrent peak). Evidence identifies
    the operator's independently retained source/terms/approval record.
    """

    id: str
    source: str
    operations: frozenset[str]
    population: str
    start_date: date
    end_date: date
    destination_root: Path
    expires_at_ns: int
    max_requests: int
    max_bytes: int
    max_request_bytes: int
    max_seconds: int
    max_partition_bytes: int
    max_staging_bytes: int
    rights_reference: str
    purpose: str = PRIVATE_RESEARCH
    status: str = "unknown"
    archive_legs: frozenset[str] = frozenset()
    archive_products: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("grant id is required")
        if self.source not in (BINANCE_ARCHIVE, HYPERLIQUID_HLP):
            raise PermissionDenied("source has no approved acquisition route")
        if self.purpose != PRIVATE_RESEARCH:
            raise PermissionDenied("only private local research is supported")
        expected = (
            frozenset({"archive", "checksum"})
            if self.source == BINANCE_ARCHIVE
            else frozenset({"hlp_state", "hlp_context"})
        )
        if (
            not isinstance(self.operations, frozenset)
            or not self.operations
            or not self.operations <= expected
        ):
            raise PermissionDenied("operations must be exact and source-specific")
        population = "BTCUSDT" if self.source == BINANCE_ARCHIVE else HLP_POPULATION
        if self.population != population:
            raise PermissionDenied("population is outside the fixed source scope")
        if self.source == BINANCE_ARCHIVE:
            if (
                not isinstance(self.archive_legs, frozenset)
                or not self.archive_legs
                or not self.archive_legs <= {"spot", "um"}
                or not isinstance(self.archive_products, frozenset)
                or not self.archive_products
                or not self.archive_products <= {"aggTrades", "trades", "1m"}
            ):
                raise PermissionDenied(
                    "archive legs and products must be explicitly scoped"
                )
        elif self.archive_legs or self.archive_products:
            raise PermissionDenied("archive scopes cannot authorize HLP access")
        if type(self.start_date) is not date or type(self.end_date) is not date:
            raise ValueError("date scope must use dates, not timestamps or strings")
        if self.start_date >= self.end_date:
            raise ValueError("date scope must be nonempty and half-open")
        if not isinstance(self.destination_root, Path):
            raise ValueError("destination_root must be a Path")
        if self.status not in {"unknown", "denied", "granted"}:
            raise ValueError("invalid permission status")
        if self.status == "granted" and (
            not isinstance(self.rights_reference, str)
            or not self.rights_reference.strip()
        ):
            raise UnknownPermission("independent source rights evidence is required")
        for name in (
            "expires_at_ns",
            "max_requests",
            "max_bytes",
            "max_request_bytes",
            "max_seconds",
            "max_partition_bytes",
            "max_staging_bytes",
        ):
            _integer(getattr(self, name), name, positive=True)


@dataclass(frozen=True, slots=True)
class RequestPlan:
    method: str
    url: str
    body: bytes | None = None
    headers: tuple[tuple[str, str], ...] = (("Accept-Encoding", "identity"),)


@dataclass(slots=True)
class _Account:
    grant: Grant
    root: Path
    root_identity: tuple[int, int]
    revoked: bool = False
    requests: int = 0
    bytes: int = 0
    staging: int = 0


def _archive_route(leg: str, product: str, period: str, checksum: bool):
    if leg not in {"spot", "um"} or product not in {"aggTrades", "trades", "1m"}:
        raise PermissionDenied("unsupported archive leg or product")
    if type(checksum) is not bool or not isinstance(period, str):
        raise PermissionDenied("invalid archive selector")
    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", period):
            start = date.fromisoformat(period)
            end = start + timedelta(days=1)
            cadence = "daily"
        elif re.fullmatch(r"[0-9]{4}-[0-9]{2}", period):
            start = date.fromisoformat(period + "-01")
            end = start + timedelta(
                days=calendar.monthrange(start.year, start.month)[1]
            )
            cadence = "monthly"
        else:
            raise ValueError("invalid ISO date")
    except (ValueError, OverflowError) as exc:
        raise PermissionDenied("invalid archive period") from exc
    market = "spot" if leg == "spot" else "futures/um"
    dataset = "klines" if product == "1m" else product
    interval = "/1m" if product == "1m" else ""
    filename = f"BTCUSDT-{product}-{period}.zip" + (".CHECKSUM" if checksum else "")
    url = f"https://data.binance.vision/data/{market}/{cadence}/{dataset}/BTCUSDT{interval}/{filename}"
    return RequestPlan("GET", url), start, end


class Policy:
    """Process-local, serialized budget accounting; empty means deny everything.

    A process restart requires a newly reviewed grant/remaining-budget record;
    this object is not a durable approval ledger or an acquisition scheduler.
    """

    def __init__(self) -> None:
        self._accounts: dict[str, _Account] = {}
        self._lock = threading.RLock()

    def install(self, grant: Grant) -> None:
        """Install external authorization, not an authorization decision itself."""
        with self._lock:
            if grant.id in self._accounts:
                raise PermissionDenied("grant ids cannot be replaced or reset")
            try:
                root = grant.destination_root.resolve(strict=True)
                stat = root.stat()
                if not root.is_dir():
                    raise PermissionDenied(
                        "destination root must be an existing private directory"
                    )
            except OSError as exc:
                raise PermissionDenied("destination root is unavailable") from exc
            self._accounts[grant.id] = _Account(grant, root, (stat.st_dev, stat.st_ino))

    def revoke(self, grant_id: str) -> None:
        with self._lock:
            account = self._accounts.get(grant_id)
            if account is None:
                raise UnknownPermission("no such grant")
            account.revoked = True

    def _check(self, grant_id: str) -> _Account:
        account = self._accounts.get(grant_id)
        if account is None:
            raise UnknownPermission("source permission is unknown")
        if account.revoked or account.grant.status == "denied":
            raise PermissionDenied("source permission is denied or revoked")
        if account.grant.status == "unknown":
            raise UnknownPermission("source permission is unknown")
        if time.time_ns() >= account.grant.expires_at_ns:
            raise PermissionExpired("source permission has expired")
        if account.grant.source == HYPERLIQUID_HLP:
            today = date(1970, 1, 1) + timedelta(
                days=time.time_ns() // 86_400_000_000_000
            )
            if not account.grant.start_date <= today < account.grant.end_date:
                raise PermissionExpired("public HLP observation date scope has expired")
        return account

    @staticmethod
    def _destination(account: _Account, destination: Path) -> Path:
        path = Path(destination)
        if not path.is_absolute() or ".." in path.parts:
            raise PermissionDenied("destination must be an absolute contained path")
        try:
            root = account.grant.destination_root.resolve(strict=True)
            stat = root.stat()
            resolved = path.resolve(strict=False)
            parent_device = path.parent.stat().st_dev
        except OSError as exc:
            raise PermissionDenied("granted destination is unavailable") from exc
        if root != account.root or (stat.st_dev, stat.st_ino) != account.root_identity:
            raise PermissionDenied("granted destination root has changed")
        if parent_device != account.root_identity[0]:
            raise PermissionDenied(
                "destination filesystem differs from the granted root"
            )
        if resolved == account.root or not resolved.is_relative_to(account.root):
            raise PermissionDenied("destination escapes the granted private root")
        if not path.parent.is_dir():
            raise PermissionDenied("destination parent must already exist")
        return path

    def begin_archive(
        self,
        grant_id: str,
        *,
        leg: str,
        product: str,
        period: str,
        destination: Path,
        staging_bytes: int,
        partition_bytes: int,
        checksum: bool = False,
    ) -> Permit:
        plan, start, end = _archive_route(leg, product, period, checksum)
        with self._lock:
            grant = self._check(grant_id).grant
            if leg not in grant.archive_legs or product not in grant.archive_products:
                raise PermissionDenied("archive leg/product is outside the grant")
            return self._begin(
                grant_id,
                BINANCE_ARCHIVE,
                "checksum" if checksum else "archive",
                "BTCUSDT",
                start,
                end,
                destination,
                staging_bytes,
                partition_bytes,
                plan,
            )

    def begin_hlp(
        self,
        grant_id: str,
        *,
        operation: str,
        observation_date: date,
        destination: Path,
        staging_bytes: int,
        partition_bytes: int,
    ) -> Permit:
        if operation not in {"hlp_state", "hlp_context"}:
            raise PermissionDenied(
                "only the exact public HLP parent/default DEX is supported"
            )
        if type(observation_date) is not date:
            raise PermissionDenied("observation_date must be a date")
        # A current endpoint cannot supply an arbitrary historical observation.
        today = date(1970, 1, 1) + timedelta(days=time.time_ns() // 86_400_000_000_000)
        if observation_date != today:
            raise PermissionDenied("HLP endpoint only observes the current UTC date")
        body = {"type": "metaAndAssetCtxs", "dex": ""}
        if operation == "hlp_state":
            body = {"type": "clearinghouseState", "user": HLP_ADDRESS, "dex": ""}
        plan = RequestPlan(
            "POST",
            "https://api.hyperliquid.xyz/info",
            json.dumps(body, separators=(",", ":")).encode("ascii"),
            (("Accept-Encoding", "identity"), ("Content-Type", "application/json")),
        )
        return self._begin(
            grant_id,
            HYPERLIQUID_HLP,
            operation,
            HLP_POPULATION,
            observation_date,
            observation_date + timedelta(days=1),
            destination,
            staging_bytes,
            partition_bytes,
            plan,
        )

    def _begin(
        self,
        grant_id,
        source,
        operation,
        population,
        start,
        end,
        destination,
        staging_bytes,
        partition_bytes,
        plan,
    ) -> Permit:
        _integer(staging_bytes, "staging_bytes", positive=True)
        _integer(partition_bytes, "partition_bytes", positive=True)
        with self._lock:
            account = self._check(grant_id)
            grant = account.grant
            if source != grant.source or population != grant.population:
                raise PermissionDenied("grant does not cover this source/population")
            if operation not in grant.operations:
                raise PermissionDenied("grant does not cover this operation")
            if start < grant.start_date or end > grant.end_date:
                raise PermissionDenied("request exceeds the granted date scope")
            path = self._destination(account, destination)
            if (
                partition_bytes > grant.max_partition_bytes
                or partition_bytes > staging_bytes
            ):
                raise ResourceLimit("partition exceeds the granted/planned staging cap")
            if account.staging + staging_bytes > grant.max_staging_bytes:
                raise ResourceLimit("concurrent staging cap exceeded")
            if (
                account.requests >= grant.max_requests
                or account.bytes >= grant.max_bytes
            ):
                raise ResourceLimit("grant request or byte budget exhausted")
            if source == HYPERLIQUID_HLP and account.requests >= 2:
                raise ResourceLimit("public HLP pilot is limited to two requests")
            # Reserve pending peaks across grants on the same filesystem too.
            device = path.parent.stat().st_dev
            pending = sum(
                item.staging
                for item in self._accounts.values()
                if item.root_identity[0] == device
            )
            admit_space(path.parent, pending + staging_bytes, partition_bytes)
            self._check(grant_id)
            account.requests += (
                1  # Attempts are charged; never refund a failed request.
            )
            account.staging += staging_bytes
            expires_at_ns = grant.expires_at_ns
            if source == HYPERLIQUID_HLP:
                expires_at_ns = min(
                    expires_at_ns,
                    (end - date(1970, 1, 1)).days * 86_400_000_000_000,
                )
            return Permit(
                self,
                account,
                path,
                plan,
                staging_bytes,
                partition_bytes,
                expires_at_ns,
            )


class Permit:
    """One charged request; recheck before each read/write and final publication.

    Use as a context manager, consume bytes before retaining them, and finish
    before publication. close releases staging only, never requests/bytes.
    aiter_bytes supplies the enforcing transport: no requester URL, proxy,
    credentials, redirects, retries, cookies, or automatic decompression.
    """

    def __init__(
        self,
        policy,
        account,
        destination,
        plan,
        staging_bytes,
        partition_bytes,
        expires_at_ns,
    ):
        self._policy = policy
        self._account = account
        self._destination_path: Path = destination
        self._plan: RequestPlan = plan
        self._staging = staging_bytes
        self._partition = partition_bytes
        now = time.monotonic_ns()
        self._deadline = now + account.grant.max_seconds * 1_000_000_000
        self._expires_at_ns = expires_at_ns
        self._expiry_deadline = now + expires_at_ns - time.time_ns()
        self._bytes = 0
        self._closed = False
        self._transport_started = False

    @property
    def destination(self) -> Path:
        return self._destination_path

    @property
    def plan(self) -> RequestPlan:
        return self._plan

    def __enter__(self) -> Permit:
        self.check()
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def check(self) -> None:
        with self._policy._lock:
            if self._closed:
                raise PermissionDenied("permit is closed")
            self._policy._check(self._account.grant.id)
            if (
                time.monotonic_ns() >= self._expiry_deadline
                or time.time_ns() >= self._expires_at_ns
            ):
                raise PermissionExpired("source permission has expired")
            if time.monotonic_ns() >= self._deadline:
                raise ResourceLimit("operation deadline exhausted")
            self._policy._destination(self._account, self.destination)

    def remaining_seconds(self) -> float:
        self.check()
        return max(
            0.000000001,
            min(
                self._deadline - time.monotonic_ns(),
                self._expiry_deadline - time.monotonic_ns(),
                self._expires_at_ns - time.time_ns(),
            )
            / 1_000_000_000,
        )

    def consume(self, size: int) -> None:
        """Charge before exposing/storing a received chunk; zero still rechecks."""
        _integer(size, "size")
        with self._policy._lock:
            self.check()
            grant = self._account.grant
            limit = min(grant.max_request_bytes, self._partition, self._staging)
            if grant.source == HYPERLIQUID_HLP:
                limit = min(limit, 1 << 20)
            self._bytes += size
            self._account.bytes += size
            if self._bytes > limit or self._account.bytes > grant.max_bytes:
                self.close()
                raise ResourceLimit("request, partition or grant byte cap exceeded")
            # Other users share the volume: admission is not a durable allocation.
            # Counting the full remaining reservation is intentionally conservative.
            device = self.destination.parent.stat().st_dev
            pending = sum(
                item.staging
                for item in self._policy._accounts.values()
                if item.root_identity[0] == device
            )
            admit_space(self.destination.parent, pending, self._partition)

    def finish(self) -> None:
        self.check()  # Expiry/revocation after the final byte still prevents success.
        self.close()

    def close(self) -> None:
        with self._policy._lock:
            if not self._closed:
                self._account.staging -= self._staging
                self._closed = True

    async def aiter_bytes(self) -> AsyncGenerator[bytes, None]:
        """Explicit bounded network operation, only after separate external grant.

        The caller owns private staging/cleanup. No output is committed here.
        Consume in one task using async for; use contextlib.aclosing on this
        iterator when stopping early. Each awaited I/O uses the same absolute
        operation deadline, including connection setup and trickling headers.
        """
        import httpx

        with self._policy._lock:
            self.check()
            if self._transport_started:
                raise PermissionDenied("a permit cannot issue another request")
            self._transport_started = True
        try:
            async with httpx.AsyncClient(
                trust_env=False,
                follow_redirects=False,
                timeout=self.remaining_seconds(),
            ) as client:
                stream = client.stream(
                    self.plan.method,
                    self.plan.url,
                    content=self.plan.body,
                    headers=dict(self.plan.headers),
                )
                async with asyncio.timeout(self.remaining_seconds()):
                    response = await stream.__aenter__()
                try:
                    self.check()
                    if response.status_code != 200:
                        raise PermissionDenied(
                            f"source returned HTTP {response.status_code}; stop"
                        )
                    if (
                        response.headers.get("content-encoding", "identity").lower()
                        != "identity"
                    ):
                        raise PermissionDenied("unexpected response content encoding")
                    chunks = response.aiter_raw()
                    while True:
                        try:
                            async with asyncio.timeout(self.remaining_seconds()):
                                chunk = await anext(chunks)
                        except StopAsyncIteration:
                            break
                        self.consume(len(chunk))
                        yield chunk
                        self.check()
                    self.finish()
                finally:
                    await stream.__aexit__(None, None, None)
        except (TimeoutError, httpx.TimeoutException) as exc:
            # Rights/date expiry is distinct from a resource deadline.
            self.check()
            raise ResourceLimit("network deadline exhausted") from exc
        finally:
            self.close()
