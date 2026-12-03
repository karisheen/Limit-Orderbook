"""Local immutable facts, durable publication events, and read-only retention pins.

The lock protocol is local-filesystem only. Writers hold writer EX + retention SH;
readers hold retention SH before resolution; GC takes retention EX then writer EX,
nonblocking. Locks are permanent inodes, never replaced or removed.

Each Catalog keeps a bounded, in-memory cache of fully SHA-256-verified objects.
Every access opens the regular file without following symlinks and checks its
device, inode, size, mtime_ns and ctime_ns. Unchanged identities avoid another
full scan; changed identities and new Catalog instances require full hashing.
Verification checks both the open file and its pathname again before caching.
Manifests and revocations are checked on every resolution; caching never replaces
the retention pin, which callers must hold throughout scans of returned paths.
This assumes trusted local filesystem metadata and no out-of-protocol mutation
during a scan; it is not protection against silent, metadata-preserving disk
corruption or a privileged actor forging filesystem metadata.

Pins verify every fact by default. Internal query planners may request
verify_all=False to verify only the manifest, identities and revocation state,
prune by metadata, then call path() for every selected fact before scanning.
That mode still holds the same retention lock. Manifest and attempt files are
limited to 16 MiB each on both read and write; oversized metadata fails explicitly.
"""

from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
import errno
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
from threading import Lock
import time
from typing import Callable, Iterable, Iterator, TypedDict
import uuid


class CatalogError(ValueError):
    """Invalid, corrupt, or unavailable catalog evidence."""


class Unavailable(CatalogError):
    """The requested publication is absent, expired, or revoked."""


class IntegrityError(CatalogError):
    """Immutable bytes disagree with their declared identity."""


class Conflict(CatalogError):
    """The expected publication parent is no longer current."""


class Cancelled(CatalogError):
    """The owner cancelled its operation."""


class LockTimeout(TimeoutError):
    """The lock could not be obtained within the operation deadline."""


@dataclass(frozen=True)
class Fact:
    sha256: str
    size: int
    meta: dict


@dataclass(frozen=True)
class Bundle:
    id: str
    known_ns: int
    facts: dict[str, Fact]
    context: dict


class _FactRecord(TypedDict):
    sha256: str
    size: int
    meta: dict


_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_UNSET = object()
_MAX_NS = 2**63 - 1
_CHUNK = 1024 * 1024
_VERIFIED_OBJECTS = 1024
_MAX_METADATA_BYTES = 16 * 1024 * 1024
_FileIdentity = tuple[int, int, int, int, int]


def _file_identity(info: os.stat_result) -> _FileIdentity:
    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _digest(value: str) -> str:
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise IntegrityError("invalid SHA-256 identity")
    return value


def _ns(value: int) -> int:
    if type(value) is not int or not 0 <= value <= _MAX_NS:
        raise CatalogError("time must be a nonnegative signed-int64 nanosecond integer")
    return value


def _json(value) -> bytes:
    def check(item):
        if isinstance(item, dict):
            if any(not isinstance(k, str) for k in item):
                raise CatalogError("JSON object keys must be strings")
            for child in item.values():
                check(child)
        elif isinstance(item, (list, tuple)):
            for child in item:
                check(child)
        elif item is not None and type(item) not in (str, int, float, bool):
            raise CatalogError("metadata must contain JSON values")

    check(value)
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise CatalogError("invalid JSON metadata") from exc


def _metadata(meta: dict) -> dict:
    if not isinstance(meta, dict):
        raise CatalogError("metadata must be an object")
    result = json.loads(_json(meta))
    period = result.get("period")
    if period is not None:
        if not isinstance(period, str) or not re.fullmatch(
            r"\d{4}-\d{2}(-\d{2})?", period
        ):
            raise CatalogError("period must be an ISO day or month")
        try:
            date.fromisoformat(period if len(period) == 10 else period + "-01")
        except ValueError as exc:
            raise CatalogError("invalid calendar period") from exc
    for name in ("start_ns", "end_ns"):
        if result.get(name) is not None:
            _ns(result[name])
    if result.get("start_ns") is not None and result.get("end_ns") is not None:
        if result["end_ns"] < result["start_ns"]:
            raise CatalogError("reversed event interval")
    return result


