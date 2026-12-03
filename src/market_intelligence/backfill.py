"""Offline, revision-aware imports of exact local Binance archive mirrors.

No network, scheduler, implicit authorization, or reserve override. See the
operator archive guide for mirror layouts, public APIs and coverage semantics.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
import os
import re
import shutil
import stat
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Iterable, TypedDict

import pyarrow

from .archive import ArchiveError, ArchiveSpec
from .catalog import Bundle, Cancelled, Catalog, Fact, IntegrityError
from .policy import (
    BINANCE_ARCHIVE,
    PRIVATE_RESEARCH,
    Grant,
    PermissionDenied,
    PermissionExpired,
    ResourceLimit,
    UnknownPermission,
    admit_space,
)
from .rollups import ROLLUP_VERSION, build_rollup

if TYPE_CHECKING:
    from .acquisition import Selection

DAY_NS = 86_400_000_000_000
_EPOCH = date(1970, 1, 1)
_CHECKPOINT_VERSION = "backfill-v1/binance-vision-btcusdt-v2/" + pyarrow.__version__
_MAX_RECEIPT = 4 * 1024 * 1024
_PUBLICATION_BYTES = (
    16 * 1024 * 1024 + _MAX_RECEIPT
)  # Manifest plus bounded journal/index staging.


class _CoverageInterval(TypedDict):
    start_ns: int
    end_ns: int
    status: str


class _ListingInterval(_CoverageInterval):
    key: str | None


@dataclass(frozen=True)
class LocalObject:
    spec: ArchiveSpec
    path: Path
    sidecar: Path
    archive_identity: tuple
    sidecar_identity: tuple
    selection: Selection | None = None
    checksum: bytes = b""

    @property
    def size(self):
        return self.archive_identity[4] + self.sidecar_identity[4]


def calendar_window(mode: str, *, today: date | None = None) -> tuple[date, date]:
    """fixed2025, or the last 365 *completed UTC* days [D-365,D)."""
    today = today or datetime.now(timezone.utc).date()
    if mode == "fixed2025":
        return date(2025, 1, 1), date(2026, 1, 1)
    if mode == "rolling":
        return today - timedelta(days=365), today
    raise ValueError("window must be fixed2025 or rolling")


def _ns(day: date) -> int:
    return (day - _EPOCH).days * DAY_NS


def _window(start: date, end: date) -> None:
    if type(start) is not date or type(end) is not date or not _EPOCH <= start < end:
        raise ValueError("nonempty half-open UTC date window required")
    if end > datetime.now(timezone.utc).date():
        raise ValueError("still-open UTC days cannot be selected")
    if _ns(end) > 2**63 - 1:
        raise ValueError("window exceeds epoch-nanosecond range")


def _scope(legs: Iterable[str], products: Iterable[str]) -> tuple[tuple, tuple]:
    legs, products = tuple(sorted(set(legs))), tuple(sorted(set(products)))
    if not legs or not products:
        raise ValueError("at least one leg and product is required")
    for leg in legs:
        for product in products:
            ArchiveSpec(leg, product, "2025-01-01")
    return legs, products


def expected_specs(
    start: date, end: date, *, legs=("spot", "um"), products=("aggTrades",)
):
    """Closed daily and intersecting closed monthly candidates; never list by glob."""
    _window(start, end)
    legs, products = _scope(legs, products)
    periods = []
    day = start
    while day < end:
        periods.append(day.isoformat())
        day += timedelta(days=1)
    month = start.replace(day=1)
    today = datetime.now(timezone.utc).date()
    while month < end:
        spec = ArchiveSpec("spot", "aggTrades", month.strftime("%Y-%m"))
        if spec.dates[1] <= today:
            periods.append(spec.period)
        month = spec.dates[1]
    return tuple(
        ArchiveSpec(leg, product, period)
        for leg in legs
        for product in products
        for period in periods
    )


def _key(spec: ArchiveSpec) -> str:
    return f"archive:{spec.leg}:{spec.product}:{spec.period}"


def private_directory(path: Path) -> None:
    """Require an owner-controlled directory protected by itself or an ancestor."""
    cursor = Path(path).absolute()
    while True:
        info = cursor.stat(follow_symlinks=False)
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o022
        ):
            raise PermissionDenied(
                "archive directory is not operator-controlled and private"
            )
        if not info.st_mode & 0o077:
            return
        if cursor.parent == cursor:
            raise PermissionDenied("archive directory has no private ancestor")
        cursor = cursor.parent


def _regular(path: Path, root: Path) -> None:
    try:
        path.resolve(strict=True).relative_to(root)
    except (ValueError, OSError) as exc:
        raise IntegrityError("mirror input escapes its local root") from exc
    cursor = path
    while cursor != root:
        if cursor.is_symlink():
            raise IntegrityError("mirror symlinks are not admitted")
        cursor = cursor.parent
    if not stat.S_ISREG(path.stat().st_mode):
        raise IntegrityError("mirror object must be a regular file")


def _file_identity(info: os.stat_result) -> tuple:
    if not stat.S_ISREG(info.st_mode):
        raise IntegrityError("archive input must remain a regular file")
    return (
        info.st_dev,
        info.st_ino,
        info.st_uid,
        info.st_mode,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _identity(path: Path) -> tuple:
    return _file_identity(path.stat(follow_symlinks=False))


def _listed(spec, path, sidecar):
    archive_identity, sidecar_identity = _identity(path), _identity(sidecar)
    if sidecar_identity[4] > 4096:
        raise ArchiveError("oversized checksum")
    return LocalObject(spec, path, sidecar, archive_identity, sidecar_identity)


def _resolver(name="resolve_input"):
    try:
        module = importlib.import_module(".acquisition", __package__)
    except ModuleNotFoundError as exc:
        if exc.name != __package__ + ".acquisition":
            raise
        return None
    return getattr(module, name)


def list_local(
    mirror: Path, specs: Iterable[ArchiveSpec], *, check: Callable = lambda: None
) -> tuple[LocalObject, ...]:
    """Inventory complete named ZIP+sidecar pairs, not proof of their ZIP bodies.

    An installed acquisition pointer is authoritative. A corrupt pointer never
    falls back to a legacy path. Ambiguous legacy copies are rejected.
    """
    mirror = Path(mirror).absolute()
    if mirror.is_symlink() or not mirror.is_dir():
        raise ValueError("local mirror must be an existing nonsymlink directory")
    private_directory(mirror)
    mirror = mirror.resolve()
    inspect = _resolver("inspect_selection")
    result = []
    for spec in specs:
        check()
        selected = inspect(mirror, spec) if inspect is not None else None
        if selected is not None:
            _regular(selected.archive, mirror)
            _regular(selected.sidecar, mirror)
            result.append(
                LocalObject(
                    spec,
                    selected.archive,
                    selected.sidecar,
                    selected.archive_identity,
                    selected.sidecar_identity,
                    selected,
                )
            )
            continue
        cadence = "daily" if len(spec.period) == 10 else "monthly"
        family = Path("spot") if spec.leg == "spot" else Path("futures/um")
        product = "klines" if spec.product == "1m" else spec.product
        relative = family / cadence / product / "BTCUSDT"
        if spec.product == "1m":
            relative /= "1m"
        candidates = (
            mirror / spec.leg / spec.product / spec.basename,
            mirror / "data" / relative / spec.basename,
            mirror / relative / spec.basename,
        )
        pairs = []
        for path in candidates:
            sidecar = path.with_name(path.name + ".CHECKSUM")
            if path.exists() and sidecar.exists():
                _regular(path, mirror)
                _regular(sidecar, mirror)
                pairs.append(_listed(spec, path, sidecar))
        if len(pairs) > 1:
            raise IntegrityError(f"ambiguous mirror copies for {_key(spec)}")
        result.extend(pairs)
    return tuple(result)


def plan_inventory(
    specs: Iterable[ArchiveSpec],
    *,
    start: date,
    end: date,
    legs=("spot", "um"),
    products=("aggTrades",),
) -> dict:
    """Pure calendar/listing control. Never asserts checksum or market coverage."""
    _window(start, end)
    legs, products = _scope(legs, products)
    available = {(spec.leg, spec.product, spec.period): spec for spec in specs}
    selected = {}
    streams = {}
    for leg in legs:
        for product in products:
            intervals: list[_ListingInterval] = []
            day = start
            while day < end:
                monthly = available.get((leg, product, day.strftime("%Y-%m")))
                if (
                    monthly is not None
                    and monthly.dates[1] > datetime.now(timezone.utc).date()
                ):
                    monthly = None
                spec = monthly or available.get((leg, product, day.isoformat()))
                stop = (
                    min(end, spec.dates[1])
                    if spec is not None
                    else day + timedelta(days=1)
                )
                key = _key(spec) if spec is not None else None
                if spec is not None:
                    selected[key] = {
                        "leg": leg,
                        "product": product,
                        "period": spec.period,
                        "start_ns": max(_ns(start), spec.start_ns),
                        "end_ns": min(_ns(end), spec.end_ns),
                    }
                status = "listed_only" if key else "missing"
                if (
                    intervals
                    and intervals[-1]["status"] == status
                    and intervals[-1]["key"] == key
                ):
                    intervals[-1]["end_ns"] = _ns(stop)
                else:
                    intervals.append(
                        {
                            "start_ns": _ns(day),
                            "end_ns": _ns(stop),
                            "status": status,
                            "key": key,
                        }
                    )
                day = stop
            streams[f"{leg}:{product}"] = intervals
    return {
        "start_ns": _ns(start),
        "end_ns": _ns(end),
        "evidence": "listing_only",
        "selected": selected,
        "object_count": len(selected),
        "streams": streams,
        "missing_days": sum(
            (x["end_ns"] - x["start_ns"]) // DAY_NS
            for intervals in streams.values()
            for x in intervals
            if x["status"] == "missing"
        ),
    }


def plan(
    mirror: Path,
    *,
    start: date,
    end: date,
    legs=("spot", "um"),
    products=("aggTrades",),
    cadence: str = "canonical",
    catalog: Catalog | None = None,
) -> dict:
    legs, products = _scope(legs, products)
    if cadence not in {"canonical", "daily"}:
        raise ValueError("cadence must be canonical or daily")
    specs = expected_specs(start, end, legs=legs, products=products)
    objects = list_local(
        mirror,
        (spec for spec in specs if cadence == "canonical" or len(spec.period) == 10),
    )
    result = plan_inventory(
        (obj.spec for obj in objects),
        start=start,
        end=end,
        legs=legs,
        products=products,
    )
    result["listed_input_bytes"] = sum(obj.size for obj in objects)
    usage = shutil.disk_usage(catalog.root if catalog is not None else mirror)
    result["filesystem"] = {
        "capacity_bytes": usage.total,
        "free_bytes": usage.free,
        "used_bytes": usage.used,
        "absolute_reserve_floor_bytes": (usage.total + 4) // 5,
        "retained_copies_already_in_used_bytes": True,
        "scope": "catalog filesystem" if catalog is not None else "mirror filesystem",
    }
    return result


def load_grant(path: Path) -> Grant:
    """Read an operator-owned private rights document, never a request payload."""
    path = Path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise PermissionDenied(
                "grant must be an operator-owned private regular file (0600)"
            )
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise PermissionDenied("grant document exceeds limit")
    values = json.loads(raw)
    for name in ("start_date", "end_date"):
        values[name] = date.fromisoformat(values[name])
    values["destination_root"] = Path(values["destination_root"])
    for name in ("operations", "archive_legs", "archive_products"):
        values[name] = frozenset(values[name])
    return Grant(**values)


def _grant_identity(path: Path):
    info = path.stat(follow_symlinks=False)
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_uid,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


class _Admission:
    def __init__(
        self,
        catalog: Catalog,
        grant: Grant | None,
        cancel,
        timeout,
        grant_file: Path | None = None,
        file_identity=None,
    ):
        if grant is None or grant.status == "unknown":
            raise UnknownPermission("explicit trusted local archive grant required")
        if grant.status != "granted":
            raise PermissionDenied("archive grant is denied")
        if (
            grant.source != BINANCE_ARCHIVE
            or grant.purpose != PRIVATE_RESEARCH
            or not {"archive", "checksum"} <= grant.operations
        ):
            raise PermissionDenied(
                "grant does not authorize private archive and checksum import"
            )
        self.grant, self.cancel = grant, cancel
        self.grant_file, self.file_identity = grant_file, file_identity
        private_directory(grant.destination_root)
        private_directory(catalog.root)
        self.root = grant.destination_root.resolve(strict=True)
        if grant.destination_root.is_symlink() or catalog.root.is_symlink():
            raise PermissionDenied("destination cannot be a symlink")
        try:
            catalog.root.resolve(strict=True).relative_to(self.root)
        except ValueError as exc:
            raise PermissionDenied("catalog is outside the grant destination") from exc
        self.identity = (self.root.stat().st_dev, self.root.stat().st_ino)
        self.catalog_identity = (catalog.root.stat().st_dev, catalog.root.stat().st_ino)
        self.catalog = catalog
        remaining = (grant.expires_at_ns - time.time_ns()) / 1_000_000_000
        self.deadline = time.monotonic() + min(timeout, grant.max_seconds, remaining)
        self.source_bytes = 0
        self._guards: tuple[tuple[Path, tuple[int, ...]], ...] = ()
        self.check()

    def check(self):
        if self.grant_file is not None:
            try:
                unchanged = _grant_identity(self.grant_file) == self.file_identity
            except OSError as exc:
                raise PermissionDenied("archive grant file was withdrawn") from exc
            if not unchanged:
                raise PermissionDenied("archive grant file changed during import")
        if self.cancel is not None and self.cancel():
            raise Cancelled("archive import cancelled")
        if time.time_ns() >= self.grant.expires_at_ns:
            raise PermissionExpired("archive grant expired")
        if time.monotonic() >= self.deadline:
            raise PermissionExpired("archive grant deadline elapsed")
        private_directory(self.root)
        private_directory(self.catalog.root)
        info, target = self.root.stat(), self.catalog.root.stat()
        if (
            self.root.is_symlink()
            or self.catalog.root.is_symlink()
            or self.identity != (info.st_dev, info.st_ino)
            or self.catalog_identity != (target.st_dev, target.st_ino)
        ):
            raise PermissionDenied("authorized destination identity changed")
        if self.grant.destination_root.resolve(
            strict=True
        ) != self.root or not self.catalog.root.resolve(strict=True).is_relative_to(
            self.root
        ):
            raise PermissionDenied("authorized destination path changed")
        for path, expected in self._guards:
            if _identity(path) != expected:
                raise IntegrityError("archive input changed during bounded work")

    def consume_source(self, size: int):
        self.check()
        if size > self.grant.max_bytes - self.source_bytes:
            raise ResourceLimit("local import byte budget exceeded")
        self.source_bytes += size

    @contextmanager
    def guard(self, *files: tuple[Path, tuple[int, ...]]):
        previous = self._guards
        self._guards = previous + files
        try:
            self.check()
            yield
            self.check()
        finally:
            self._guards = previous

    def preflight(self, objects):
        if len(objects) * 2 > self.grant.max_requests:
            raise ResourceLimit("local object/sidecar operation budget exceeded")
        total = 0
        for obj in objects:
            self.spec(obj.spec)
            if (
                max(obj.archive_identity[4], obj.sidecar_identity[4])
                > self.grant.max_request_bytes
            ):
                raise ResourceLimit(
                    "archive input exceeds grant per-object byte budget"
                )
            if (
                obj.selection is not None
                and obj.selection.parquet_size > self.grant.max_partition_bytes
            ):
                raise ResourceLimit(
                    "validated acquisition partition exceeds grant budget"
                )
            total += obj.size
        if total > self.grant.max_bytes:
            raise ResourceLimit("local import byte budget exceeded")

    def spec(self, spec: ArchiveSpec):
        self.check()
        if (
            spec.leg not in self.grant.archive_legs
            or spec.product not in self.grant.archive_products
            or not self.grant.start_date
            <= spec.dates[0]
            < spec.dates[1]
            <= self.grant.end_date
        ):
            raise PermissionDenied(f"archive outside grant scope: {_key(spec)}")

    def space(self, peak: int, partition: int):
        self.check()
        if (
            partition > self.grant.max_partition_bytes
            or peak > self.grant.max_staging_bytes
        ):
            raise ResourceLimit("archive partition/staging grant budget exceeded")
        admit_space(self.catalog.root, peak, partition)
        self.check()


def _blocks(path, expected, check, consume=lambda size: None):
    """Read only the admitted stat length, with no unbudgeted EOF probe."""
    check()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb", buffering=0) as stream:
        remaining = expected[4]
        while True:
            check()
            if (
                _file_identity(os.fstat(stream.fileno())) != expected
                or _identity(path) != expected
            ):
                raise IntegrityError("archive input changed during bounded read")
            if not remaining:
                break
            size = min(1024 * 1024, remaining)
            consume(size)
            block = stream.read(size)
            if len(block) != size:
                raise IntegrityError("archive input changed during bounded read")
            remaining -= size
            yield block
    check()


def _hash(
    path: Path,
    check: Callable,
    *,
    expected=None,
    limit=None,
    consume=lambda size: None,
) -> tuple[str, int]:
    expected = _identity(path) if expected is None else expected
    if limit is not None and expected[4] > limit:
        raise ResourceLimit("archive proof exceeds byte budget")
    digest = hashlib.sha256()
    for block in _blocks(path, expected, check, consume):
        digest.update(block)
    return digest.hexdigest(), expected[4]


def _resolve_source(mirror: Path, obj: LocalObject, admission: _Admission):
    admission.spec(obj.spec)
    if obj.selection is not None:
        selected = _resolver()(
            mirror,
            obj.spec,
            selection=obj.selection,
            check=admission.check,
            consume=admission.consume_source,
        )
        if selected is None or selected[0] != obj.path:
            raise IntegrityError("acquisition selection changed during import")
        checksum = selected[1]
    else:
        checksum = b"".join(
            _blocks(
                obj.sidecar,
                obj.sidecar_identity,
                admission.check,
                admission.consume_source,
            )
        )
    obj = replace(obj, checksum=checksum)
    match = re.fullmatch(rb"([0-9a-fA-F]{64}) [ *]([^\r\n]+)\r?\n?", checksum)
    if match is None or match[2] != obj.spec.basename.encode("ascii"):
        raise ArchiveError("checksum must name exactly the selected ZIP")
    if obj.selection is not None:
        digest, size = obj.selection.sha, obj.archive_identity[4]
    else:
        digest, size = _hash(
            obj.path,
            admission.check,
            expected=obj.archive_identity,
            limit=admission.grant.max_request_bytes,
            consume=admission.consume_source,
        )
    if digest != match[1].decode("ascii").lower():
        raise ArchiveError("source SHA256 mismatch before conversion")
    return obj, (digest, hashlib.sha256(checksum).hexdigest(), size)


def _json(value) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("ascii")


def _sync(path: Path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _converted_checkpoint(
    catalog: Catalog,
    descriptor: dict,
    admission: _Admission,
    partition: int,
    build: Callable,
) -> tuple[Path, dict]:
    name = hashlib.sha256(_json(descriptor)).hexdigest()
    root = catalog.root / "archive-checkpoints"
    if root.is_symlink():
        raise IntegrityError("checkpoint directory cannot be a symlink")
    root.mkdir(mode=0o700, exist_ok=True)
    private_directory(root)
    destination = root / name
    if destination.exists():
        if destination.is_symlink():
            raise IntegrityError("checkpoint cannot be a symlink")
        receipts = tuple(destination.glob("*.json"))
        if len(receipts) != 1:
            raise IntegrityError("checkpoint receipt missing or ambiguous")
        receipt = receipts[0]
        _regular(receipt, root)
        receipt_identity = _identity(receipt)
        if receipt_identity[4] > _MAX_RECEIPT:
            raise IntegrityError("checkpoint metadata exceeds bounded receipt")
        raw = b"".join(_blocks(receipt, receipt_identity, admission.check))
        if hashlib.sha256(raw).hexdigest() != receipt.stem:
            raise IntegrityError("checkpoint metadata checksum mismatch")
        saved = json.loads(raw)
        if saved["descriptor"] != descriptor:
            raise IntegrityError("checkpoint input identity mismatch")
        path, meta = destination / "fact.parquet", saved["meta"]
        _regular(path, root)
        if _hash(path, admission.check, limit=partition) != (
            meta["parquet_sha256"],
            meta["parquet_bytes"],
        ):
            raise IntegrityError("checkpoint Parquet checksum mismatch")
        return path, meta
    admission.space(2 * partition + _MAX_RECEIPT, partition)
    staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=root))
    try:
        path = staging / "fact.parquet"
        meta = build(path)
        admission.check()
        if meta["parquet_bytes"] > partition:
            raise ResourceLimit("converted partition exceeds grant budget")
        raw = _json({"descriptor": descriptor, "meta": meta})
        if len(raw) > _MAX_RECEIPT:
            raise ResourceLimit("checkpoint metadata exceeds bounded receipt")
        receipt = staging / (hashlib.sha256(raw).hexdigest() + ".json")
        fd = os.open(receipt, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        _sync(staging)
        admission.check()
        os.rename(staging, destination)
        _sync(root)
        return destination / "fact.parquet", meta
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def _convert(spec, source, checksum, destination, admission):
    from .acquisition import convert_bounded

    partition = admission.grant.max_partition_bytes
    source_size = _identity(source)[4]

    def check():
        staged = destination.stat().st_size if destination.exists() else 0
        admission.space(max(0, 2 * partition - staged) + _MAX_RECEIPT, partition)

    return asyncio.run(
        convert_bounded(
            spec,
            source,
            checksum,
            destination,
            max_output_bytes=partition,
            max_archive_bytes=source_size,
            max_decoded_bytes=32 * 1024**3,
            check=check,
        )
    )


def _checkpoint(
    catalog: Catalog, obj: LocalObject, identity: tuple, admission: _Admission
) -> tuple[Path, dict]:
    descriptor = {
        "version": _CHECKPOINT_VERSION,
        "key": _key(obj.spec),
        "source_sha256": identity[0],
        "checksum_sha256": identity[1],
    }

    def build(path):
        with admission.guard(
            (obj.path, obj.archive_identity), (obj.sidecar, obj.sidecar_identity)
        ):
            meta = _convert(obj.spec, obj.path, obj.checksum, path, admission)
        if (
            meta["source_sha256"] != identity[0]
            or meta["checksum_sha256"] != identity[1]
        ):
            raise IntegrityError("source changed after revision discovery")
        return meta

    return _converted_checkpoint(
        catalog, descriptor, admission, admission.grant.max_partition_bytes, build
    )


def _rollup_checkpoint(catalog, path, meta, admission):
    descriptor = {"version": ROLLUP_VERSION, "parent_sha256": meta["parquet_sha256"]}
    with admission.guard((path, _identity(path))):
        return _converted_checkpoint(
            catalog,
            descriptor,
            admission,
            min(8 * 1024 * 1024, admission.grant.max_partition_bytes),
            lambda destination: build_rollup(path, meta, destination, admission.check),
        )


def _equivalent(month: dict, alternative: dict):
    """Compare every overlapping day, including an incomplete daily alternative."""
    for day in month["days"].keys() & alternative["days"].keys():
        left, right = month["days"][day], alternative["days"][day]
        if left != right:
            raise IntegrityError(f"monthly/daily economic or ID conflict on {day}")


def _coverage(
    facts: dict[str, Fact], *, start: date, end: date, legs: tuple, products: tuple
) -> dict:
    result = {}
    for leg in legs:
        for product in products:
            days = {}
            for key, fact in facts.items():
                if not key.startswith("archive:"):
                    continue
                meta = fact.meta
                if (
                    meta.get("leg") != leg
                    or meta.get("product") != product
                    or "days" not in meta
                ):
                    continue
                low, high = meta["selection_start_ns"], meta["selection_end_ns"]
                for day, detail in meta["days"].items():
                    stamp = _ns(date.fromisoformat(day))
                    if low <= stamp < high:
                        if day in days:
                            raise IntegrityError("canonical archive selection overlaps")
                        days[day] = detail
            seams = []
            intervals: list[_CoverageInterval] = []
            previous = None
            covered = 0
            day = start
            statuses = {}
            while day < end:
                detail = days.get(day.isoformat())
                status = (
                    "missing"
                    if detail is None
                    else "validated_rows"
                    if detail["rows"]
                    else "empty_unverified"
                )
                if detail is not None and detail["rows"]:
                    if product == "1m" and detail["rows"] != 1440:
                        status = "partial_minutes"
                    if previous is not None:
                        prior_day, prior = previous
                        adjacent = day - prior_day == timedelta(days=1)
                        if detail["first_event_ns"] <= prior["last_event_ns"]:
                            raise IntegrityError("archive seam time overlap/regression")
                        if product == "1m":
                            continuous = (
                                detail["first_event_ns"] - prior["last_event_ns"]
                                == 60_000_000_000
                            )
                        else:
                            delta = detail["first_id"] - prior["last_id"]
                            if delta <= 0:
                                raise IntegrityError("archive seam ID overlap/conflict")
                            continuous = delta == 1
                        sparse = leg == "um" and product == "trades"
                        seam_status = (
                            "verified"
                            if adjacent and continuous
                            else "sparse_id_domain"
                            if adjacent and sparse
                            else "gap"
                        )
                        seam = {
                            "left": prior_day.isoformat(),
                            "right": day.isoformat(),
                            "status": seam_status,
                        }
                        if product == "aggTrades":
                            seam["constituent_gap"] = (
                                detail["first_constituent_id"]
                                - prior["last_constituent_id"]
                                - 1
                            )
                        seams.append(seam)
                        if seam_status == "gap":
                            status = "seam_gap"
                    previous = day, detail
                if status == "validated_rows":
                    covered += 1
                statuses[day] = status
                if intervals and intervals[-1]["status"] == status:
                    intervals[-1]["end_ns"] = _ns(day + timedelta(days=1))
                else:
                    intervals.append(
                        {
                            "start_ns": _ns(day),
                            "end_ns": _ns(day + timedelta(days=1)),
                            "status": status,
                        }
                    )
                day += timedelta(days=1)
            weeks = []
            monday = start - timedelta(days=start.weekday())
            while monday < end:
                stop = monday + timedelta(days=7)
                inside = [monday + timedelta(days=i) for i in range(7)]
                weeks.append(
                    {
                        "start_ns": _ns(monday),
                        "end_ns": _ns(stop),
                        "covered_days": sum(
                            statuses.get(d) == "validated_rows" for d in inside
                        ),
                        "calendar_complete": all(
                            statuses.get(d) == "validated_rows" for d in inside
                        ),
                    }
                )
                monday = stop
            expected = (end - start).days
            result[f"{leg}:{product}"] = {
                "start_ns": _ns(start),
                "end_ns": _ns(end),
                "expected_days": expected,
                "covered_days": covered,
                "calendar_complete": covered == expected,
                "annual_complete": start == date(start.year, 1, 1)
                and end == date(start.year + 1, 1, 1)
                and covered == expected,
                "market_completeness": "not_certified_by_archive_rows",
                "intervals": intervals,
                "weeks": weeks,
                "seams": seams,
            }
    return result


def backfill(
    catalog: Catalog,
    mirror: Path,
    *,
    start: date,
    end: date,
    grant: Grant | Path | None = None,
    legs=("spot", "um"),
    products=("aggTrades",),
    cancel: Callable[[], bool] | None = None,
    timeout: float = 3600,
    cadence: str = "canonical",
) -> Bundle:
    """Validate/re-list a local mirror, checkpoint each object, publish one snapshot.

    All requested streams are replaced over [start,end); unrelated facts/context
    survive. Missing/empty intervals remain explicit, never zero observations.
    Same-period changed bytes are new source revisions. A monthly replacement
    must prove equality with *every* overlapping daily alternative and old daily
    selection. Failure leaves current untouched and completed checkpoints reusable.
    """
    # Enter before validating user parameters so rejected/missing/no-op imports
    # are durable catalog attempts too. Cancellation is checked inside the lease.
    admission = None

    def fence():
        if admission is not None:
            admission.check()
        return False

    with catalog.writer("archive-backfill", timeout=timeout, cancel=fence) as writer:
        _window(start, end)
        legs, products = _scope(legs, products)
        if cadence not in {"canonical", "daily"}:
            raise ValueError("cadence must be canonical or daily")
        grant_file = grant if isinstance(grant, Path) else None
        file_identity = _grant_identity(grant_file) if grant_file is not None else None
        if isinstance(grant, Path):
            grant = load_grant(grant)
        admission = _Admission(
            catalog, grant, cancel, timeout, grant_file, file_identity
        )
        grant = admission.grant
        admission.check()
        if not grant.start_date <= start < end <= grant.end_date:
            raise PermissionDenied("requested window outside archive grant scope")
        if (
            not set(legs) <= grant.archive_legs
            or not set(products) <= grant.archive_products
        ):
            raise PermissionDenied("requested streams outside archive grant scope")
        candidates = (
            spec
            for spec in expected_specs(start, end, legs=legs, products=products)
            if grant.start_date <= spec.dates[0]
            and spec.dates[1] <= grant.end_date
            and (cadence == "canonical" or len(spec.period) == 10)
        )
        objects = list_local(mirror, candidates, check=admission.check)
        admission.preflight(objects)
        current = writer.current
        old_facts = current.facts if current else {}
        available = {_key(obj.spec): obj.spec for obj in objects}
        for key, old in old_facts.items():
            meta = old.meta
            if (
                not key.startswith("archive:")
                or meta.get("leg") not in legs
                or meta.get("product") not in products
            ):
                continue
            spec = ArchiveSpec(meta["leg"], meta["product"], meta["period"])
            if cadence == "daily" and len(spec.period) != 10:
                continue
            if (
                spec.start_ns < _ns(end)
                and _ns(start) < spec.end_ns
                and grant.start_date <= spec.dates[0]
                and spec.dates[1] <= grant.end_date
            ):
                available.setdefault(key, spec)
        inventory = plan_inventory(
            available.values(), start=start, end=end, legs=legs, products=products
        )
        # Local disappearance is not a retraction. Retain verified published facts
        # inside the new window, but do not let them mask a present corrupt revision.
        # max_bytes admits raw pairs exactly once. Codec, normalized proof and
        # transfer work have independent partition/decoded-size and time bounds.
        validated = {}
        resolve_validated = _resolver("resolve_validated")
        for obj in objects:
            obj, identity = _resolve_source(Path(mirror), obj, admission)
            reusable = (
                resolve_validated(
                    Path(mirror),
                    obj.spec,
                    check=admission.check,
                    selection=obj.selection,
                )
                if obj.selection is not None
                else None
            )
            if reusable is None:
                path, meta = _checkpoint(catalog, obj, identity, admission)
            else:
                path, meta = reusable
                if (
                    meta["source_sha256"] != identity[0]
                    or meta["checksum_sha256"] != identity[1]
                    or meta["source_bytes"] != identity[2]
                ):
                    raise IntegrityError("acquisition selection changed during import")
                if meta["parquet_bytes"] > grant.max_partition_bytes:
                    raise ResourceLimit(
                        "validated acquisition partition exceeds grant budget"
                    )
            validated[_key(obj.spec)] = (path, meta)
        for key in available.keys() - validated.keys():
            old = old_facts[key]
            if old.size > grant.max_partition_bytes:
                raise ResourceLimit("retained archive partition exceeds grant budget")
            retained_path = catalog._fact_path(old)
            with admission.guard((retained_path, _identity(retained_path))):
                validated[key] = (
                    catalog.path(
                        old,
                        timeout=max(0.001, admission.deadline - time.monotonic()),
                        cancel=fence,
                    ),
                    old.meta,
                )
        for key, (_, monthly) in validated.items():
            if len(monthly["period"]) != 7 or key not in inventory["selected"]:
                continue
            for _, alternative in validated.values():
                if len(alternative["period"]) == 10 and (
                    alternative["leg"],
                    alternative["product"],
                ) == (monthly["leg"], monthly["product"]):
                    _equivalent(monthly, alternative)
            for old_key, old in old_facts.items():
                alternative = old.meta
                if (
                    old_key.startswith("archive:")
                    and len(alternative.get("period", "")) == 10
                    and (alternative.get("leg"), alternative.get("product"))
                    == (monthly["leg"], monthly["product"])
                ):
                    _equivalent(monthly, alternative)
        facts = {
            key: fact
            for key, fact in old_facts.items()
            if not any(
                key.startswith(f"{kind}:{leg}:{product}:")
                for kind in ("archive", "rollup")
                for leg in legs
                for product in products
            )
        }

        def put(key, path, meta):
            old = old_facts.get(key)
            if (
                old is not None
                and old.sha256 == meta["parquet_sha256"]
                and old.size == meta["parquet_bytes"]
            ):
                return Fact(old.sha256, old.size, meta)
            admission.space(meta["parquet_bytes"] + _MAX_RECEIPT, meta["parquet_bytes"])
            expected = _identity(path)
            if expected[4] != meta["parquet_bytes"]:
                raise IntegrityError("validated partition changed before transfer")
            with admission.guard((path, expected)):
                fact = writer.put(path, meta)
            if (fact.sha256, fact.size) != (
                meta["parquet_sha256"],
                meta["parquet_bytes"],
            ):
                raise IntegrityError("validated partition changed during transfer")
            return fact

        for key, selection in inventory["selected"].items():
            path, original = validated[key]
            rights = dict(
                selection_start_ns=selection["start_ns"],
                selection_end_ns=selection["end_ns"],
                evidence_class="historical_archive",
                rights_expires_ns=grant.expires_at_ns,
                rights_reference="operator-authorized private archive research",
            )
            meta = dict(original, **rights)
            prior_fact = old_facts.get(key)
            if (
                prior_fact is not None
                and prior_fact.meta.get("source_sha256") != meta["source_sha256"]
            ):
                meta["supersedes_source_sha256"] = prior_fact.meta.get("source_sha256")
            elif (
                prior_fact is not None and "supersedes_source_sha256" in prior_fact.meta
            ):
                meta["supersedes_source_sha256"] = prior_fact.meta[
                    "supersedes_source_sha256"
                ]
            facts[key] = put(key, path, meta)
            rollup_key = key.replace("archive:", "rollup:", 1)
            old_rollup = old_facts.get(rollup_key)
            if (
                old_rollup is not None
                and old_rollup.meta.get("schema_version") == ROLLUP_VERSION
                and old_rollup.meta.get("parent_sha256") == facts[key].sha256
                and old_rollup.meta.get("source_sha256") == meta["source_sha256"]
                and old_rollup.meta.get("checksum_sha256") == meta["checksum_sha256"]
            ):
                rollup_meta = dict(old_rollup.meta, **rights)
                facts[rollup_key] = Fact(
                    old_rollup.sha256, old_rollup.size, rollup_meta
                )
            else:
                rollup_path, rollup_meta = _rollup_checkpoint(
                    catalog, path, original, admission
                )
                if rollup_meta["parent_sha256"] != facts[key].sha256:
                    raise IntegrityError("rollup parent identity mismatch")
                facts[rollup_key] = put(
                    rollup_key, rollup_path, dict(rollup_meta, **rights)
                )
        selected_coverage = _coverage(
            facts, start=start, end=end, legs=legs, products=products
        )
        context = dict(current.context) if current else {}
        merged_coverage = dict(context.get("archive", {}).get("coverage", {}))
        merged_coverage.update(selected_coverage)
        context["archive"] = {
            "version": 1,
            "start_ns": _ns(start),
            "end_ns": _ns(end),
            "legs": list(legs),
            "products": list(products),
            "cadence": cadence,
            "coverage": merged_coverage,
        }
        context["default_start_ns"], context["default_valid_ns"] = _ns(start), _ns(end)
        classes = {
            fact.meta.get("evidence_class", "unknown") for fact in facts.values()
        }
        context["evidence_class"] = (
            next(iter(classes))
            if len(classes) == 1
            else "mixed"
            if classes
            else "unavailable"
        )
        partition = max(
            (
                facts[selected].size
                for key in inventory["selected"]
                for selected in (key, key.replace("archive:", "rollup:", 1))
            ),
            default=0,
        )
        admission.space(_PUBLICATION_BYTES, partition)
        admission.check()
        return writer.publish(facts, context)


def coverage(
    catalog: Catalog, *, bundle_id: str | None = None, known_ns: int | None = None
) -> dict:
    """Read versioned requested bounds/coverage without scanning historical bodies."""
    with catalog.pin(
        bundle_id=bundle_id, known_ns=known_ns, verify_all=False
    ) as bundle:
        return {
            "bundle": bundle.id,
            "known_ns": bundle.known_ns,
            "archive": bundle.context.get("archive"),
        }
