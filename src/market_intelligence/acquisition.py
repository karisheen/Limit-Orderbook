"""Explicit bounded archive acquisition; importing and planning never contact a source."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import aclosing, closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import date, timedelta
import errno
import fcntl
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import re
import resource
import shutil
import signal
import sqlite3
import stat
import time
import uuid

from .archive import ArchiveSpec, convert
from .policy import (
    BINANCE_ARCHIVE,
    Grant,
    PermissionDenied,
    PermissionExpired,
    Policy,
    ResourceLimit,
    admit_space,
)

_LEDGER = ".acquisition.sqlite"
_MAX_SELECTIONS = 192
_METADATA_RESERVE = 1 << 20


def _json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _private_path(path: Path) -> None:
    """Require an owner-controlled path beneath an owner-only boundary."""
    current = path.resolve(strict=True)
    while True:
        info = current.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise PermissionDenied(
                "grant, rights and destination paths must be owner controlled"
            )
        if not info.st_mode & 0o077:
            return
        if current.parent == current:
            raise PermissionDenied(
                "a private destination or private ancestor is required"
            )
        current = current.parent


def _file_identity(info):
    return (
        info.st_dev,
        info.st_ino,
        info.st_uid,
        info.st_mode,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _grant_snapshot(path):
    _private_path(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            identity = _file_identity(info)
            if info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise PermissionDenied("grant file must be owner controlled")
            if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
                raise PermissionDenied(
                    "grant must be a regular local file of at most 64 KiB"
                )
            data = stream.read(65537)
            if (
                len(data) != info.st_size
                or _file_identity(os.fstat(stream.fileno())) != identity
                or _file_identity(path.lstat()) != identity
            ):
                raise PermissionDenied("grant file changed during acquisition")
    except OSError as exc:
        raise PermissionDenied("grant file changed or is unavailable") from exc
    values = json.loads(data)
    for key in ("start_date", "end_date"):
        values[key] = date.fromisoformat(values[key])
    values["destination_root"] = Path(values["destination_root"])
    for key in ("operations", "archive_legs", "archive_products"):
        values[key] = frozenset(values[key])
    grant = Grant(**values)
    if grant.rights_reference.startswith("/"):
        _private_path(Path(grant.rights_reference))
    return grant, identity, hashlib.sha256(data).hexdigest()


def load_grant(path: Path) -> Grant:
    """Read only an explicitly supplied, identity-fenced local authorization."""
    return _grant_snapshot(path)[0]


def selections(start: date, end: date, *, legs, products, cadence="daily"):
    """Calendar-discover at most 31 days; completion is checked again at execution."""
    if not 0 < (end - start).days <= 31 or cadence not in {"daily", "monthly"}:
        raise ValueError("request a nonempty interval of at most 31 days")
    if cadence == "monthly" and (start.day != 1 or end.day != 1):
        raise ValueError("monthly interval must use whole calendar months")
    periods = []
    cursor = start
    while cursor < end:
        period = cursor.isoformat() if cadence == "daily" else cursor.strftime("%Y-%m")
        periods.append(period)
        cursor = cursor + timedelta(days=1) if cadence == "daily" else end
    result = tuple(
        ArchiveSpec(leg, product, period)
        for period in periods
        for leg in sorted(set(legs))
        for product in sorted(set(products))
    )
    if not result or len(result) > _MAX_SELECTIONS:
        raise ValueError("empty or oversized archive selection")
    return result


def _key(spec):
    return f"{spec.leg}/{spec.product}/{spec.period}"


def _checksum(spec, data):
    match = re.fullmatch(rb"([0-9a-fA-F]{64}) [ *]([^\r\n]+)\r?\n?", data)
    if len(data) > 4096 or match is None or match[2] != spec.basename.encode("ascii"):
        raise ValueError("checksum must be one exact named SHA256 record")
    return match[1].decode("ascii").lower()


def _hash(path, check=None):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            if check is not None:
                check()
            block = stream.read(1 << 20)
            if not block:
                return digest.hexdigest()
            digest.update(block)


def _contained(root, path):
    if path.is_symlink() or not path.resolve().is_relative_to(root):
        raise PermissionDenied("mirror path escapes its private root")
    return path


def _read_db(root):
    path = _contained(root, root / _LEDGER)
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)


@dataclass(frozen=True)
class Selection:
    """Metadata-only pin; none of these paths have been content-verified."""

    archive: Path
    sidecar: Path
    parquet: Path
    metadata: Path
    archive_size: int
    sidecar_size: int
    parquet_size: int
    metadata_size: int
    archive_identity: tuple
    sidecar_identity: tuple
    parquet_identity: tuple
    metadata_identity: tuple
    revision: str
    sha: str
    checksum_sha: str
    parquet_sha: str
    metadata_sha: str


def inspect_selection(mirror: Path, spec: ArchiveSpec) -> Selection | None:
    """Inspect one selected immutable generation without reading any body."""
    root = mirror.resolve(strict=True)
    if not os.path.lexists(root / _LEDGER):
        return None
    with closing(_read_db(root)) as db:
        row = db.execute(
            "SELECT revision,sha,checksum_sha,parquet_sha,metadata_sha FROM selected WHERE key=?",
            (_key(spec),),
        ).fetchone()
    if row is None:
        return None
    if any(re.fullmatch("[0-9a-f]{64}", value) is None for value in row):
        raise ValueError("invalid immutable mirror manifest")
    directory = _contained(root, root / "raw" / _key(spec) / row[0])
    paths = tuple(
        _contained(root, directory / name)
        for name in (
            spec.basename,
            spec.basename + ".CHECKSUM",
            "validated.parquet",
            "metadata.json",
        )
    )
    identities = tuple(_file_identity(path.lstat()) for path in paths)
    if any(not stat.S_ISREG(identity[3]) for identity in identities):
        raise ValueError("selected generation must contain regular files")
    sizes = tuple(identity[4] for identity in identities)
    if sizes[1] > 4096 or sizes[3] > _METADATA_RESERVE:
        raise ValueError("oversized selected checksum or validation metadata")
    return Selection(*paths, *sizes, *identities, *row)


def _read_selected(path, identity, *, check, consume, collect=False):
    """Stream exactly the admitted size, fencing both the descriptor and name."""
    accumulator = bytearray() if collect else hashlib.sha256()
    if check is not None:
        check()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb", buffering=0) as stream:

        def fence():
            if check is not None:
                check()
            if (
                _file_identity(os.fstat(stream.fileno())) != identity
                or _file_identity(path.lstat()) != identity
            ):
                raise PermissionDenied("selected file identity changed")

        remaining = identity[4]
        fence()
        while remaining:
            size = min(remaining, 1 << 20)
            if consume is not None:
                consume(size)
            fence()
            block = stream.read(size)
            if len(block) != size:
                raise ValueError("selected file truncated")
            remaining -= size
            if isinstance(accumulator, bytearray):
                accumulator.extend(block)
            else:
                accumulator.update(block)
            fence()
        fence()
    return (
        bytes(accumulator)
        if isinstance(accumulator, bytearray)
        else accumulator.hexdigest()
    )


def resolve_input(
    mirror: Path, spec: ArchiveSpec, *, check=None, selection=None, consume=None
) -> tuple[Path, bytes] | None:
    """Verify an inspected pair only after the caller admits its read budget."""
    if check is not None:
        check()
    selected = selection if selection is not None else inspect_selection(mirror, spec)
    if selected is None:
        return None
    data = _read_selected(
        selected.sidecar,
        selected.sidecar_identity,
        check=check,
        consume=consume,
        collect=True,
    )
    if (
        hashlib.sha256(data).hexdigest() != selected.checksum_sha
        or _checksum(spec, data) != selected.sha
    ):
        raise ValueError("selected checksum integrity failure")
    if (
        _read_selected(
            selected.archive, selected.archive_identity, check=check, consume=consume
        )
        != selected.sha
    ):
        raise ValueError("selected archive integrity failure")
    return selected.archive, data


def resolve_validated(
    mirror: Path, spec: ArchiveSpec, *, check=None, selection=None, consume=None
) -> tuple[Path, dict] | None:
    """Verify an inspected normalized partition under a separate proof budget."""
    if check is not None:
        check()
    selected = selection if selection is not None else inspect_selection(mirror, spec)
    if selected is None:
        return None
    data = _read_selected(
        selected.metadata,
        selected.metadata_identity,
        check=check,
        consume=consume,
        collect=True,
    )
    if hashlib.sha256(data).hexdigest() != selected.metadata_sha:
        raise ValueError("selected metadata integrity failure")
    metadata = json.loads(data)
    if (
        metadata["source_sha256"] != selected.sha
        or metadata["checksum_sha256"] != selected.checksum_sha
        or metadata["parquet_sha256"] != selected.parquet_sha
        or (metadata["leg"], metadata["product"], metadata["period"])
        != (spec.leg, spec.product, spec.period)
    ):
        raise ValueError("selected validation metadata identity failure")
    if (
        _read_selected(
            selected.parquet, selected.parquet_identity, check=check, consume=consume
        )
        != selected.parquet_sha
    ):
        raise ValueError("selected Parquet integrity failure")
    return selected.parquet, metadata


def load_inventory(path: Path) -> dict:
    """Bounded imported inventory of mounted ZIP/sidecar paths; no URLs or crawl."""
    if path.stat().st_size > _METADATA_RESERVE:
        raise ValueError("inventory exceeds 1 MiB")
    rows = json.loads(path.read_bytes())
    if not isinstance(rows, list) or len(rows) > _MAX_SELECTIONS:
        raise ValueError("inventory must be a bounded list")
    result = {}
    for row in rows:
        if set(row) != {"leg", "product", "period", "archive", "checksum"}:
            raise ValueError("invalid mounted inventory record")
        spec = ArchiveSpec(row["leg"], row["product"], row["period"])
        key = _key(spec)
        if key in result:
            raise ValueError("duplicate inventory selection")
        pair = tuple(Path(row[name]) for name in ("archive", "checksum"))
        if any(not item.is_absolute() for item in pair):
            raise ValueError("mounted inventory paths must be absolute local paths")
        if pair[0].name != spec.basename or pair[1].name != spec.basename + ".CHECKSUM":
            raise ValueError("mounted inventory basename mismatch")
        result[key] = pair
    return result


def plan(mirror: Path, specs, *, inventory=None) -> list[dict]:
    """Read-only offline plan; listed/present never means source completeness."""
    today = date(1970, 1, 1) + timedelta(days=time.time_ns() // 86_400_000_000_000)
    result = []
    for spec in specs:
        pair = inspect_selection(mirror, spec) if mirror.exists() else None
        result.append(
            {
                "key": _key(spec),
                "completed_utc": spec.dates[1] <= today,
                "selected": pair is not None,
                "mounted": inventory is not None and _key(spec) in inventory,
                "action": "recheck_checksum" if pair else "discover_checksum",
                "network": False,
            }
        )
    return result


def _sync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write(path, data):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _convert_worker(
    spec, archive, checksum, destination, output_cap, archive_cap, decoded_cap, sender
):
    """A private child changes only its own process limits and permissions."""
    os.umask(0o077)
    lease_fd = None
    try:
        lease_fd = os.open(
            destination.with_name(destination.name + ".lease"),
            os.O_RDWR | os.O_NOFOLLOW,
        )
        fcntl.flock(lease_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        resource.setrlimit(resource.RLIMIT_FSIZE, (output_cap, output_cap))
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        metadata = convert(
            spec,
            archive,
            checksum,
            destination,
            max_archive_bytes=archive_cap,
            max_decoded_bytes=decoded_cap,
        )
        result: dict[str, dict | str | bool] = {"metadata": metadata}
    except Exception as exc:
        resource_failure = isinstance(exc, OSError) and exc.errno in {
            errno.EFBIG,
            errno.ENOSPC,
        }
        resource_failure = resource_failure or any(
            message in str(exc).lower()
            for message in ("file too large", "no space left on device")
        )
        result = {"error": str(exc), "resource": resource_failure}
    finally:
        if lease_fd is not None:
            os.close(lease_fd)
    try:
        encoded = _json(result).encode()
        if len(encoded) > _METADATA_RESERVE:
            encoded = b'{"error":"validation metadata exceeds cap","resource":true}'
        sender.send_bytes(encoded)
    finally:
        sender.close()


async def convert_bounded(
    spec: ArchiveSpec,
    archive: Path,
    checksum: bytes,
    destination: Path,
    *,
    max_output_bytes: int,
    max_archive_bytes: int,
    max_decoded_bytes: int,
    check,
) -> dict:
    """Validate to disk under a child-only hard file cap; never buffer a partition.

    ``check`` must revalidate caller rights, deadline and actual filesystem reserve.
    It runs before spawning, every 25 ms while decoding/hashing/readback, and before
    returning. The qualified codec is unchanged; only small metadata crosses IPC.
    """
    for cap in (max_output_bytes, max_archive_bytes, max_decoded_bytes):
        if type(cap) is not int or cap <= 0:
            raise ValueError("conversion caps must be positive integers")
    if not isinstance(archive, Path) or not isinstance(destination, Path):
        raise ValueError("bounded disk conversion requires Path inputs and output")
    if os.path.lexists(destination):
        raise ValueError("conversion destination must not exist")
    check()
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=_convert_worker,
        args=(
            spec,
            archive,
            checksum,
            destination,
            max_output_bytes,
            max_archive_bytes,
            max_decoded_bytes,
            sender,
        ),
    )
    started = succeeded = False
    lease = destination.with_name(destination.name + ".lease")
    lease_created = False
    try:
        fd = os.open(lease, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        lease_created = True
        process.start()
        started = True
        sender.close()
        result = None
        while True:
            check()
            if receiver.poll():
                try:
                    result = json.loads(receiver.recv_bytes(_METADATA_RESERVE))
                except EOFError:
                    break
                break
            if not process.is_alive():
                break
            await asyncio.sleep(0.025)
        if result is None:
            raise ResourceLimit("conversion worker stopped before validated completion")
        if "error" in result:
            error = ResourceLimit if result["resource"] else ValueError
            raise error(result["error"])
        check()
        if destination.stat().st_size > max_output_bytes:
            raise ResourceLimit("validated output exceeds hard partition cap")
        succeeded = True
        return result["metadata"]
    finally:
        if started:
            if process.is_alive():
                process.kill()
            process.join()
            process.close()
        receiver.close()
        sender.close()
        if started and not succeeded:
            destination.unlink(missing_ok=True)
        if lease_created:
            lease.unlink(missing_ok=True)


class _Run:
    def __init__(self, root, grant, db, grant_file=None):
        self.root, self.grant, self.db = root, grant, db
        self.grant_file = grant_file
        self.grant_identity = self.grant_sha = None
        if grant_file is not None:
            actual, self.grant_identity, self.grant_sha = _grant_snapshot(grant_file)
            if actual != grant:
                raise PermissionDenied(
                    "grant file changed or was revoked during acquisition"
                )
        identity = root.stat()
        self.identity = (identity.st_dev, identity.st_ino)
        values = asdict(grant)
        values.update(
            start_date=grant.start_date.isoformat(),
            end_date=grant.end_date.isoformat(),
            destination_root=str(root),
            root_identity=self.identity,
        )
        for name in ("operations", "archive_legs", "archive_products"):
            values[name] = sorted(values[name])
        fingerprint = hashlib.sha256(_json(values).encode()).hexdigest()
        now = time.time_ns()
        with db:
            db.execute(
                "INSERT OR IGNORE INTO grants VALUES (?,?,?,?,0,0,?)",
                (
                    grant.id,
                    fingerprint,
                    now,
                    min(grant.expires_at_ns, now + grant.max_seconds * 1_000_000_000),
                    now,
                ),
            )
        row = db.execute(
            "SELECT fingerprint,deadline,seen FROM grants WHERE id=?", (grant.id,)
        ).fetchone()
        if row[0] != fingerprint:
            raise PermissionDenied("grant identity changed; counters cannot be reset")
        if now < row[2]:
            raise ResourceLimit(
                "wall clock regressed behind durable acquisition accounting"
            )
        self.seen = now
        self.deadline = row[1]
        self.monotonic_deadline = time.monotonic_ns() + self.deadline - now
        self.authority = Policy()
        self.authority.install(grant)
        self.check()

    def check(self):
        if self.grant_file is not None:
            try:
                identity = _file_identity(self.grant_file.lstat())
            except OSError as exc:
                raise PermissionDenied(
                    "grant file changed or was revoked during acquisition"
                ) from exc
            if identity != self.grant_identity:
                raise PermissionDenied(
                    "grant file changed or was revoked during acquisition"
                )
        info = self.root.stat()
        if (info.st_dev, info.st_ino) != self.identity:
            raise PermissionDenied("mirror root identity changed")
        now = time.time_ns()
        if now < self.seen:
            raise ResourceLimit("wall clock regressed during acquisition")
        self.seen = now
        if now >= self.grant.expires_at_ns:
            raise PermissionExpired("source grant expired")
        if now >= self.deadline or time.monotonic_ns() >= self.monotonic_deadline:
            raise ResourceLimit("persistent acquisition deadline exhausted")

    def conversion_check(self):
        self.check()
        admit_space(
            self.root,
            2 * self.grant.max_partition_bytes + _METADATA_RESERVE,
            self.grant.max_partition_bytes,
        )

    def charge(self, cap):
        self.check()
        # Reserve the admissible body cap BEFORE I/O. Failed/interrupted/short
        # requests never refund bytes, even if no body reaches the application.
        with self.db:
            cursor = self.db.execute(
                "UPDATE grants SET requests=requests+1,bytes=bytes+?,seen=? WHERE id=? "
                "AND requests<? AND bytes+?<=?",
                (
                    cap,
                    self.seen,
                    self.grant.id,
                    self.grant.max_requests,
                    cap,
                    self.grant.max_bytes,
                ),
            )
            if cursor.rowcount != 1:
                raise ResourceLimit(
                    "persistent request or reserved-byte budget exhausted"
                )

    async def fetch(self, spec, destination, *, checksum, mounted):
        cap = min(
            self.grant.max_partition_bytes,
            self.grant.max_request_bytes,
            4096 if checksum else self.grant.max_request_bytes,
        )
        self.charge(cap)
        with self.authority.begin_archive(
            self.grant.id,
            leg=spec.leg,
            product=spec.product,
            period=spec.period,
            destination=destination,
            staging_bytes=2 * self.grant.max_partition_bytes + _METADATA_RESERVE,
            partition_bytes=cap,
            checksum=checksum,
        ) as permit:
            with destination.open("xb") as target:
                if mounted is not None:
                    with mounted.open("rb") as source:
                        while chunk := source.read(min(65536, cap + 1)):
                            self.check()
                            permit.consume(len(chunk))
                            target.write(chunk)
                    permit.finish()
                else:
                    try:
                        async with asyncio.timeout(
                            min(
                                permit.remaining_seconds(),
                                (self.monotonic_deadline - time.monotonic_ns()) / 1e9,
                            )
                        ):
                            async with aclosing(permit.aiter_bytes()) as chunks:
                                async for chunk in chunks:
                                    self.check()
                                    target.write(chunk)
                    except PermissionDenied as exc:
                        # Policy intentionally fails every non-200 response. Only
                        # its exact 404 classification is a calendar gap here.
                        if str(exc) == "source returned HTTP 404; stop":
                            return False
                        raise
                target.flush()
                os.fsync(target.fileno())
        self.check()
        return True


@contextmanager
def _writer(root):
    lock = _contained(root, root / ".acquisition.lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ResourceLimit("another acquisition writer is active") from exc
        path = _contained(root, root / _LEDGER)
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA synchronous=FULL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS grants (
                    id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, started INTEGER NOT NULL,
                    deadline INTEGER NOT NULL, requests INTEGER NOT NULL, bytes INTEGER NOT NULL,
                    seen INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS selected (
                    key TEXT PRIMARY KEY, revision TEXT NOT NULL, sha TEXT NOT NULL,
                    checksum_sha TEXT NOT NULL, known_ns INTEGER NOT NULL,
                    parquet_sha TEXT NOT NULL, metadata_sha TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS attempts (
                    id TEXT PRIMARY KEY, key TEXT NOT NULL, started INTEGER NOT NULL,
                    status TEXT NOT NULL, detail TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS generations (
                    key TEXT NOT NULL, revision TEXT NOT NULL, retained_bytes INTEGER NOT NULL,
                    grant_id TEXT NOT NULL, expires_ns INTEGER NOT NULL, grant_file TEXT,
                    grant_sha TEXT, PRIMARY KEY(key,revision));
                CREATE TABLE IF NOT EXISTS generation_intents (
                    attempt TEXT PRIMARY KEY, key TEXT NOT NULL, revision TEXT NOT NULL,
                    retained_bytes INTEGER NOT NULL, grant_id TEXT NOT NULL,
                    expires_ns INTEGER NOT NULL, grant_file TEXT, grant_sha TEXT,
                    metadata_sha TEXT NOT NULL);
            """)
            with db:
                db.execute(
                    "UPDATE attempts SET status='interrupted' WHERE status='running'"
                )
            _sync_dir(root)
            yield db
    finally:
        os.close(fd)