def _sync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _open_regular(path: Path) -> int:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise Unavailable("required catalog file is inaccessible") from exc
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise IntegrityError("catalog paths must be regular files")
    return fd


def _read_bytes(
    path: Path, *, cancel: Callable[[], bool] | None = None, deadline=float("inf")
) -> bytes:
    _check(cancel, deadline)
    with os.fdopen(_open_regular(path), "rb") as stream:
        before = os.fstat(stream.fileno())
        if before.st_size > _MAX_METADATA_BYTES:
            raise IntegrityError("catalog metadata exceeds byte limit")
        data = stream.read(before.st_size + 1)
        _check(cancel, deadline)
        if len(data) != before.st_size or _file_identity(
            os.fstat(stream.fileno())
        ) != _file_identity(before):
            raise IntegrityError("catalog metadata changed during read")
        return data


def _check(cancel: Callable[[], bool] | None, deadline: float) -> None:
    if cancel is not None and cancel():
        raise Cancelled("catalog operation cancelled")
    if time.monotonic() >= deadline:
        raise LockTimeout("catalog operation deadline exceeded")


def _deadline(timeout: float) -> float:
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise CatalogError("timeout must be a finite nonnegative number")
    if not math.isfinite(timeout) or timeout < 0:
        raise CatalogError("timeout must be a finite nonnegative number")
    return time.monotonic() + timeout


@contextmanager
def _lock(
    path: Path,
    exclusive: bool,
    deadline: float,
    cancel: Callable[[], bool] | None = None,
    nonblocking: bool = False,
):
    fd = _open_regular(path)
    try:
        while True:
            if cancel is not None and cancel():
                raise Cancelled("catalog operation cancelled")
            try:
                fcntl.flock(
                    fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB
                )
                break
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EACCES):
                    raise
                if nonblocking or time.monotonic() >= deadline:
                    raise LockTimeout(
                        "catalog retention or writer lock is busy"
                    ) from exc
                time.sleep(min(0.01, max(0, deadline - time.monotonic())))
        yield
    finally:
        os.close(fd)