def recover_staging(mirror: Path) -> list[dict]:
    """Explicitly remove only journal-owned interrupted partials, never raw revisions."""
    root = mirror.resolve(strict=True)
    _private_path(root)
    if not os.path.lexists(root / _LEDGER):
        return []
    results = []
    with _writer(root) as db:
        rows = db.execute(
            "SELECT id,key FROM attempts WHERE status IN ('interrupted','failed')"
        ).fetchall()
        for attempt, key in rows:
            if re.fullmatch("[0-9a-f]{32}", attempt) is None:
                raise ValueError("invalid acquisition attempt identity")
            spec = ArchiveSpec(*key.split("/"))
            stage = _contained(root, root / (".staging-" + attempt))
            if not stage.exists():
                continue
            expected = {
                spec.basename,
                spec.basename + ".CHECKSUM",
                "validated.parquet",
                "validated.parquet.lease",
                "metadata.json",
            }
            files = list(stage.iterdir())
            if any(
                p.name not in expected or p.is_symlink() or not p.is_file()
                for p in files
            ):
                results.append(
                    {"attempt": attempt, "status": "review_unknown_contents"}
                )
                continue
            lease = stage / "validated.parquet.lease"
            fd = None
            try:
                if lease.exists():
                    fd = os.open(lease, os.O_RDWR | os.O_NOFOLLOW)
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        results.append(
                            {"attempt": attempt, "status": "active_conversion"}
                        )
                        continue
                freed = sum(p.stat().st_size for p in files)
                shutil.rmtree(stage)
                _sync_dir(root)
                with db:
                    db.execute(
                        "UPDATE attempts SET status='recovered',detail=? WHERE id=?",
                        (f"operator removed own partial bytes={freed}", attempt),
                    )
                results.append(
                    {"attempt": attempt, "status": "recovered", "removed_bytes": freed}
                )
            finally:
                if fd is not None:
                    os.close(fd)
    return results