def _atomic(path: Path, data: bytes, *, immutable: bool = False) -> None:
    if len(data) > _MAX_METADATA_BYTES:
        raise CatalogError("catalog metadata exceeds byte limit")
    temporary = path.parent / (".tmp-" + uuid.uuid4().hex)
    try:
        with temporary.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if immutable:
            try:
                os.link(temporary, path)
            except FileExistsError:
                if _read_bytes(path) != data:
                    raise IntegrityError(
                        "immutable manifest already has different bytes"
                    )
            temporary.unlink()
        else:
            os.replace(temporary, path)
        _sync_dir(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


class Catalog:
    """Constructing a catalog, pinning, history, and attempts never create files."""

    def __init__(self, root: Path):
        self.root = Path(root).absolute()
        self._verified: OrderedDict[str, _FileIdentity] = OrderedDict()
        self._verification_lock = Lock()

    def _layout(self) -> None:
        for path in (
            self.root,
            *(self.root / name for name in ("objects", "manifests", "attempts")),
        ):
            if path.is_symlink() or not path.is_dir():
                raise Unavailable(
                    "catalog has not been initialized or has unsafe directories"
                )
        if (self.root / "catalog.sqlite3").is_symlink():
            raise IntegrityError("catalog database cannot be a symlink")

    def initialize(self) -> None:
        """Explicit operator initialization; existing data is never reset."""
        if self.root.is_symlink():
            raise IntegrityError("catalog root cannot be a symlink")
        missing = []
        ancestor = self.root
        while not ancestor.exists():
            missing.append(ancestor)
            ancestor = ancestor.parent
        self.root.mkdir(parents=True, exist_ok=True)
        for name in ("objects", "manifests", "attempts"):
            path = self.root / name
            if path.is_symlink():
                raise IntegrityError("catalog directory cannot be a symlink")
            path.mkdir(exist_ok=True)
            _sync_dir(path)
        for name in ("writer.lock", "retention.lock"):
            fd = os.open(
                self.root / name, os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW, 0o600
            )
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise IntegrityError("lock must be a regular file")
                os.fsync(fd)
            finally:
                os.close(fd)
        _sync_dir(self.root)
        for path in missing:
            _sync_dir(path.parent)
        self._layout()
        with _lock(self.root / "writer.lock", True, _deadline(10)):
            with self._connect(create=True) as connection:
                connection.executescript("""
                    CREATE TABLE IF NOT EXISTS publications (
                        id TEXT PRIMARY KEY, known_ns INTEGER NOT NULL UNIQUE,
                        parent TEXT, kind TEXT NOT NULL, attempt_id TEXT NOT NULL,
                        available INTEGER NOT NULL DEFAULT 1, reason TEXT);
                    CREATE TABLE IF NOT EXISTS publication_facts (
                        publication_id TEXT NOT NULL, sha256 TEXT NOT NULL,
                        PRIMARY KEY(publication_id, sha256));
                    CREATE INDEX IF NOT EXISTS publication_facts_by_sha256
                        ON publication_facts(sha256, publication_id);
                    CREATE TABLE IF NOT EXISTS state (
                        singleton INTEGER PRIMARY KEY CHECK(singleton=1), current_id TEXT);
                    INSERT OR IGNORE INTO state VALUES (1, NULL);
                    CREATE TABLE IF NOT EXISTS revocations (
                        sha256 TEXT PRIMARY KEY, known_ns INTEGER NOT NULL, reason TEXT NOT NULL);
                """)
            _sync_dir(self.root)

    @contextmanager
    def _connect(self, *, create: bool = False, writable: bool = False):
        mode = "rwc" if create else "rw" if writable else "ro"
        path = self.root / "catalog.sqlite3"
        if not create:
            fd = _open_regular(path)
            os.close(fd)
        connection = sqlite3.connect(
            path.as_uri() + "?mode=" + mode, uri=True, timeout=0
        )
        connection.row_factory = sqlite3.Row
        try:
            if create or writable:
                connection.execute("PRAGMA synchronous=FULL")
                connection.execute("PRAGMA journal_mode=DELETE")
            else:
                connection.execute("PRAGMA query_only=ON")
            yield connection
        finally:
            connection.close()

    def _journal(self, attempt: dict) -> None:
        _atomic(self.root / "attempts" / (attempt["id"] + ".json"), _json(attempt))

    def _recover(self, connection: sqlite3.Connection) -> None:
        for path in (self.root / "attempts").glob("*.json"):
            attempt = json.loads(_read_bytes(path))
            identity = attempt.get("id")
            if (
                not isinstance(identity, str)
                or identity != path.stem
                or re.fullmatch(r"[0-9a-f]{32}", identity) is None
            ):
                raise IntegrityError("attempt journal identity mismatch")
            if attempt["status"] == "running":
                committed = connection.execute(
                    "SELECT id FROM publications WHERE attempt_id=? ORDER BY known_ns DESC LIMIT 1",
                    (attempt["id"],),
                ).fetchone()
                attempt.update(
                    status="completed" if committed else "interrupted",
                    finished_ns=time.time_ns(),
                )
                if committed:
                    attempt["published_id"] = committed["id"]
                self._journal(attempt)

    def _manifest_path(self, bundle_id: str) -> Path:
        return self.root / "manifests" / (_digest(bundle_id) + ".json")

    def _fact_path(self, fact: Fact) -> Path:
        _digest(fact.sha256)
        if type(fact.size) is not int or fact.size < 0:
            raise IntegrityError("invalid fact size")
        return self.root / "objects" / fact.sha256

    def _verify(self, fact: Fact, *, cancel=None, deadline=float("inf")) -> Path:
        path = self._fact_path(fact)
        _check(cancel, deadline)
        with os.fdopen(_open_regular(path), "rb", buffering=0) as stream:
            before = _file_identity(os.fstat(stream.fileno()))
            if before[2] != fact.size:
                raise IntegrityError("fact byte count mismatch")
            with self._verification_lock:
                cached = self._verified.get(fact.sha256) == before
            if not cached:
                digest = hashlib.sha256()
                size = 0
                while size < fact.size:
                    _check(cancel, deadline)
                    if _file_identity(os.fstat(stream.fileno())) != before:
                        raise IntegrityError("fact changed during verification")
                    block = stream.read(min(_CHUNK, fact.size - size))
                    _check(cancel, deadline)
                    if not block:
                        break
                    size += len(block)
                    digest.update(block)
                if size != fact.size or digest.hexdigest() != fact.sha256:
                    raise IntegrityError("fact checksum mismatch")
            _check(cancel, deadline)
            if _file_identity(os.fstat(stream.fileno())) != before:
                raise IntegrityError("fact changed during verification")
            try:
                named = path.stat(follow_symlinks=False)
            except OSError as exc:
                raise Unavailable("verified fact path is inaccessible") from exc
            if not stat.S_ISREG(named.st_mode) or _file_identity(named) != before:
                raise IntegrityError("fact path changed during verification")
            with self._verification_lock:
                self._verified[fact.sha256] = before
                self._verified.move_to_end(fact.sha256)
                if len(self._verified) > _VERIFIED_OBJECTS:
                    self._verified.popitem(last=False)
        return path

    def path(
        self,
        fact: Fact,
        *,
        timeout: float = 10,
        cancel: Callable[[], bool] | None = None,
    ) -> Path:
        """Verify selected bytes within this deadline; retain the pin during use."""
        deadline = _deadline(timeout)
        _check(cancel, deadline)
        self._layout()
        self._fact_path(fact)
        with self._connect() as connection:
            if connection.execute(
                "SELECT 1 FROM revocations WHERE sha256=?", (fact.sha256,)
            ).fetchone():
                raise Unavailable("evidence has been revoked")
        return self._verify(fact, cancel=cancel, deadline=deadline)

    def _load(
        self,
        connection: sqlite3.Connection,
        bundle_id: str,
        known_ns: int | None = None,
        *,
        verify: bool = True,
        cancel=None,
        deadline=float("inf"),
    ) -> Bundle:
        _check(cancel, deadline)
        _digest(bundle_id)
        row = connection.execute(
            "SELECT * FROM publications WHERE id=?", (bundle_id,)
        ).fetchone()
        if row is None or not row["available"]:
            raise Unavailable("publication is absent, expired, or revoked")
        if known_ns is not None and row["known_ns"] > known_ns:
            raise Unavailable("publication was not known at the requested cut")
        raw = _read_bytes(
            self._manifest_path(bundle_id), cancel=cancel, deadline=deadline
        )
        if hashlib.sha256(raw).hexdigest() != bundle_id:
            raise IntegrityError("manifest checksum mismatch")
        try:
            manifest = json.loads(raw)
            if (
                manifest["version"] != 1
                or manifest["known_ns"] != row["known_ns"]
                or manifest["parent"] != row["parent"]
                or manifest["kind"] != row["kind"]
            ):
                raise IntegrityError("manifest and publication index disagree")
            facts = {
                key: Fact(value["sha256"], value["size"], _metadata(value["meta"]))
                for key, value in manifest["facts"].items()
            }
            context = _metadata(manifest["context"])
        except (KeyError, TypeError, json.JSONDecodeError) as exc:
            raise IntegrityError("malformed publication manifest") from exc
        for fact in facts.values():
            _check(cancel, deadline)
            self._fact_path(fact)
            if connection.execute(
                "SELECT 1 FROM revocations WHERE sha256=?", (fact.sha256,)
            ).fetchone():
                raise Unavailable("publication contains revoked evidence")
            if verify:
                self._verify(fact, cancel=cancel, deadline=deadline)
        _check(cancel, deadline)
        return Bundle(bundle_id, row["known_ns"], facts, context)

    @contextmanager
    def pin(
        self,
        bundle_id: str | None = None,
        known_ns: int | None = None,
        *,
        timeout: float = 10,
        cancel: Callable[[], bool] | None = None,
        verify_all: bool = True,
    ) -> Iterator[Bundle]:
        """Pin retention; planners may defer fact hashing until selected path()."""
        self._layout()
        if known_ns is not None:
            _ns(known_ns)
        deadline = _deadline(timeout)
        with _lock(self.root / "retention.lock", False, deadline, cancel):
            _check(cancel, deadline)
            with self._connect() as connection:
                connection.execute("BEGIN")
                if bundle_id is None:
                    if known_ns is None:
                        row = connection.execute(
                            "SELECT current_id AS id FROM state WHERE singleton=1"
                        ).fetchone()
                    else:
                        row = connection.execute(
                            "SELECT id FROM publications WHERE known_ns<=? ORDER BY known_ns DESC LIMIT 1",
                            (known_ns,),
                        ).fetchone()
                    if row is None or row["id"] is None:
                        raise Unavailable(
                            "no publication at the requested knowledge cut"
                        )
                    bundle_id = row["id"]
                bundle = self._load(
                    connection,
                    bundle_id,
                    known_ns,
                    verify=verify_all,
                    cancel=cancel,
                    deadline=deadline,
                )
                connection.rollback()
            yield bundle

    def _first_published_ns(
        self, bundle: Bundle, facts: Iterable[Fact], check: Callable[[], None]
    ) -> dict[str, int]:
        """First local publication of selected bytes, while the caller holds a pin.

        The durable inventory survives expiry/GC. Selection commits and source
        metadata are different clocks; neither may rewrite this content frontier.
        Bound every query and never consult publications beyond the pinned bundle.
        """
        check()
        self._layout()
        digests = tuple({_digest(fact.sha256) for fact in facts})
        result: dict[str, int] = {}
        if not digests:
            return result
        with self._connect() as connection:
            for offset in range(0, len(digests), 400):
                check()
                batch = digests[offset : offset + 400]
                placeholders = ",".join("?" for _ in batch)
                rows = connection.execute(
                    "SELECT f.sha256, MIN(p.known_ns) AS first_ns "
                    "FROM publication_facts f "
                    "JOIN publications p ON p.id=f.publication_id "
                    "JOIN publication_facts selected ON selected.sha256=f.sha256 "
                    "AND selected.publication_id=? "
                    f"WHERE f.sha256 IN ({placeholders}) AND p.known_ns<=? "
                    "AND NOT EXISTS (SELECT 1 FROM revocations r WHERE r.sha256=f.sha256) "
                    "GROUP BY f.sha256",
                    (bundle.id, *batch, bundle.known_ns),
                )
                result.update((row["sha256"], row["first_ns"]) for row in rows)
                check()
        if len(result) != len(digests):
            raise Unavailable(
                "selected bytes have no unrevoked publication at this pin"
            )
        return result

    @contextmanager
    def writer(
        self,
        operation: str,
        *,
        timeout: float = 10,
        cancel: Callable[[], bool] | None = None,
    ) -> Iterator[Writer]:
        self._layout()
        if not isinstance(operation, str) or not operation.strip():
            raise CatalogError("an operation name is required")
        deadline = _deadline(timeout)
        attempt = dict(
            id=uuid.uuid4().hex,
            operation=operation,
            status="running",
            started_ns=time.time_ns(),
            finished_ns=None,
            published_id=None,
            error=None,
        )
        admitted = False
        try:
            with _lock(self.root / "writer.lock", True, deadline, cancel):
                with _lock(self.root / "retention.lock", False, deadline, cancel):
                    with self._connect(writable=True) as connection:
                        self._recover(connection)
                        self._journal(attempt)
                        admitted = True
                        writer = Writer(self, connection, attempt, deadline, cancel)
                        try:
                            yield writer
                        except BaseException as exc:
                            connection.rollback()
                            attempt.update(
                                status="cancelled"
                                if isinstance(exc, (Cancelled, KeyboardInterrupt))
                                else "failed",
                                error=type(exc).__name__,
                                finished_ns=time.time_ns(),
                            )
                            self._journal(attempt)
                            raise
                        else:
                            attempt.update(
                                status="completed" if writer.changed else "no-op",
                                finished_ns=time.time_ns(),
                            )
                            self._journal(attempt)
                        finally:
                            writer._active = False
        except (LockTimeout, Cancelled) as exc:
            if not admitted:
                attempt.update(
                    status="cancelled" if isinstance(exc, Cancelled) else "failed",
                    error=type(exc).__name__,
                    finished_ns=time.time_ns(),
                )
                self._journal(attempt)
            raise

    def attempts(self) -> list[dict]:
        self._layout()
        # Replacement is atomic; inspection never recovers or updates a journal.
        return sorted(
            (
                json.loads(_read_bytes(path))
                for path in (self.root / "attempts").glob("*.json")
            ),
            key=lambda item: (item["started_ns"], item["id"]),
        )

    def history(self) -> list[dict]:
        self._layout()
        with self._connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM publications ORDER BY known_ns"
                )
            ]

    def rollback(self, bundle_id: str, *, reason: str, **options) -> Bundle:
        with self.writer("rollback", **options) as writer:
            return writer.rollback(bundle_id, reason=reason)

    def expire(self, bundle_id: str, *, reason: str, **options) -> None:
        with self.writer("expire", **options) as writer:
            writer.expire(bundle_id, reason=reason)

    def revoke(self, bundle_id: str, *, reason: str, **options) -> None:
        with self.writer("revoke", **options) as writer:
            writer.revoke(bundle_id, reason=reason)

    def gc(self) -> dict[str, int]:
        """Nonblocking collection; tombstones/history survive physical deletion."""
        self._layout()
        with _lock(self.root / "retention.lock", True, 0, nonblocking=True):
            with _lock(self.root / "writer.lock", True, 0, nonblocking=True):
                with self._connect() as connection:
                    retained = {
                        row["id"] + ".json"
                        for row in connection.execute(
                            "SELECT id FROM publications WHERE available=1"
                        )
                    }
                    objects = {
                        row["sha256"]
                        for row in connection.execute(
                            "SELECT DISTINCT f.sha256 FROM publication_facts f "
                            "JOIN publications p ON p.id=f.publication_id WHERE p.available=1"
                        )
                    }
                result = dict(objects=0, manifests=0, bytes=0)
                for directory, keep in (("objects", objects), ("manifests", retained)):
                    for path in (self.root / directory).iterdir():
                        if path.name in keep:
                            continue
                        info = path.lstat()
                        if not stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(
                            info.st_mode
                        ):
                            raise IntegrityError(
                                "unexpected entry in managed namespace"
                            )
                        path.unlink()
                        result[directory] += 1
                        result["bytes"] += info.st_size
                    _sync_dir(self.root / directory)
                return result