def retention_report(mirror: Path) -> list[dict]:
    """Private operator ledger; expiry/withdrawal requires review, not implicit GC."""
    root = mirror.resolve(strict=True)
    _private_path(root)
    if not os.path.lexists(root / _LEDGER):
        return []
    with closing(_read_db(root)) as db:
        rows = db.execute(
            "SELECT g.*,s.revision IS NOT NULL FROM generations g LEFT JOIN selected s "
            "ON s.key=g.key AND s.revision=g.revision"
        ).fetchall()
        pending = []
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='generation_intents'"
        ).fetchone():
            pending = db.execute(
                "SELECT i.key,i.revision,i.retained_bytes,i.grant_id,i.expires_ns,"
                "i.grant_file,i.grant_sha,i.metadata_sha FROM generation_intents i "
                "WHERE NOT EXISTS (SELECT 1 FROM generations g "
                "WHERE g.key=i.key AND g.revision=i.revision) ORDER BY i.rowid DESC"
            ).fetchall()
    # A rename can survive without the selection transaction. Report only the
    # intent matching installed metadata, not failed absent-generation decisions.
    recovered = set()
    for *decision, metadata_sha in pending:
        key, revision = decision[:2]
        if (key, revision) in recovered:
            continue
        spec = ArchiveSpec(*key.split("/"))
        if re.fullmatch("[0-9a-f]{64}", revision) is None:
            raise ValueError("invalid retained revision")
        directory = _contained(root, root / "raw" / _key(spec) / revision)
        if not directory.exists():
            continue
        path = _contained(root, directory / "metadata.json")
        identity = _file_identity(path.lstat())
        if not stat.S_ISREG(identity[3]) or identity[4] > _METADATA_RESERVE:
            raise ValueError("invalid installed validation metadata")
        if _read_selected(path, identity, check=None, consume=None) == metadata_sha:
            rows.append((*decision, False))
            recovered.add((key, revision))
    result = []
    for (
        key,
        revision,
        retained,
        grant_id,
        expiry,
        grant_file,
        grant_sha,
        selected,
    ) in rows:
        spec = ArchiveSpec(*key.split("/"))
        if re.fullmatch("[0-9a-f]{64}", revision) is None:
            raise ValueError("invalid retained revision")
        directory = _contained(root, root / "raw" / _key(spec) / revision)
        status = "external_rights_review" if grant_file is None else "recorded_grant"
        if time.time_ns() >= expiry:
            status = "expired_rights_review"
        elif grant_file is not None:
            try:
                current = load_grant(Path(grant_file))
                if current.status != "granted" or _hash(Path(grant_file)) != grant_sha:
                    status = "changed_or_withdrawn_rights_review"
            except (OSError, ValueError):
                status = "unavailable_rights_review"
        result.append(
            {
                "key": key,
                "revision": revision,
                "selected": bool(selected),
                "present": directory.exists(),
                "retained_bytes": retained,
                "grant_id": grant_id,
                "expires_ns": expiry,
                "rights": status,
            }
        )
    return result