class Writer:
    """Only created by Catalog.writer; all methods require its live lock scope."""

    def __init__(
        self,
        catalog: Catalog,
        connection: sqlite3.Connection,
        attempt: dict,
        deadline: float,
        cancel,
    ):
        self._catalog = catalog
        self._connection = connection
        self._attempt = attempt
        self._deadline = deadline
        self._cancel = cancel
        self._active = True
        self.changed = False
        self._current_id = connection.execute(
            "SELECT current_id FROM state WHERE singleton=1"
        ).fetchone()[0]

    @property
    def current(self) -> Bundle | None:
        self._check()
        if self._current_id is None:
            return None
        return self._catalog._load(self._connection, self._current_id, verify=False)

    def _check(self) -> None:
        if not self._active:
            raise CatalogError("writer context has ended")
        _check(self._cancel, self._deadline)

    def put(self, path: Path, meta: dict) -> Fact:
        self._check()
        metadata = _metadata(meta)
        catalog = self._catalog
        temporary = catalog.root / "objects" / (".tmp-" + uuid.uuid4().hex)
        digest = hashlib.sha256()
        size = 0
        try:
            with (
                os.fdopen(_open_regular(Path(path)), "rb", buffering=0) as source,
                temporary.open("xb") as target,
            ):
                before = os.fstat(source.fileno())
                identity = _file_identity(before)
                while size < before.st_size:
                    self._check()
                    if _file_identity(os.fstat(source.fileno())) != identity:
                        raise IntegrityError("staged source changed while copying")
                    block = source.read(min(_CHUNK, before.st_size - size))
                    self._check()
                    if not block:
                        break
                    if _file_identity(os.fstat(source.fileno())) != identity:
                        raise IntegrityError("staged source changed while copying")
                    target.write(block)
                    digest.update(block)
                    size += len(block)
                after = os.fstat(source.fileno())
                if (
                    identity != _file_identity(after)
                    or _file_identity(Path(path).stat(follow_symlinks=False))
                    != _file_identity(after)
                    or size != after.st_size
                ):
                    raise IntegrityError("staged source changed while copying")
                target.flush()
                os.fsync(target.fileno())
            fact = Fact(digest.hexdigest(), size, metadata)
            self._not_revoked(fact)
            destination = catalog._fact_path(fact)
            try:
                os.link(temporary, destination)
            except FileExistsError:
                catalog._verify(fact, cancel=self._cancel, deadline=self._deadline)
            temporary.unlink()
            _sync_dir(destination.parent)
            return fact
        finally:
            temporary.unlink(missing_ok=True)

    def _not_revoked(self, fact: Fact) -> None:
        if self._connection.execute(
            "SELECT 1 FROM revocations WHERE sha256=?", (fact.sha256,)
        ).fetchone():
            raise Unavailable("revoked evidence cannot be resurrected")

    def publish(
        self, facts: dict[str, Fact], context: dict, *, expected_parent=_UNSET
    ) -> Bundle:
        return self._publish(
            facts, context, expected_parent=expected_parent, kind="publish"
        )

    def _publish(
        self,
        facts: dict[str, Fact],
        context: dict,
        *,
        expected_parent=_UNSET,
        kind: str,
        rollback_of: str | None = None,
        reason: str | None = None,
    ) -> Bundle:
        self._check()
        if expected_parent is not _UNSET and expected_parent != self._current_id:
            raise Conflict("expected parent does not match current publication")
        if not isinstance(facts, dict) or any(
            not isinstance(key, str) or not key for key in facts
        ):
            raise CatalogError("fact selection must map nonempty logical keys to facts")
        serialized: dict[str, _FactRecord] = {}
        for key, fact in facts.items():
            if not isinstance(fact, Fact):
                raise CatalogError("selection values must be Fact instances")
            self._not_revoked(fact)
            self._catalog._verify(fact, cancel=self._cancel, deadline=self._deadline)
            serialized[key] = {
                "sha256": fact.sha256,
                "size": fact.size,
                "meta": _metadata(fact.meta),
            }
        context = _metadata(context)
        current = self.current if kind == "publish" else None
        if current is not None:
            previous = {
                key: dict(sha256=fact.sha256, size=fact.size, meta=fact.meta)
                for key, fact in current.facts.items()
            }
            if _json(serialized) == _json(previous) and _json(context) == _json(
                current.context
            ):
                return current
        latest = self._connection.execute(
            "SELECT MAX(known_ns) FROM publications"
        ).fetchone()[0]
        known = _ns(max(time.time_ns(), (latest or 0) + 1))
        manifest = dict(
            version=1,
            known_ns=known,
            parent=self._current_id,
            kind=kind,
            rollback_of=rollback_of,
            reason=reason,
            facts=serialized,
            context=context,
        )
        raw = _json(manifest)
        bundle_id = hashlib.sha256(raw).hexdigest()
        _atomic(self._catalog._manifest_path(bundle_id), raw, immutable=True)
        self._check()
        connection = self._connection
        try:
            connection.execute("BEGIN IMMEDIATE")
            actual = connection.execute(
                "SELECT current_id FROM state WHERE singleton=1"
            ).fetchone()[0]
            if actual != self._current_id:
                raise Conflict("publication parent changed")
            connection.execute(
                "INSERT INTO publications(id,known_ns,parent,kind,attempt_id) VALUES (?,?,?,?,?)",
                (bundle_id, known, actual, kind, self._attempt["id"]),
            )
            connection.executemany(
                "INSERT INTO publication_facts VALUES (?,?)",
                (
                    (bundle_id, digest)
                    for digest in sorted(
                        {value["sha256"] for value in serialized.values()}
                    )
                ),
            )
            connection.execute(
                "UPDATE state SET current_id=? WHERE singleton=1", (bundle_id,)
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        self.changed = True
        self._current_id = bundle_id
        bundle = Bundle(
            bundle_id,
            known,
            {key: Fact(**value) for key, value in serialized.items()},
            context,
        )
        self._attempt["published_id"] = bundle_id
        # Commit is the visibility boundary. Recovery also uses its attempt_id if
        # the process exits before this independent journal replacement.
        self._catalog._journal(self._attempt)
        return bundle

    def rollback(self, bundle_id: str, *, reason: str) -> Bundle:
        self._check()
        self._reason(reason)
        target = self._catalog._load(
            self._connection, bundle_id, cancel=self._cancel, deadline=self._deadline
        )
        return self._publish(
            target.facts,
            target.context,
            kind="rollback",
            rollback_of=target.id,
            reason=reason,
        )

    @staticmethod
    def _reason(reason: str) -> None:
        if not isinstance(reason, str) or not reason.strip():
            raise CatalogError("an administrative reason is required")

    def expire(self, bundle_id: str, *, reason: str) -> None:
        self._withdraw(bundle_id, reason=reason, revoke=False)

    def revoke(self, bundle_id: str, *, reason: str) -> None:
        self._withdraw(bundle_id, reason=reason, revoke=True)

    def _withdraw(self, bundle_id: str, *, reason: str, revoke: bool) -> None:
        self._check()
        self._reason(reason)
        _digest(bundle_id)
        connection = self._connection
        row = connection.execute(
            "SELECT id FROM publications WHERE id=?", (bundle_id,)
        ).fetchone()
        if row is None:
            raise Unavailable("publication does not exist")
        # The durable inventory survives expiry, corrupt files, and physical GC.
        inventory = self._inventory(bundle_id)
        affected = {bundle_id}
        if revoke:
            for row in connection.execute(
                "SELECT id FROM publications WHERE available=1"
            ):
                if inventory.intersection(self._inventory(row["id"])):
                    affected.add(row["id"])
        try:
            connection.execute("BEGIN IMMEDIATE")
            if revoke:
                for digest in inventory:
                    connection.execute(
                        "INSERT OR IGNORE INTO revocations VALUES (?,?,?)",
                        (digest, time.time_ns(), reason),
                    )
            for identity in affected:
                connection.execute(
                    "UPDATE publications SET available=0,reason=? WHERE id=?",
                    (reason, identity),
                )
                connection.execute(
                    "UPDATE state SET current_id=NULL WHERE current_id=?", (identity,)
                )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        self.changed = True
        if self._current_id in affected:
            self._current_id = None

    def _inventory(self, bundle_id: str) -> set[str]:
        return {
            row["sha256"]
            for row in self._connection.execute(
                "SELECT sha256 FROM publication_facts WHERE publication_id=?",
                (bundle_id,),
            )
        }