async def acquire(
    mirror: Path, specs, grant: Grant, *, inventory=None, grant_file: Path | None = None
) -> list[dict]:
    """One explicit bounded run. inventory=None permits fixed-host Policy GETs.

    A mounted inventory instead forbids network and imports only its named pairs.
    No annual grants, scheduler, redirects, retry, HEAD or bucket listing exists.
    """
    specs = tuple(specs)
    root = mirror.resolve(strict=True)
    _private_path(root)
    if (
        root != grant.destination_root.resolve(strict=True)
        or grant.source != BINANCE_ARCHIVE
    ):
        raise PermissionDenied("grant must name this exact Binance mirror root")
    if grant.status != "granted":
        raise PermissionDenied("explicit granted source rights required")
    if (grant.end_date - grant.start_date).days > 31:
        raise PermissionDenied(
            "annual/broad grants are not admitted by this bounded pilot"
        )
    if (
        not specs
        or len(specs) > _MAX_SELECTIONS
        or len({_key(s) for s in specs}) != len(specs)
    ):
        raise ValueError("selection must be unique, nonempty and bounded")
    today = date(1970, 1, 1) + timedelta(days=time.time_ns() // 86_400_000_000_000)
    for spec in specs:
        if (
            spec.dates[0] < grant.start_date
            or spec.dates[1] > grant.end_date
            or spec.dates[1] > today
            or spec.leg not in grant.archive_legs
            or spec.product not in grant.archive_products
            or not {"archive", "checksum"} <= grant.operations
        ):
            raise PermissionDenied(
                "selection is incomplete UTC or outside granted scope"
            )
    peak = 2 * grant.max_partition_bytes + _METADATA_RESERVE
    if peak > grant.max_staging_bytes:
        raise ResourceLimit(
            "grant staging cap must cover raw, validated partition and metadata"
        )
    admit_space(root, peak, grant.max_partition_bytes)
    results = []
    with _writer(root) as db:
        run = _Run(root, grant, db, grant_file)
        for spec in specs:
            run.check()
            mounted = inventory.get(_key(spec)) if inventory is not None else None
            if inventory is not None and mounted is None:
                results.append(
                    {
                        "key": _key(spec),
                        "status": "gap",
                        "reason": "absent from mounted inventory",
                    }
                )
                continue
            attempt = uuid.uuid4().hex
            stage = _contained(root, root / (".staging-" + attempt))
            stage.mkdir(mode=0o700)
            with db:
                db.execute(
                    "INSERT INTO attempts VALUES (?,?,?,'running','')",
                    (attempt, _key(spec), time.time_ns()),
                )
            try:
                old = resolve_input(root, spec, check=run.check)
                sidecar = stage / (spec.basename + ".CHECKSUM")
                found = await run.fetch(
                    spec,
                    sidecar,
                    checksum=True,
                    mounted=mounted[1] if mounted else None,
                )
                if not found:
                    status = "gap"
                else:
                    data = sidecar.read_bytes()
                    sha = _checksum(spec, data)
                    if old is not None and _checksum(spec, old[1]) == sha:
                        status = "unchanged"
                    elif not await run.fetch(
                        spec,
                        stage / spec.basename,
                        checksum=False,
                        mounted=mounted[0] if mounted else None,
                    ):
                        status = "gap"
                    else:
                        meta = await convert_bounded(
                            spec,
                            stage / spec.basename,
                            data,
                            stage / "validated.parquet",
                            max_output_bytes=grant.max_partition_bytes,
                            max_archive_bytes=grant.max_partition_bytes,
                            max_decoded_bytes=grant.max_staging_bytes,
                            check=run.conversion_check,
                        )
                        checksum_sha = hashlib.sha256(data).hexdigest()
                        revision = hashlib.sha256(
                            (sha + checksum_sha).encode("ascii")
                        ).hexdigest()
                        meta.update(
                            grant_id=grant.id,
                            rights_reference=grant.rights_reference,
                            acquisition="mounted" if mounted else "fixed_host_get",
                            acquired_ns=time.time_ns(),
                        )
                        metadata_bytes = _json(meta).encode()
                        _write(stage / "metadata.json", metadata_bytes)
                        metadata_sha = hashlib.sha256(metadata_bytes).hexdigest()
                        _sync_dir(stage)
                        parent = _contained(root, root / "raw" / _key(spec))
                        parent.mkdir(parents=True, exist_ok=True)
                        directory = _contained(root, parent / revision)
                        run.check()
                        installed = directory.exists()
                        if installed:
                            # A prior crash may have durably installed this exact
                            # generation but not selected it. Never overwrite it.
                            for name in (
                                spec.basename,
                                spec.basename + ".CHECKSUM",
                                "validated.parquet",
                            ):
                                if _hash(
                                    _contained(root, directory / name), run.check
                                ) != _hash(stage / name, run.check):
                                    raise ValueError(
                                        "existing immutable generation conflicts"
                                    )
                            # Preserve the original immutable provenance when a
                            # completed generation survived an interrupted selection.
                            metadata_sha = _hash(
                                _contained(root, directory / "metadata.json"), run.check
                            )
                        else:
                            # An absent directory is only an intent, not immutable
                            # attribution. Keep every interrupted installing decision.
                            with db:
                                db.execute(
                                    "INSERT INTO generation_intents VALUES (?,?,?,?,?,?,?,?,?)",
                                    (
                                        attempt,
                                        _key(spec),
                                        revision,
                                        sum(p.stat().st_size for p in stage.iterdir()),
                                        grant.id,
                                        grant.expires_at_ns,
                                        str(grant_file.absolute())
                                        if grant_file is not None
                                        else None,
                                        run.grant_sha,
                                        metadata_sha,
                                    ),
                                )
                            run.check()
                            os.rename(stage, directory)
                            _sync_dir(parent)
                            ancestor = parent.parent
                            while ancestor != root:
                                _sync_dir(ancestor)
                                ancestor = ancestor.parent
                            _sync_dir(root)
                        run.check()
                        with db:
                            intent = db.execute(
                                "SELECT key,revision,retained_bytes,grant_id,expires_ns,grant_file,grant_sha "
                                "FROM generation_intents WHERE key=? AND revision=? AND metadata_sha=? "
                                "ORDER BY rowid DESC LIMIT 1",
                                (_key(spec), revision, metadata_sha),
                            ).fetchone()
                            if not installed:
                                # Replace only stale absent-generation attribution
                                # from older ledgers, never an installed directory's.
                                db.execute(
                                    "INSERT OR REPLACE INTO generations VALUES (?,?,?,?,?,?,?)",
                                    intent,
                                )
                            elif intent is not None:
                                # Recover an install that crashed after rename but
                                # before the ledger committed its immutable decision.
                                db.execute(
                                    "INSERT OR IGNORE INTO generations VALUES (?,?,?,?,?,?,?)",
                                    intent,
                                )
                            run.check()
                            previous = db.execute(
                                "SELECT MAX(known_ns) FROM selected"
                            ).fetchone()[0]
                            known = max(time.time_ns(), (previous or 0) + 1)
                            db.execute(
                                "INSERT OR REPLACE INTO selected VALUES (?,?,?,?,?,?,?)",
                                (
                                    _key(spec),
                                    revision,
                                    sha,
                                    checksum_sha,
                                    known,
                                    meta["parquet_sha256"],
                                    metadata_sha,
                                ),
                            )
                            run.check()
                        status = "published"
                with db:
                    db.execute(
                        "UPDATE attempts SET status=? WHERE id=?", (status, attempt)
                    )
                results.append({"key": _key(spec), "status": status})
            except BaseException as exc:
                with db:
                    db.execute(
                        "UPDATE attempts SET status='failed',detail=? WHERE id=?",
                        (type(exc).__name__ + ": " + str(exc), attempt),
                    )
                raise
            finally:
                if stage.exists():
                    shutil.rmtree(stage)
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mirror", type=Path, required=True)
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--leg", choices=("spot", "um"), action="append")
    parser.add_argument(
        "--product", choices=("aggTrades", "trades", "1m"), action="append"
    )
    parser.add_argument("--cadence", choices=("daily", "monthly"), default="daily")
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--grant", type=Path)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--execute", action="store_true")
    actions.add_argument("--recover-staging", action="store_true")
    actions.add_argument("--retention", action="store_true")
    args = parser.parse_args(argv)
    if args.recover_staging:
        result = recover_staging(args.mirror)
    elif args.retention:
        result = retention_report(args.mirror)
    else:
        if not all((args.start, args.end, args.leg, args.product)):
            parser.error(
                "archive planning/execution requires --start, --end, --leg and --product"
            )
        specs = selections(
            args.start,
            args.end,
            legs=args.leg,
            products=args.product,
            cadence=args.cadence,
        )
        inventory = load_inventory(args.inventory) if args.inventory else None
        if args.execute:
            if args.grant is None:
                parser.error("--execute requires an explicit local --grant file")
            result = asyncio.run(
                acquire(
                    args.mirror,
                    specs,
                    load_grant(args.grant),
                    inventory=inventory,
                    grant_file=args.grant,
                )
            )
        else:
            result = plan(args.mirror, specs, inventory=inventory)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
