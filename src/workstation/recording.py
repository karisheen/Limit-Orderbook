"""Bounded, loss-intolerant local capture with exact lexical wire payloads.

Only offers run on the producer thread. Compression, projection, indexing and
filesystem writes run on one owned worker. See docs/RECORDING.md for limits.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
from collections.abc import Hashable
from contextlib import contextmanager
from dataclasses import dataclass, fields, is_dataclass
import fcntl
from functools import lru_cache
import gzip
from hashlib import sha256
import io
import json
import mmap
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import sys
import threading
import time
from typing import BinaryIO, Generic, Iterator, TypeVar, cast
import weakref
import zlib

from . import wire
from .book import BookCheckpoint
from .events import (
    Control,
    EventEnvelope,
    Gap,
    RawFrame,
    StreamId,
    SubscriptionKey,
    is_local_control,
)
from .instruments import Instrument

STORAGE_SCHEMA_VERSION = 3
_MANIFEST_LIMIT = 16 * 1024 * 1024
_BATCH_SELECT = (
    "SELECT delivery,stream,ordinal,first_event,last_event,path,row_group,"
    "row_offset,event_count,receive_wall_ns,receive_mono_ns FROM batches "
)
_CONFIG_KEYS = frozenset({"poll_interval", "dedup_capacity", "max_levels", "dex"})
_TERMINAL_FAILURE_PREFIXES = (
    "writer_failed",
    "queue_overflow",
    "finalize_timeout",
    "finalization_failed",
)


class RecordingError(RuntimeError):
    """A required capture item could not be retained, or capture is untrusted."""


class _CaptureBusy(RecordingError):
    """Ownership contention is not evidence of capture corruption."""


def _metadata_text(value: str, name: str) -> None:
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise ValueError(f"{name} must be nonempty text of at most 4096 characters")


def _pairs(value: tuple[tuple[str, str], ...]) -> None:
    if not isinstance(value, tuple) or len(value) > 256:
        raise ValueError("configuration must be bounded immutable pairs")
    seen = set()
    for item in value:
        if (
            not isinstance(item, tuple)
            or len(item) != 2
            or any(not isinstance(v, str) or len(v) > 4096 for v in item)
            or not item[0]
            or item[0] in seen
        ):
            raise ValueError("invalid configuration pair")
        seen.add(item[0])


@dataclass(frozen=True)
class StreamSpec:
    stream_id: StreamId
    instrument: Instrument
    key: SubscriptionKey
    adapter_revision: str
    config_hash: str
    adapter_config: tuple[tuple[str, str], ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "stream_id", StreamId(self.stream_id))
        if (
            self.key.instrument_id != self.instrument.instrument_id
            or self.key.venue != self.instrument.venue
            or self.key.api_family != self.instrument.api_family
        ):
            raise ValueError("stream instrument/key mismatch")
        if any(
            not isinstance(v, str) or not v or len(v) > 4096
            for v in (self.adapter_revision, self.config_hash)
        ):
            raise ValueError("missing adapter/config revision")
        _pairs(self.adapter_config)
        if any(k not in _CONFIG_KEYS for k, _ in self.adapter_config):
            raise ValueError("adapter configuration is not public/allowlisted")


@dataclass(frozen=True)
class RecordedBatch:
    delivery_index: int
    events: tuple[EventEnvelope, ...]


@dataclass(frozen=True)
class RecordedCheckpoint:
    delivery_index: int
    checkpoint: BookCheckpoint
    observer_state: bytes = b""


@dataclass(frozen=True)
class _DecodedCheckpoint:
    delivery_index: int
    checkpoint: BookCheckpoint
    digest: bytes
    payload_bytes: int
    path: str
    row_offset: int


_CheckpointReference = tuple[weakref.ReferenceType[BookCheckpoint], int, bytes, int]
_PendingCheckpoint = tuple[RecordedCheckpoint, bytes, str, _CheckpointReference | None]


@dataclass(frozen=True)
class FileRecord:
    path: str
    kind: str
    sha256: str
    size_bytes: int
    row_count: int
    first_ordinal: int | None = None
    last_ordinal: int | None = None
    first_delivery: int | None = None
    last_delivery: int | None = None
    stream_id: str | None = None


_QueueValue = RawFrame | RecordedBatch | RecordedCheckpoint | StreamSpec


@dataclass
class _RawFileStats:
    path: str
    row_count: int
    first_ordinal: int
    last_ordinal: int


@dataclass
class _FileStats:
    row_count: int = 0
    first_ordinal: int | None = None
    last_ordinal: int | None = None
    first_delivery: int | None = None
    last_delivery: int | None = None

    def add(self, ordinal: int | None, delivery: int | None) -> None:
        self.row_count += 1
        if ordinal is not None:
            self.first_ordinal = (
                ordinal
                if self.first_ordinal is None
                else min(self.first_ordinal, ordinal)
            )
            self.last_ordinal = (
                ordinal
                if self.last_ordinal is None
                else max(self.last_ordinal, ordinal)
            )
        if delivery is not None:
            self.first_delivery = (
                delivery
                if self.first_delivery is None
                else min(self.first_delivery, delivery)
            )
            self.last_delivery = (
                delivery
                if self.last_delivery is None
                else max(self.last_delivery, delivery)
            )


@dataclass(frozen=True)
class RecorderLimits:
    # Raw and normalized callbacks occupy separate slots. The retained terminal
    # burst exceeds 2,400 items in two seconds; native checkpoint service and
    # live producer contention require finite headroom, not a larger byte cap.
    queue_count: int = 4096
    queue_bytes: int = 128 * 1024 * 1024
    raw_rotation_bytes: int = 16 * 1024 * 1024
    parquet_batch_count: int = 128
    parquet_batch_bytes: int = 16 * 1024 * 1024
    max_row_bytes: int = 256 * 1024 * 1024
    max_files: int = 100_000
    max_streams: int = 1024
    min_free_bytes: int = 64 * 1024 * 1024
    managed_budget_bytes: int = 10 * 1024 * 1024 * 1024
    retention_max_sessions: int = 100
    finalize_timeout: float = 30.0
    checkpoint_interval_batches: int = 1000
    max_query_rows: int = 10_000
    parquet_buffer_count: int = 4096
    reader_cache_bytes: int = 32 * 1024 * 1024
    reader_cache_count: int = 8192
    checkpoint_group_count: int = 64
    checkpoint_group_bytes: int = 16 * 1024 * 1024

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or value < 0
            ):
                raise ValueError("invalid recording limit")
            if field.name != "finalize_timeout" and type(value) is not int:
                raise ValueError("count/byte limits must be integers")
            if field.name == "finalize_timeout" and not 0 < value <= 3600:
                raise ValueError("invalid finalize deadline")
            if field.name != "min_free_bytes" and value == 0:
                raise ValueError("recording limits must be positive")
        if self.max_row_bytes > 256 * 1024 * 1024:
            raise ValueError("row bound exceeds wire decoder bound")
        if (
            self.max_files > 100_000
            or self.max_streams > 1024
            or self.max_query_rows > 10_000
            or self.parquet_batch_count > 4096
            or self.parquet_buffer_count > 65_536
            or self.parquet_batch_bytes > 256 * 1024 * 1024
            or self.reader_cache_bytes > 256 * 1024 * 1024
            or self.reader_cache_count > 65_536
            or self.checkpoint_group_count > 4096
        ):
            raise ValueError("reader safety limit exceeded")


def _parquet_group_bound(limits: RecorderLimits, row_count: int) -> int:
    # A single atomic row may exceed the normal batching target. Multi-row
    # groups are bounded by the aggregate payload target, not one row's limit.
    # Query columns duplicate a subset of payload metadata; reserve their bytes
    # plus a bounded encoding/page allowance before asking Arrow to allocate.
    payload_bound = (
        limits.max_row_bytes if row_count == 1 else limits.parquet_batch_bytes
    )
    return 2 * payload_bound + 1024 * 1024


_CacheValue = TypeVar("_CacheValue")


class _ReaderCache(Generic[_CacheValue]):
    """A small count/byte-bounded LRU of immutable decoded capture evidence."""

    def __init__(self, limits: RecorderLimits):
        self.entries: OrderedDict[tuple[str, int], tuple[_CacheValue, int]] = (
            OrderedDict()
        )
        self.capacity = limits.reader_cache_count
        self.byte_capacity = limits.reader_cache_bytes
        self.used_bytes = 0

    def get(self, key: tuple[str, int]) -> _CacheValue | None:
        entry = self.entries.get(key)
        if entry is None:
            return None
        self.entries.move_to_end(key)
        return entry[0]

    def put(self, key: tuple[str, int], value: _CacheValue, size: int) -> None:
        size += _size(key) + 256  # Key, entry tuple and ordered-map bookkeeping.
        if size > self.byte_capacity:
            return
        previous = self.entries.pop(key, None)
        if previous is not None:
            self.used_bytes -= previous[1]
        while self.entries and (
            len(self.entries) >= self.capacity
            or self.used_bytes + size > self.byte_capacity
        ):
            _, (_, removed_size) = self.entries.popitem(last=False)
            self.used_bytes -= removed_size
        self.entries[key] = (value, size)
        self.used_bytes += size

    def clear(self) -> None:
        self.entries.clear()
        self.used_bytes = 0


@dataclass(frozen=True)
class RecorderHealth:
    state: str
    queue_count: int
    queue_bytes: int
    high_water_count: int
    high_water_bytes: int
    incomplete_reasons: tuple[str, ...]
    written_bytes: int

    @property
    def terminal_failure(self) -> bool:
        """Whether the required sink is unusable, rather than merely incomplete."""
        return any(
            reason.startswith(_TERMINAL_FAILURE_PREFIXES)
            for reason in self.incomplete_reasons
        )


@dataclass(frozen=True)
class SessionManifest:
    schema_version: int
    session_id: str
    clock_id: str
    streams: tuple[StreamSpec, ...]
    config: tuple[tuple[str, str], ...]
    code_revision: str
    provenance: str
    license: str
    created_wall_ns: int
    finalized_wall_ns: int
    complete: bool
    incomplete_reasons: tuple[str, ...]
    files: tuple[FileRecord, ...]
    raw_count: int
    event_count: int
    batch_count: int
    checkpoint_count: int
    limits: RecorderLimits
    merge_order: str = "normalized_callback_delivery_index"
    capture_scope: str = "declared_streams_only"
    wire_schema_version: int = wire.WIRE_SCHEMA_VERSION
    gaps: tuple[EventEnvelope, ...] = ()

    def to_dict(self) -> dict:
        return _encode(self)


_MODELS = {
    cls.__name__: cls
    for cls in (StreamSpec, FileRecord, RecorderLimits, SessionManifest)
}


def _encode(value):
    if type(value).__name__ in _MODELS and is_dataclass(value):
        return {
            "$type": type(value).__name__,
            **{f.name: _encode(getattr(value, f.name)) for f in fields(value)},
        }
    if isinstance(value, tuple):
        return [_encode(v) for v in value]
    if isinstance(value, float):
        return str(value)
    return wire.to_wire(value, canonical=False)


def _read_bounded(
    handle: BinaryIO | gzip.GzipFile, bound: int, oversized_message: str
) -> bytes:
    first_size = min(64 * 1024, bound + 1)
    value = handle.read(first_size)
    if len(value) > bound:
        raise RecordingError(oversized_message)
    if len(value) < first_size:
        return value
    with io.BytesIO() as output:
        output.write(value)
        size = len(value)
        while True:
            chunk = handle.read(min(256 * 1024, bound + 1 - size))
            size += len(chunk)
            if size > bound:
                raise RecordingError(oversized_message)
            if not chunk:
                return output.getvalue()
            output.write(chunk)


def _decode_manifest(payload: bytes) -> SessionManifest:
    from typing import get_type_hints, get_args, get_origin

    hints_by_name = {name: get_type_hints(kind) for name, kind in _MODELS.items()}

    def decode(value, kind):
        if get_origin(kind) is tuple:
            args = get_args(kind)
            if not isinstance(value, list):
                raise ValueError("expected immutable array")
            if len(args) == 2 and args[1] is Ellipsis:
                return tuple(decode(v, args[0]) for v in value)
            if len(args) != len(value):
                raise ValueError("tuple width mismatch")
            return tuple(decode(v, k) for v, k in zip(value, args, strict=True))
        if isinstance(kind, type) and kind.__name__ in _MODELS:
            if (
                not isinstance(value, dict)
                or value.get("$type") != kind.__name__
                or set(value) != {f.name for f in fields(kind)} | {"$type"}
            ):
                raise ValueError("unknown/missing manifest fields")
            hints = hints_by_name[kind.__name__]
            return kind(
                **{name: decode(value[name], typ) for name, typ in hints.items()}
            )
        if kind is float:
            result = float(value)
            if not 0 < result <= 3600:
                raise ValueError("invalid finalize deadline")
            return result
        return wire.from_wire(value, kind)

    if len(payload) > _MANIFEST_LIMIT:
        raise RecordingError("oversized manifest")
    try:
        result = decode(json.loads(payload), SessionManifest)
        if (
            result.schema_version not in (2, STORAGE_SCHEMA_VERSION)
            or result.wire_schema_version != wire.WIRE_SCHEMA_VERSION
            or result.merge_order != "normalized_callback_delivery_index"
            or result.capture_scope != "declared_streams_only"
        ):
            raise ValueError("unsupported capture schema/order/scope")
        for name in ("code_revision", "provenance", "license", "clock_id"):
            _metadata_text(getattr(result, name), name)
        return result
    except (ValueError, TypeError, KeyError) as exc:
        raise RecordingError("invalid manifest") from exc


def _json(value) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def _safe(base: Path, relative: str) -> Path:
    path = Path(relative)
    if (
        path.is_absolute()
        or not path.parts
        or any(p in ("..", ".") for p in path.parts)
    ):
        raise RecordingError("unsafe capture path")
    # All callers supply an already-resolved managed root. With absolute paths
    # and traversal rejected, checking each child component is sufficient; a
    # second realpath walk per record only repeats the same filesystem checks.
    result = base
    for component in path.parts:
        result = result / component
        if result.is_symlink():
            raise RecordingError("symlink capture path")
    return result


def _hash(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _atomic(path: Path, payload: bytes) -> None:
    partial = path.with_name(path.name + ".partial")
    with partial.open("xb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(partial, path)
    _sync_dir(path.parent)


def _sync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@lru_cache(maxsize=128)
def _size_fields(kind: type[object]) -> tuple[str, ...]:
    # Cache schema descriptors, never instances or their resident byte totals.
    return tuple(field.name for field in fields(kind)) if is_dataclass(kind) else ()


def _size(value: object) -> int:
    """Conservative resident-byte accounting; no JSON, compression or I/O."""
    size = sys.getsizeof(value)
    if isinstance(value, (tuple, frozenset)):
        for item in value:
            size += _size(item)
    else:
        # The cache keys are class objects, not potentially unhashable instances.
        for name in _size_fields(cast(Hashable, type(value))):
            size += _size(getattr(value, name))
    return size


def _managed_bytes(root: Path) -> int:
    """Count actual managed file bytes without following symlink boundaries."""
    total = 0
    for directory, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if not Path(directory, d).is_symlink()]
        for name in names:
            path = Path(directory, name)
            if not path.is_symlink():
                total += path.stat().st_size
    return total


def _catalog(root: Path) -> sqlite3.Connection:
    path = _safe(root, "catalog.sqlite3")
    db = sqlite3.connect(path, timeout=10)
    db.execute(
        "CREATE TABLE IF NOT EXISTS sessions (session_id TEXT PRIMARY KEY, "
        "path TEXT NOT NULL, state TEXT NOT NULL, created_ns TEXT NOT NULL, "
        "bytes INTEGER NOT NULL DEFAULT 0)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    db.commit()
    return db


def _capture_marker(path: Path, handle: BinaryIO | None = None) -> Path | None:
    """Select exactly one regular ownership marker, including historical stores."""
    marker = None
    for name in (".active", ".active-v3"):
        candidate = path / name
        try:
            metadata = candidate.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(metadata.st_mode):
            raise RecordingError("unsafe capture ownership marker")
        if marker is not None:
            raise RecordingError("ambiguous capture ownership markers")
        marker = candidate
    if handle is not None and (
        marker is None
        or not os.path.samestat(os.fstat(handle.fileno()), marker.lstat())
    ):
        raise RecordingError("capture ownership marker changed")
    return marker


def _open_capture_marker(marker: Path, *, readonly: bool = False) -> BinaryIO:
    flags = os.O_RDONLY if readonly else os.O_RDWR
    descriptor = os.open(marker, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise RecordingError("unsafe capture ownership marker")
        return os.fdopen(descriptor, "rb" if readonly else "r+b")
    except BaseException:
        os.close(descriptor)
        raise


def _capture_committed(marker: Path, handle: BinaryIO) -> bool:
    """Read publication state only while holding the stable marker's flock."""
    return marker.name == ".active" or (
        marker.name == ".active-v3" and os.pread(handle.fileno(), 2, 0) == b"C"
    )


def _capture_unchanged(path: Path, marker: Path, handle: BinaryIO) -> bool:
    """Check locked ownership without treating concurrent removal as corruption."""
    try:
        if not stat.S_ISDIR(path.lstat().st_mode):
            raise RecordingError("unsafe capture root")
        current = _capture_marker(path)
        return current == marker and os.path.samestat(
            os.fstat(handle.fileno()), current.lstat()
        )
    except FileNotFoundError:
        return False


@contextmanager
def _deletion_lease(path: Path) -> Iterator[bool]:
    """Serialize removal on the directory inode even after its marker is gone."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        yield False
        return
    try:
        acquired = True
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            acquired = False
        if acquired:
            try:
                metadata = path.lstat()
            except FileNotFoundError:
                acquired = False
            else:
                if not stat.S_ISDIR(metadata.st_mode):
                    raise RecordingError("unsafe retention directory")
                acquired = os.path.samestat(os.fstat(descriptor), metadata)
        yield acquired
    finally:
        os.close(descriptor)


def _reconcile_retention(root: Path, db: sqlite3.Connection) -> set[str]:
    """Finish durable deletion intents and discard missing finalized rows."""
    locked: set[str] = set()
    rows = db.execute(
        "SELECT session_id,path,state,created_ns FROM sessions "
        "WHERE state IN ('complete','incomplete','deleting')"
    ).fetchall()
    for identity in rows:
        session, relative, state, created_ns = identity
        if relative != session:
            raise RecordingError("unsafe retention catalog")
        path = _safe(root, relative)
        if not path.exists():
            db.execute(
                "DELETE FROM sessions WHERE session_id=? AND path=? "
                "AND state=? AND created_ns=?",
                identity,
            )
            db.commit()
            continue
        if state != "deleting":
            continue
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(metadata.st_mode):
            raise RecordingError("retention target is not a managed directory")
        with _deletion_lease(path) as owned:
            if not owned:
                locked.add(relative)
                continue
            try:
                if not os.path.samestat(metadata, path.lstat()):
                    continue
            except FileNotFoundError:
                continue
            handle: BinaryIO | None = None
            try:
                active = _capture_marker(path)
                if active is not None:
                    try:
                        handle = _open_capture_marker(active)
                    except FileNotFoundError:
                        continue
                    try:
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        locked.add(relative)
                        continue
                    if not _capture_unchanged(path, active, handle):
                        continue
                # The snapshot can outlive deletion and reuse of this session name.
                # Recheck even when a durable intent outlives its deleted marker.
                if (
                    db.execute(
                        "SELECT 1 FROM sessions WHERE session_id=? AND path=? "
                        "AND state=? AND created_ns=?",
                        identity,
                    ).fetchone()
                    is None
                ):
                    continue
                shutil.rmtree(path)
                _sync_dir(root)
                db.execute(
                    "DELETE FROM sessions WHERE session_id=? AND path=? "
                    "AND state=? AND created_ns=?",
                    identity,
                )
                db.commit()
            finally:
                if handle is not None:
                    handle.close()
    return locked


def _lock_recovery(
    path: Path, marker: Path, handle: BinaryIO, db: sqlite3.Connection
) -> bool:
    """Fence recovery mutations with the original ownership and current intent."""
    # A constructor owns the directory before its new marker can be flocked.
    # Join that lease for acquisition, then the marker fences later mutations.
    with _deletion_lease(path) as owned:
        if not owned:
            return False
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        if not _capture_unchanged(path, marker, handle):
            return False
        row = db.execute(
            "SELECT state FROM sessions WHERE session_id=?", (path.name,)
        ).fetchone()
        return row is None or row[0] != "deleting"


def recover_recordings(root: str | Path) -> tuple[Path, ...]:
    """Quarantine unlocked interrupted captures; never salvage them as complete."""
    root = Path(root).expanduser().resolve()
    if not root.exists():
        return ()
    recovered = []
    with _catalog(root) as db:
        pending_deletions = _reconcile_retention(root, db)
        for child in root.iterdir():
            if (
                child.is_symlink()
                or not child.is_dir()
                or child.name.startswith("quarantine-")
                or child.name in pending_deletions
            ):
                continue
            active = _capture_marker(child)
            if active is None:
                continue
            try:
                handle = _open_capture_marker(active)
            except FileNotFoundError:
                continue
            with handle:
                if not _lock_recovery(child, active, handle, db):
                    continue
                manifest = child / "manifest.json"
                # A sealed manifest alone is not a publication decision. Only
                # the committed byte on the locked v3 inode permits recovery.
                if _capture_committed(active, handle) and manifest.exists():
                    fcntl.flock(handle, fcntl.LOCK_UN)
                    verified = False
                    try:
                        with RecordingReader(child, allow_incomplete=True) as reader:
                            finalized = reader.manifest
                            if finalized.session_id != child.name:
                                raise RecordingError("managed session path mismatch")
                            session_bytes = _managed_bytes(child)
                    except _CaptureBusy:
                        continue
                    except (RecordingError, OSError, sqlite3.Error):
                        pass
                    else:
                        verified = True
                    # The reader protected verification, not this later mutation.
                    # Both repair and quarantine must rejoin the original owner
                    # and observe deletion intents committed during either gap.
                    if not _lock_recovery(child, active, handle, db):
                        continue
                    if verified:
                        if not _capture_committed(active, handle):
                            continue
                        db.execute(
                            "INSERT INTO sessions VALUES (?,?,?,?,?) "
                            "ON CONFLICT(session_id) DO UPDATE SET "
                            "path=excluded.path,state=excluded.state,"
                            "created_ns=excluded.created_ns,bytes=excluded.bytes",
                            (
                                finalized.session_id,
                                child.name,
                                "complete" if finalized.complete else "incomplete",
                                str(finalized.created_wall_ns),
                                session_bytes,
                            ),
                        )
                        db.commit()
                        continue
                # Snapshot this generation under its exclusive marker lock. The
                # rename releases its pathname before the catalog transition;
                # another recovery may remove the old row and allow ID reuse.
                identity = db.execute(
                    "SELECT session_id,path,state,created_ns FROM sessions "
                    "WHERE session_id=?",
                    (child.name,),
                ).fetchone()
                destination = root / f"quarantine-{child.name}-{time.time_ns()}"
                os.replace(child, destination)
                _sync_dir(root)
                if identity is not None:
                    # created_ns is wall-clock metadata, not a unique token.
                    # Fence the absent pathname against admission as well, so
                    # even a replacement with matching timestamps is untouched.
                    db.execute("BEGIN IMMEDIATE")
                    try:
                        child.lstat()
                    except FileNotFoundError:
                        db.execute(
                            "UPDATE sessions SET state='quarantined', path=? "
                            "WHERE session_id=? AND path=? AND state=? AND created_ns=?",
                            (destination.name, *identity),
                        )
                    db.commit()
                recovered.append(destination)
    return tuple(recovered)


class Recorder:
    def __init__(
        self,
        root: str | Path,
        *,
        session_id: str,
        clock_id: str,
        streams: tuple[StreamSpec, ...] = (),
        config: tuple[tuple[str, str], ...] = (),
        code_revision: str = "unknown",
        provenance: str = "public market data",
        license: str = "unspecified",
        limits: RecorderLimits = RecorderLimits(),
    ):
        if not isinstance(session_id, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", session_id
        ):
            raise ValueError("session id is not a safe path component")
        for name, value in (
            ("clock_id", clock_id),
            ("code_revision", code_revision),
            ("provenance", provenance),
            ("license", license),
        ):
            _metadata_text(value, name)
        _pairs(config)
        if (
            not isinstance(streams, tuple)
            or len(streams) > limits.max_streams
            or any(not isinstance(spec, StreamSpec) for spec in streams)
            or _size(streams) > _MANIFEST_LIMIT
        ):
            raise ValueError("invalid/oversized initial stream metadata")
        self.created_wall_ns = time.time_ns()
        initial_payload = _json(
            {
                "schema_version": str(STORAGE_SCHEMA_VERSION),
                "session_id": session_id,
                "clock_id": clock_id,
                "streams": [_encode(s) for s in streams],
                "config": _encode(config),
                "code_revision": code_revision,
                "provenance": provenance,
                "license": license,
                "created_wall_ns": str(self.created_wall_ns),
            }
        )
        if len(initial_payload) > _MANIFEST_LIMIT:
            raise ValueError("oversized initial session metadata")
        # Includes the initial SQLite pages, root catalog row/journal, and metadata.
        initialization_bytes = len(initial_payload) + 128 * 1024
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        recover_recordings(self.root)
        self.session_id, self.clock_id, self.limits = session_id, clock_id, limits
        self.config, self.code_revision = config, code_revision
        self.provenance, self.license = provenance, license
        self._condition = threading.Condition()
        self._queue: deque[tuple[str, _QueueValue, int]] = deque()
        self._queue_bytes = self._high_count = self._high_bytes = 0
        self._inflight_count = self._inflight_bytes = 0
        self._reasons: list[str] = []
        self._closing = self._done = self._abandon = self._published = False
        self._delivery = 0
        self._gaps: list[EventEnvelope] = []
        self._last_disk_check = float("-inf")
        self._disk_total = 0
        self._disk_free = 0
        self._finalize_lock = asyncio.Lock()
        self._streams: dict[str, StreamSpec] = {}
        self._files: list[FileRecord] = []
        self._written_bytes = self._raw_count = self._event_count = (
            self._batch_count
        ) = 0
        self._checkpoint_count = 0
        self._manifest: SessionManifest | None = None
        self._pending: dict[StreamId, list[tuple[RecordedBatch, bytes]]] = {}
        # Worker-owned; at most one target per stream, retained after flushing.
        self._group_targets: dict[StreamId, int] = {}
        self._pending_count = 0
        self._aux_paths: dict[str, str] = {}
        self._checkpoint_anchors: dict[str, _CheckpointReference] = {}
        self._pending_bytes = 0
        self._raw_handle: BinaryIO | None = None
        self._raw_info: _RawFileStats | None = None
        self._raw_bytes = 0
        self._connection: sqlite3.Connection | None = None
        self._raw_sequence = self._parquet_sequence = self._checkpoint_sequence = 0
        self._enforce_retention(initialization_bytes)
        self._check_disk()
        self._reserve_disk(initialization_bytes)
        self.path = _safe(self.root, session_id)
        active: BinaryIO | None = None
        publication: mmap.mmap | None = None
        claimed = False
        identity = (session_id, session_id, str(self.created_wall_ns))
        try:
            with _catalog(self.root) as db:
                # Only admission holds a catalog write transaction. In particular,
                # an old deletion must durably relinquish this ID before mkdir.
                db.execute("BEGIN IMMEDIATE")
                if (
                    db.execute(
                        "SELECT 1 FROM sessions WHERE session_id=?", (session_id,)
                    ).fetchone()
                    is not None
                ):
                    raise RecordingError("session id is already cataloged")
                self.path.mkdir()
                metadata = self.path.lstat()
                try:
                    with _deletion_lease(self.path) as owned:
                        if not owned or not os.path.samestat(
                            metadata, self.path.lstat()
                        ):
                            raise RecordingError("capture directory ownership changed")
                        active = (self.path / ".active-v3").open("x+b")
                        self._active = active
                        fcntl.flock(active, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        db.execute(
                            "INSERT INTO sessions VALUES (?,?,?,?,0)",
                            (
                                session_id,
                                session_id,
                                "initializing",
                                str(self.created_wall_ns),
                            ),
                        )
                        db.commit()
                        claimed = True
                        # No catalog transaction spans initialization. The directory
                        # lease protects the new generation until its active row is
                        # published, including the marker's creation/acquisition gap.
                        active.write(b"P")
                        active.flush()
                        os.fsync(active.fileno())
                        publication = mmap.mmap(
                            active.fileno(),
                            1,
                            flags=mmap.MAP_SHARED,
                            prot=mmap.PROT_READ | mmap.PROT_WRITE,
                        )
                        self._publication = publication
                        for subdir in ("raw", "normalized", "checkpoints"):
                            (self.path / subdir).mkdir()
                        self._initialize_index()
                        for spec in streams:
                            self._validate_stream(spec)
                            self._streams[spec.stream_id] = spec
                        _atomic(self.path / "session.json", initial_payload)
                        _sync_dir(self.root)
                        if (
                            db.execute(
                                "UPDATE sessions SET state='active' WHERE session_id=? "
                                "AND path=? AND created_ns=? AND state='initializing'",
                                identity,
                            ).rowcount
                            != 1
                        ):
                            raise RecordingError("capture catalog ownership changed")
                        db.commit()
                        claimed = False
                except BaseException:
                    # Before marker creation, admission still owns the catalog
                    # transaction. Remove only this generation's empty directory;
                    # rmdir preserves any marker, evidence, or other owner's files.
                    if active is None and not claimed:
                        try:
                            if os.path.samestat(metadata, self.path.lstat()):
                                self.path.rmdir()
                        except OSError:
                            # Replacement, nonempty paths, and cleanup failures
                            # must not hide the original admission failure.
                            pass
                    raise
            # Imports and dependency failures surface before any feed lease starts.
            import pyarrow as pa
            import pyarrow.parquet  # noqa: F401
            import duckdb  # noqa: F401

            # Arrow's first Python-to-table conversion lazily loads conversion
            # dependencies. Prepare that path before admission, not during the
            # first loss-intolerant flush while callbacks are arriving.
            pa.Table.from_pylist([], schema=_parquet_schema())
            from .projection import RecordingProjection

            self._projection = RecordingProjection(
                streams,
                dedup_capacity=int(dict(config).get("dedup_capacity", "50000")),
                poll_interval=float(dict(config).get("poll_interval", "2")),
            )
            self._check_disk(force=True)
            self._thread = threading.Thread(
                target=self._run, name=f"recorder-{session_id}", daemon=True
            )
            self._thread.start()
        except BaseException:
            try:
                if claimed:
                    with _catalog(self.root) as db:
                        db.execute(
                            "DELETE FROM sessions WHERE session_id=? AND path=? "
                            "AND created_ns=? AND state='initializing'",
                            identity,
                        )
            finally:
                try:
                    if publication is not None:
                        publication.close()
                finally:
                    if active is not None:
                        active.close()
            raise

    @property
    def _db(self) -> sqlite3.Connection:
        connection = self._connection
        if connection is None:
            raise RecordingError("writer catalog is not open")
        return connection

    def _initialize_index(self):
        with sqlite3.connect(self.path / "index.sqlite3") as db:
            db.executescript("""
                PRAGMA journal_mode=DELETE;
                CREATE TABLE metadata(key TEXT PRIMARY KEY, value BLOB NOT NULL);
                CREATE TABLE raw(stream TEXT, ordinal TEXT, path TEXT, offset INTEGER,
                    length INTEGER, payload_hash TEXT, PRIMARY KEY(stream,ordinal), UNIQUE(ordinal));
                CREATE TABLE batches(delivery INTEGER PRIMARY KEY, stream TEXT, ordinal TEXT,
                    first_event INTEGER, last_event INTEGER, path TEXT,
                    row_group INTEGER, row_offset INTEGER,
                    event_count INTEGER, receive_wall_ns TEXT, receive_mono_ns TEXT);
                CREATE INDEX batch_ordinal ON batches(ordinal,delivery);
                CREATE TABLE checkpoints(delivery INTEGER, stream TEXT, path TEXT,
                    row_offset INTEGER, aux_path TEXT,
                    PRIMARY KEY(delivery,stream DESC)) WITHOUT ROWID;
                CREATE TABLE files(path TEXT PRIMARY KEY, metadata BLOB NOT NULL);
            """)
            db.execute(
                "INSERT INTO metadata VALUES ('session_id',?)", (self.session_id,)
            )
            db.execute("INSERT INTO metadata VALUES ('clock_id',?)", (self.clock_id,))

    @property
    def last_delivery_index(self) -> int:
        with self._condition:
            return self._delivery

    @property
    def health(self) -> RecorderHealth:
        with self._condition:
            state = (
                "incomplete"
                if self._reasons
                else ("finalized" if self._done else "recording")
            )
            return RecorderHealth(
                state,
                len(self._queue) + self._inflight_count,
                self._queue_bytes + self._inflight_bytes,
                self._high_count,
                self._high_bytes,
                tuple(self._reasons),
                self._written_bytes,
            )

    def mark_incomplete(self, reason: str) -> None:
        reason = str(reason)[:256] or "capture_incomplete"
        with self._condition:
            if reason not in self._reasons and len(self._reasons) < 64:
                self._reasons.append(reason)
            elif reason.startswith(_TERMINAL_FAILURE_PREFIXES) and not any(
                r.startswith(_TERMINAL_FAILURE_PREFIXES) for r in self._reasons
            ):
                # A full diagnostic list must not conceal a dead required sink.
                self._reasons[-1] = reason

    def _validate_stream(self, spec: StreamSpec):
        if not isinstance(spec, StreamSpec):
            raise TypeError("expected StreamSpec")
        previous = self._streams.get(spec.stream_id)
        if previous is not None and previous != spec:
            raise RecordingError("stream metadata cannot be replaced")
        if previous is None and len(self._streams) >= self.limits.max_streams:
            raise RecordingError("stream capacity exceeded")

    def register_stream(self, spec: StreamSpec) -> None:
        with self._condition:
            self._validate_stream(spec)
            if self._streams.get(spec.stream_id) == spec:
                return
            self._offer("stream", spec, _size(spec))
            self._streams[spec.stream_id] = spec

    def _identity(self, value):
        if value.session_id != self.session_id or value.clock_id != self.clock_id:
            raise RecordingError("session/clock provenance mismatch")
        if value.stream_id not in self._streams:
            raise RecordingError("stream must be registered before data")

    def append_raw(self, frame: RawFrame) -> None:
        self._identity(frame)
        self._offer("raw", frame, _size(frame))

    def append_events(self, events: tuple[EventEnvelope, ...]) -> None:
        if not isinstance(events, tuple) or not events:
            raise RecordingError("expected nonempty immutable source batch")
        first = events[0]
        self._identity(first)
        spec = self._streams[first.stream_id]
        for index, event in enumerate(events):
            self._identity(event)
            if (
                event.stream_id != first.stream_id
                or event.ingest_ordinal != first.ingest_ordinal
                or event.event_index != index
                or event.key != spec.key
                or event.instrument_metadata_version != spec.instrument.metadata_version
            ):
                raise RecordingError("inconsistent source-message batch")
        size = _size(events)
        with self._condition:
            batch = RecordedBatch(self._delivery + 1, events)
            self._offer("events", batch, size)
            self._delivery += 1
            for event in events:
                if isinstance(event.payload, Gap) and event.payload.capture_lost:
                    self.mark_incomplete(
                        "source_capture_lost:" + event.payload.reason_code
                    )

    def append_checkpoint(
        self,
        checkpoint: BookCheckpoint,
        *,
        delivery_index: int | None = None,
        observer_state: bytes = b"",
    ) -> None:
        if (
            checkpoint.stream_id not in self._streams
            or checkpoint.session_id != self.session_id
        ):
            raise RecordingError("checkpoint provenance mismatch")
        with self._condition:
            position = self._delivery if delivery_index is None else delivery_index
            if not 0 <= position <= self._delivery:
                raise RecordingError("checkpoint delivery position outside capture")
            record = RecordedCheckpoint(position, checkpoint, observer_state)
            self._offer("checkpoint", record, _size(record))

    def _offer(self, kind: str, value: _QueueValue, size: int) -> None:
        with self._condition:
            if self._closing or self._done:
                raise RecordingError("recorder is closed")
            # Source gaps are truthful capture status, not a dead writer.
            if any(r.startswith(_TERMINAL_FAILURE_PREFIXES) for r in self._reasons):
                raise RecordingError("required recorder sink failed")
            count = len(self._queue) + self._inflight_count + 1
            total = self._queue_bytes + self._inflight_bytes + size
            if count > self.limits.queue_count or total > self.limits.queue_bytes:
                self.mark_incomplete("queue_overflow")
                raise RecordingError("recorder queue count/byte capacity exceeded")
            self._queue.append((kind, value, size))
            self._queue_bytes += size
            self._high_count, self._high_bytes = (
                max(self._high_count, count),
                max(self._high_bytes, total),
            )
            self._condition.notify()

    def _check_disk(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_disk_check < 1:
            return
        # Reservations cover buffered writes until actual file sizes replace them.
        if self._raw_handle is not None:
            self._raw_handle.flush()
        self._disk_free = shutil.disk_usage(self.root).free
        if self._disk_free < self.limits.min_free_bytes:
            raise RecordingError("low_disk")
        total = _managed_bytes(self.root)
        self._disk_total = total
        self._last_disk_check = now
        if total >= self.limits.managed_budget_bytes:
            raise RecordingError("managed_disk_budget_exceeded")

    def _reserve_disk(self, amount):
        self._check_disk()
        if self._disk_total + amount >= self.limits.managed_budget_bytes:
            raise RecordingError("managed_disk_budget_exceeded")
        if self._disk_free - amount < self.limits.min_free_bytes:
            raise RecordingError("low_disk")
        self._disk_total += amount
        self._disk_free -= amount

    def _enforce_retention(self, required_bytes: int = 0) -> None:
        with _catalog(self.root) as db:
            _reconcile_retention(self.root, db)
            rows = db.execute(
                "SELECT session_id,path,state,created_ns FROM sessions WHERE state IN "
                "('complete','incomplete') ORDER BY length(created_ns),created_ns"
            ).fetchall()
            total = _managed_bytes(self.root)
            remaining = len(rows)
            for session, relative, state, created_ns in rows:
                if (
                    remaining < self.limits.retention_max_sessions
                    and total + required_bytes < self.limits.managed_budget_bytes
                ):
                    break
                path = _safe(self.root, relative)
                with _deletion_lease(path) as owned:
                    if not owned:
                        continue
                    active = _capture_marker(path)
                    if active is None:
                        continue
                    try:
                        handle = _open_capture_marker(active)
                    except FileNotFoundError:
                        continue
                    with handle:
                        try:
                            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            continue
                        if not _capture_unchanged(path, active, handle):
                            continue
                        if not _capture_committed(active, handle):
                            continue
                        # Catalog path must identify exactly this managed session.
                        if (
                            path.name != session
                            or not (path / "manifest.json").is_file()
                        ):
                            raise RecordingError("unsafe retention catalog")
                        claimed = db.execute(
                            "UPDATE sessions SET state='deleting' WHERE session_id=? "
                            "AND path=? AND state=? AND created_ns=?",
                            (session, relative, state, created_ns),
                        ).rowcount
                        db.commit()
                        if not claimed:
                            continue
                        shutil.rmtree(path)
                        _sync_dir(self.root)
                        db.execute(
                            "DELETE FROM sessions WHERE session_id=? AND path=? "
                            "AND state='deleting' AND created_ns=?",
                            (session, relative, created_ns),
                        )
                        db.commit()
                total = _managed_bytes(self.root)
                remaining -= 1

    def _add_file(self, path, kind, count, ordinals=(), deliveries=(), stream=None):
        if len(self._files) >= self.limits.max_files - 1:
            raise RecordingError("capture file capacity exceeded")
        record = FileRecord(
            str(path.relative_to(self.path)),
            kind,
            _hash(path),
            path.stat().st_size,
            count,
            min(ordinals) if ordinals else None,
            max(ordinals) if ordinals else None,
            min(deliveries) if deliveries else None,
            max(deliveries) if deliveries else None,
            stream,
        )
        self._files.append(record)
        self._written_bytes += record.size_bytes
        self._db.execute(
            "INSERT INTO files VALUES (?,?)", (record.path, _json(_encode(record)))
        )
        return record

    def _write_raw(self, frame: RawFrame) -> None:
        payload = wire.dumps(frame, canonical=False) + b"\n"
        if len(payload) > self.limits.max_row_bytes:
            raise RecordingError("oversized raw row")
        compressed = gzip.compress(payload, compresslevel=3, mtime=0)
        compressed_size = len(compressed)
        self._reserve_disk(compressed_size + 512)
        if (
            self._raw_handle is not None
            and self._raw_bytes + compressed_size > self.limits.raw_rotation_bytes
        ):
            self._close_raw()
        if self._raw_handle is None:
            self._raw_sequence += 1
            relative = f"raw/{self._raw_sequence:08d}.jsonl.gz"
            self._raw_handle = (self.path / (relative + ".partial")).open(
                "xb", buffering=64 * 1024
            )
            self._raw_info = _RawFileStats(
                relative, 0, frame.ingest_ordinal, frame.ingest_ordinal
            )
        info, handle = self._raw_info, self._raw_handle
        if info is None or handle is None:
            raise RecordingError("raw writer state is not initialized")
        relative = info.path
        offset = self._raw_bytes
        if handle.write(compressed) != compressed_size:
            raise RecordingError("short raw write")
        self._raw_bytes += compressed_size
        self._db.execute(
            "INSERT INTO raw VALUES (?,?,?,?,?,?)",
            (
                frame.stream_id,
                str(frame.ingest_ordinal),
                relative,
                offset,
                compressed_size,
                frame.payload_sha256,
            ),
        )
        info.row_count += 1
        info.first_ordinal = min(info.first_ordinal, frame.ingest_ordinal)
        info.last_ordinal = max(info.last_ordinal, frame.ingest_ordinal)
        self._raw_count += 1

    def _close_raw(self):
        if self._raw_handle is None:
            return
        self._raw_handle.flush()
        os.fsync(self._raw_handle.fileno())
        self._raw_handle.close()
        info = self._raw_info
        if info is None:
            raise RecordingError("raw writer statistics are missing")
        path = self.path / info.path
        os.replace(str(path) + ".partial", path)
        _sync_dir(path.parent)
        self._add_file(
            path, "raw", info.row_count, (info.first_ordinal, info.last_ordinal)
        )
        self._raw_handle = None
        self._raw_info = None
        self._raw_bytes = 0

    def _event_group_target(self, stream_id: StreamId) -> int:
        limit = self.limits.parquet_batch_count
        if limit < 16:
            return limit
        target = self._group_targets.get(stream_id)
        if target is not None:
            return target
        spread = limit // 16
        soft = limit - spread
        if len(self._pending[stream_id]) < soft:
            return limit
        # Plan only observed near-full first groups, including streams registered
        # after startup. Four-stream waves span at most the final 1/16 of the cap;
        # one cohort stays full, otherwise the first/last use the full/early cap.
        eligible = [
            stream
            for stream, items in self._pending.items()
            if stream not in self._group_targets and len(items) >= soft - 1
        ]
        cohorts = (len(eligible) + 3) // 4
        steps = max(1, cohorts - 1)
        for index, stream in enumerate(eligible):
            self._group_targets[stream] = limit - (index // 4) * spread // steps
        return self._group_targets[stream_id]

    def _write_events(self, batch: RecordedBatch) -> None:
        first = batch.events[0]
        raw_exists = (
            self._db.execute(
                "SELECT 1 FROM raw WHERE stream=? AND ordinal=?",
                (first.stream_id, str(first.ingest_ordinal)),
            ).fetchone()
            is not None
        )
        if not raw_exists and not all(
            is_local_control(event) for event in batch.events
        ):
            self.mark_incomplete("missing_required_raw_evidence")
        elif raw_exists and any(is_local_control(event) for event in batch.events):
            self.mark_incomplete("conflicting_local_raw_origin")
        payload = wire.dumps(batch.events, canonical=False)
        if len(payload) > self.limits.max_row_bytes:
            raise RecordingError("oversized normalized row")
        if (
            self._pending
            and self._pending_bytes + len(payload) > self.limits.parquet_batch_bytes
        ):
            self._flush_events()
        self._pending.setdefault(first.stream_id, []).append((batch, payload))
        self._pending_count += 1
        self._pending_bytes += len(payload)
        if any(
            isinstance(event.payload, Control) and event.payload.kind == "source_change"
            for event in batch.events
        ):
            # A source reset may leave every reducer pristine, with no native
            # event identity to index a post-reset checkpoint. Retain the complete
            # preceding state; replay then applies the captured reset itself.
            self._save_projection(batch.delivery_index - 1)
        self._projection.apply_batch(batch)
        for event in batch.events:
            if isinstance(event.payload, Gap):
                if len(self._gaps) >= 1024:
                    raise RecordingError("manifest gap capacity exceeded")
                self._gaps.append(event)
        boundary = any(
            isinstance(e.payload, Gap)
            or isinstance(e.payload, Control)
            and e.payload.kind in ("source_change", "reset", "disconnect")
            for e in batch.events
        )
        if (
            boundary
            or batch.delivery_index % self.limits.checkpoint_interval_batches == 0
        ):
            self._save_projection(batch.delivery_index)
        if len(self._pending[first.stream_id]) >= self._event_group_target(
            first.stream_id
        ):
            self._flush_events(first.stream_id)
        if (
            self._pending_count >= self.limits.parquet_buffer_count
            or self._pending_bytes >= self.limits.parquet_batch_bytes
        ):
            self._flush_events()

    def _flush_events(self, stream_id: StreamId | None = None) -> None:
        import pyarrow as pa
        import pyarrow.parquet as pq

        limit = self.limits.parquet_batch_count
        streams = list(self._pending) if stream_id is None else [stream_id]
        if stream_id is not None and limit >= 16:
            # Share the existing commit with at most three one-row-short peers.
            # Select before popping so pending order stays deterministic and safe.
            for peer, items in self._pending.items():
                if (
                    peer != stream_id
                    and len(items) == self._group_targets.get(peer, limit) - 1
                ):
                    streams.append(peer)
                    if len(streams) == 4:
                        break
        for stream in streams:
            items = self._pending.pop(stream)
            # Pressure/final flushes also consume the first-group plan forever.
            self._group_targets[stream] = limit
            self._parquet_sequence += 1
            partition = (
                self.path / "normalized" / sha256(stream.encode()).hexdigest()[:24]
            )
            partition.mkdir(exist_ok=True)
            path = partition / f"{self._parquet_sequence:08d}.parquet"
            rows = []
            for batch, payload in items:
                event = batch.events[0]
                rows.append(
                    {
                        "delivery_index": batch.delivery_index,
                        "stream_id": str(stream),
                        "instrument_id": str(event.key.instrument_id),
                        "venue": event.key.venue,
                        "ingest_ordinal": str(event.ingest_ordinal),
                        "receive_wall_ns": str(event.receive_wall_ns),
                        "receive_mono_ns": str(event.receive_mono_ns),
                        "source_mode": event.source_mode,
                        "segment_id": str(event.segment_id),
                        "payload_kind": ",".join(
                            sorted({type(e.payload).__name__ for e in batch.events})
                        ),
                        "event_count": len(batch.events),
                        "payload": payload,
                    }
                )
            table = pa.Table.from_pylist(rows, schema=_parquet_schema())
            if (
                table.nbytes
                > _parquet_group_bound(self.limits, len(items)) - 1024 * 1024
            ):
                raise RecordingError("oversized parquet row group")
            partial = Path(str(path) + ".partial")
            self._reserve_disk(sum(len(payload) for _, payload in items) + 65536)
            pq.write_table(
                table,
                partial,
                compression="zstd",
                row_group_size=self.limits.parquet_batch_count,
                use_dictionary=["stream_id", "venue", "source_mode", "payload_kind"],
            )
            with partial.open("rb") as handle:
                os.fsync(handle.fileno())
            os.replace(partial, path)
            _sync_dir(path.parent)
            relative = str(path.relative_to(self.path))
            for row_number, (batch, _) in enumerate(items):
                event = batch.events[0]
                self._db.execute(
                    "INSERT INTO batches VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        batch.delivery_index,
                        str(stream),
                        str(event.ingest_ordinal),
                        event.event_index,
                        batch.events[-1].event_index,
                        relative,
                        row_number // self.limits.parquet_batch_count,
                        row_number % self.limits.parquet_batch_count,
                        len(batch.events),
                        str(event.receive_wall_ns),
                        str(event.receive_mono_ns),
                    ),
                )
                self._event_count += len(batch.events)
                self._batch_count += 1
            self._add_file(
                path,
                "normalized",
                len(items),
                tuple(b.events[0].ingest_ordinal for b, _ in items),
                tuple(b.delivery_index for b, _ in items),
                str(stream),
            )
            self._pending_count -= len(items)
            self._pending_bytes -= sum(len(payload) for _, payload in items)
        self._db.commit()

    def _save_projection(self, delivery):
        checkpoints = self._projection.checkpoints()
        if checkpoints:
            state = self._projection.checkpoint_state()
            self._write_checkpoint_group(
                tuple(
                    RecordedCheckpoint(delivery, checkpoint, state)
                    for checkpoint in checkpoints
                ),
                share=True,
            )

    def _write_checkpoint_aux(self, state: bytes) -> str:
        digest = sha256(state).hexdigest()
        existing = self._aux_paths.get(digest)
        if existing is not None:
            return existing
        payload = wire.dumps(state, canonical=False)
        if len(payload) > self.limits.max_row_bytes:
            raise RecordingError("oversized checkpoint auxiliary state")
        path = self.path / "checkpoints" / f"aux-{digest}.json.gz"
        compressed = gzip.compress(payload, compresslevel=3, mtime=0)
        self._reserve_disk(len(compressed) + 512)
        _atomic(path, compressed)
        self._add_file(path, "checkpoint_aux", 1)
        relative = str(path.relative_to(self.path))
        self._aux_paths[digest] = relative
        return relative

    def _write_checkpoint(self, record: RecordedCheckpoint) -> None:
        self._write_checkpoint_group((record,))
        self._db.execute(
            "INSERT OR IGNORE INTO metadata(key,value) VALUES (?,?)",
            (f"explicit:{record.delivery_index}", "1"),
        )

    def _write_checkpoint_group(
        self, records: tuple[RecordedCheckpoint, ...], *, share: bool = False
    ) -> None:
        pending: list[_PendingCheckpoint] = []
        pending_bytes = 0
        byte_target = min(self.limits.checkpoint_group_bytes, self.limits.max_row_bytes)
        previous_state: bytes | None = None
        previous_auxiliary: str | None = None
        for record in records:
            cp = record.checkpoint
            spec = None if cp.stream_id is None else self._streams.get(cp.stream_id)
            if (
                spec is None
                or cp.session_id != self.session_id
                or cp.metadata_version != spec.instrument.metadata_version
            ):
                raise RecordingError("checkpoint metadata mismatch")
            # Restore owns strategy/config compatibility, including REST clones.
            if self._db.execute(
                "SELECT 1 FROM checkpoints WHERE delivery=? AND stream=?",
                (record.delivery_index, cp.stream_id),
            ).fetchone():
                continue
            anchor = self._checkpoint_anchors.get(str(cp.stream_id)) if share else None
            new_anchor: _CheckpointReference | None = None
            if (
                anchor is not None
                and anchor[0]() is cp
                and anchor[1] < record.delivery_index
            ):
                # Full logical size still grows when the delivery gains a digit.
                logical_bytes = (
                    anchor[3]
                    + 1
                    + len(str(record.delivery_index))
                    - len(str(anchor[1]))
                )
                if logical_bytes > self.limits.max_row_bytes:
                    raise RecordingError("oversized checkpoint")
                payload = (
                    wire.dumps(
                        (record.delivery_index, anchor[1], anchor[2]), canonical=False
                    )
                    + b"\n"
                )
            else:
                payload = (
                    wire.dumps((record.delivery_index, cp), canonical=False) + b"\n"
                )
                if share:
                    new_anchor = (
                        weakref.ref(cp),
                        record.delivery_index,
                        sha256(memoryview(payload)[:-1]).digest(),
                        len(payload) - 1,
                    )
            if len(payload) > self.limits.max_row_bytes:
                raise RecordingError("oversized checkpoint")
            if pending and (
                pending_bytes + len(payload) > byte_target
                or len(pending) >= self.limits.checkpoint_group_count
            ):
                self._flush_checkpoints(pending)
                pending = []
                pending_bytes = 0
            if (
                record.observer_state is previous_state
                and previous_auxiliary is not None
            ):
                auxiliary_path = previous_auxiliary
            else:
                auxiliary_path = self._write_checkpoint_aux(record.observer_state)
                previous_state, previous_auxiliary = (
                    record.observer_state,
                    auxiliary_path,
                )
            pending.append((record, payload, auxiliary_path, new_anchor))
            pending_bytes += len(payload)
        if pending:
            self._flush_checkpoints(pending)

    def _flush_checkpoints(self, rows: list[_PendingCheckpoint]) -> None:
        self._checkpoint_sequence += 1
        path = self.path / "checkpoints" / f"{self._checkpoint_sequence:08d}.jsonl.gz"
        compressed = gzip.compress(
            b"".join(payload for _, payload, _, _ in rows), compresslevel=3, mtime=0
        )
        self._reserve_disk(len(compressed) + 512)
        _atomic(path, compressed)
        self._add_file(
            path,
            "checkpoint",
            len(rows),
            tuple(
                record.checkpoint.ordinal
                for record, _, _, _ in rows
                if record.checkpoint.ordinal is not None
            ),
            tuple(record.delivery_index for record, _, _, _ in rows),
            str(rows[0][0].checkpoint.stream_id) if len(rows) == 1 else None,
        )
        relative = str(path.relative_to(self.path))
        for offset, (record, _, auxiliary_path, anchor) in enumerate(rows):
            self._db.execute(
                "INSERT INTO checkpoints VALUES (?,?,?,?,?)",
                (
                    record.delivery_index,
                    record.checkpoint.stream_id,
                    relative,
                    offset,
                    auxiliary_path,
                ),
            )
            if anchor is not None:
                self._checkpoint_anchors[str(record.checkpoint.stream_id)] = anchor
        self._checkpoint_count += len(rows)

    def _run(self):
        self._connection = None
        try:
            self._connection = sqlite3.connect(self.path / "index.sqlite3")
            while True:
                with self._condition:
                    self._condition.wait_for(lambda: self._queue or self._closing)
                    if self._abandon or not self._queue and self._closing:
                        break
                    _kind, value, size = self._queue.popleft()
                    self._queue_bytes -= size
                    self._inflight_count, self._inflight_bytes = 1, size
                self._check_disk()
                if isinstance(value, RawFrame):
                    self._write_raw(value)
                elif isinstance(value, RecordedBatch):
                    self._write_events(value)
                elif isinstance(value, RecordedCheckpoint):
                    self._write_checkpoint(value)
                else:
                    self._projection.register_stream(value)
                with self._condition:
                    self._inflight_count = self._inflight_bytes = 0
            if not self._abandon:
                self._flush_events()
                self._save_projection(self._delivery)
                self._close_raw()
                self._db.commit()
        except BaseException as exc:
            self.mark_incomplete(
                "writer_failed:" + type(exc).__name__ + ":" + str(exc)[:160]
            )
        finally:
            try:
                if self._raw_handle is not None:
                    self._raw_handle.close()
                    self._raw_handle = None
                if self._connection is not None:
                    self._connection.close()
                    self._connection = None
                if not self._abandon:
                    self._finish()
                if not self._published:
                    (self.path / "manifest.json").unlink(missing_ok=True)
            except BaseException as exc:
                self.mark_incomplete("finalization_failed:" + type(exc).__name__)
                with self._condition:
                    if not self._abandon and not self._published:
                        self._manifest = self._make_manifest()
            finally:
                try:
                    try:
                        self._publication.close()
                    finally:
                        self._active.close()
                finally:
                    with self._condition:
                        self._queue.clear()
                        self._pending.clear()
                        self._queue_bytes = self._pending_bytes = 0
                        self._pending_count = 0
                        self._inflight_count = self._inflight_bytes = 0
                        self._done = True
                        self._condition.notify_all()

    def _make_manifest(self):
        return SessionManifest(
            STORAGE_SCHEMA_VERSION,
            self.session_id,
            self.clock_id,
            tuple(self._streams.values()),
            self.config,
            self.code_revision,
            self.provenance,
            self.license,
            self.created_wall_ns,
            time.time_ns(),
            not self._reasons,
            tuple(self._reasons),
            tuple(self._files),
            self._raw_count,
            self._event_count,
            self._batch_count,
            self._checkpoint_count,
            self.limits,
            gaps=tuple(self._gaps),
        )

    async def finalize(self) -> SessionManifest:
        async with self._finalize_lock:
            return await self._finalize()

    async def _finalize(self) -> SessionManifest:
        with self._condition:
            if self._manifest is not None and (self._done or self._abandon):
                return self._manifest
            self._closing = True
            self._condition.notify_all()
        deadline = time.monotonic() + self.limits.finalize_timeout
        # Do not schedule a blocked join in the default executor (which would hang
        # asyncio.run shutdown). The owned daemon remains locked until it exits.
        while self._thread.is_alive() and time.monotonic() < deadline:
            await asyncio.sleep(min(0.01, max(0, deadline - time.monotonic())))
        with self._condition:
            # Publication and timeout choose one outcome under the same lock.
            # Cleanup after a committed publication cannot turn it into a timeout.
            if not self._done and not self._published:
                self._abandon = True
                self.mark_incomplete("finalize_timeout")
                self._manifest = self._make_manifest()
            elif self._manifest is None:
                self.mark_incomplete("finalization_failed")
                self._manifest = self._make_manifest()
            return self._manifest

    def _finish(self):
        try:
            index = self.path / "index.sqlite3"
            self._files.append(
                FileRecord(
                    "index.sqlite3",
                    "catalog",
                    _hash(index),
                    index.stat().st_size,
                    self._raw_count + self._batch_count + self._checkpoint_count,
                )
            )
            manifest = self._make_manifest()
            payload = _json(manifest.to_dict())
            if len(payload) > _MANIFEST_LIMIT:
                raise RecordingError("oversized manifest")
            # Initialization and batching reservations are conservative estimates.
            # All owned files are sealed now; settle them before reserving the
            # final manifest rather than falsely retaining unused headroom.
            self._check_disk(force=True)
            self._reserve_disk(len(payload))
            _atomic(self.path / "manifest.json", payload)
            with _catalog(self.root) as db:
                db.execute(
                    "UPDATE sessions SET state=?, bytes=? WHERE session_id=?",
                    (
                        "complete" if manifest.complete else "incomplete",
                        _managed_bytes(self.path),
                        self.session_id,
                    ),
                )
            marker = _capture_marker(self.path, self._active)
            if (
                marker is None
                or marker.name != ".active-v3"
                or os.pread(self._active.fileno(), 2, 0) != b"P"
            ):
                raise RecordingError("capture publication marker changed")
            with self._condition:
                if self._abandon:
                    return
                # All data, the manifest and catalog are durable before this
                # in-memory publication decision on the preallocated shared map.
                # No filesystem calls or cleanup may exclude the deadline.
                # C is not explicitly synced: power loss may conservatively
                # leave P (or an invalid marker), which recovery quarantines.
                self._publication[0] = ord("C")
                self._manifest = manifest
                self._published = True
        except Exception as exc:
            self.mark_incomplete("finalization_failed:" + type(exc).__name__)
            with self._condition:
                if not self._abandon:
                    self._manifest = self._make_manifest()


def _parquet_schema():
    import pyarrow as pa

    return pa.schema(
        [
            (
                name,
                pa.int64()
                if name in ("delivery_index", "event_count")
                else pa.binary()
                if name == "payload"
                else pa.string(),
            )
            for name in (
                "delivery_index",
                "stream_id",
                "instrument_id",
                "venue",
                "ingest_ordinal",
                "receive_wall_ns",
                "receive_mono_ns",
                "source_mode",
                "segment_id",
                "payload_kind",
                "event_count",
                "payload",
            )
        ]
    )


class RecordingReader:
    def __init__(
        self, path: str | Path, *, verify: bool = True, allow_incomplete: bool = False
    ):
        supplied = Path(path).expanduser()
        if supplied.is_symlink():
            raise RecordingError("symlink capture root")
        self.path = supplied.resolve(strict=True)
        active = _capture_marker(self.path)
        if active is None:
            raise FileNotFoundError(self.path / ".active")
        self._active = _open_capture_marker(active, readonly=True)
        self._connection: sqlite3.Connection | None = None
        self._caches_ready = False
        self._verified = False
        self._verified_index: tuple[sqlite3.Connection, SessionManifest] | None = None
        self._unverified_rows = False
        try:
            try:
                fcntl.flock(self._active, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise _CaptureBusy("capture is still active") from exc
            active = _capture_marker(self.path, self._active)
            with _safe(self.path, "manifest.json").open("rb") as handle:
                if active is None or not _capture_committed(active, self._active):
                    raise RecordingError("capture publication is pending or invalid")
                self.manifest = _decode_manifest(
                    _read_bounded(handle, _MANIFEST_LIMIT, "oversized manifest")
                )
            self._raw_cache = _ReaderCache[RawFrame](self.manifest.limits)
            self._group_cache = _ReaderCache[list[dict[str, object]]](
                self.manifest.limits
            )
            self._aux_cache = _ReaderCache[bytes](self.manifest.limits)
            self._batch_cache = _ReaderCache[RecordedBatch](self.manifest.limits)
            self._checkpoint_cache = _ReaderCache[
                tuple[bytes, ...] | _DecodedCheckpoint
            ](self.manifest.limits)
            self._file_paths = _ReaderCache[tuple[Path, ...]](self.manifest.limits)
            self._file_paths.capacity = min(self._file_paths.capacity, 128)
            self._file_paths.byte_capacity = min(
                self._file_paths.byte_capacity, 256 * 1024
            )
            self._caches_ready = True
            self._specs = {s.stream_id: s for s in self.manifest.streams}
            if len(self._specs) != len(self.manifest.streams):
                raise RecordingError("duplicate stream metadata")
            if not self.manifest.complete and not allow_incomplete:
                raise RecordingError(
                    "capture incomplete: " + ",".join(self.manifest.incomplete_reasons)
                )
            index = _safe(self.path, "index.sqlite3")
            self._connection = sqlite3.connect(
                index.as_uri() + "?mode=ro&immutable=1", uri=True
            )
            self._file_map = {f.path: f for f in self.manifest.files}
            if verify:
                self.verify()
                self._verified_index = (self._db, self.manifest)
                self._unverified_rows = False
        except BaseException:
            self.close()
            raise

    @property
    def _db(self) -> sqlite3.Connection:
        connection = self._connection
        if connection is None:
            raise RecordingError("reader catalog is not open")
        return connection

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self) -> None:
        self._verified = False
        self._verified_index = None
        if self._caches_ready:
            self._raw_cache.clear()
            self._group_cache.clear()
            self._batch_cache.clear()
            self._checkpoint_cache.clear()
            self._aux_cache.clear()
            self._file_paths.clear()
            self._caches_ready = False
        if self._connection is not None:
            self._connection.close()
            self._connection = None
        self._active.close()

    def _file(self, relative: str, kind: str) -> Path:
        item = self._file_map.get(relative)
        if item is None or item.kind != kind:
            raise RecordingError("index references undeclared capture file")
        key = (relative, 0)
        paths = self._file_paths.get(key)
        if paths is not None:
            # Retain construction only, never a successful safety check.
            for path in paths:
                if path.is_symlink():
                    raise RecordingError("symlink capture path")
            return paths[-1]
        result = _safe(self.path, relative)
        # Noncanonical manifest paths remain supported without retaining every
        # prefix of an arbitrarily deep path.
        if len(relative) <= 256:
            count = len(Path(relative).parts)
            if count <= 3:
                components = [result]
                while len(components) < count:
                    components.append(components[-1].parent)
                paths = tuple(reversed(components))
                # Path objects retain parsed components and rendered strings;
                # include those plus their internal bookkeeping, not just the
                # shallow object sizes counted by _size.
                size = _size(paths) + sum(
                    _size(path.parts) + _size(str(path)) + 256 for path in paths
                )
                self._file_paths.put(key, paths, size)
        return result

    def _read_gzip(self, path, *, offset=0, length=None):
        bound = self.manifest.limits.max_row_bytes
        with path.open("rb") as handle:
            handle.seek(offset)
            if length is not None:
                if length <= 0 or length > bound + 1024 * 1024:
                    raise RecordingError("oversized compressed row")
                blob = handle.read(length)
                if len(blob) != length:
                    raise RecordingError("truncated compressed row")
                source = io.BytesIO(blob)
            else:
                source = handle
            try:
                with gzip.GzipFile(fileobj=source) as compressed:
                    return _read_bounded(
                        compressed, bound, "oversized decompressed row"
                    )
            except (OSError, EOFError, zlib.error) as exc:
                raise RecordingError("corrupt/truncated gzip") from exc

    def raw_frame(self, stream_id: str, ordinal: int) -> RawFrame | None:
        row = self._db.execute(
            "SELECT path,offset,length,payload_hash FROM raw WHERE stream=? AND ordinal=?",
            (str(stream_id), str(ordinal)),
        ).fetchone()
        if row is None:
            return None
        path = self._file(row[0], "raw")
        cached = self._raw_cache.get((str(stream_id), ordinal))
        if cached is not None:
            return cached
        try:
            frame = wire.loads(
                self._read_gzip(path, offset=row[1], length=row[2]),
                RawFrame,
                max_bytes=self.manifest.limits.max_row_bytes,
            )
        except (ValueError, TypeError) as exc:
            raise RecordingError("invalid raw record") from exc
        if (
            frame.stream_id != stream_id
            or frame.ingest_ordinal != ordinal
            or frame.payload_sha256 != row[3]
            or frame.session_id != self.manifest.session_id
            or frame.clock_id != self.manifest.clock_id
            or stream_id not in self._specs
        ):
            raise RecordingError("raw index/provenance mismatch")
        self._raw_cache.put((str(stream_id), ordinal), frame, _size(frame))
        return frame

    def iter_raw(self) -> Iterator[RawFrame]:
        for stream, ordinal in self._db.execute(
            "SELECT stream,ordinal FROM raw ORDER BY length(ordinal),ordinal"
        ):
            frame = self.raw_frame(stream, int(ordinal))
            if frame is None:
                raise RecordingError("missing indexed raw frame")
            yield frame

    def _group_rows(self, relative: str, number: int) -> list[dict[str, object]]:
        import pyarrow.parquet as pq

        path = self._file(relative, "normalized")
        cached = self._group_cache.get((relative, number))
        if cached is not None:
            return cached
        parquet = pq.ParquetFile(path)
        if parquet.schema_arrow != _parquet_schema():
            raise RecordingError("incompatible parquet schema")
        if not 0 <= number < parquet.metadata.num_row_groups:
            raise RecordingError("row group outside normalized file")
        group = parquet.metadata.row_group(number)
        if (
            not 1 <= group.num_rows <= self.manifest.limits.parquet_batch_count
            or group.total_byte_size
            > _parquet_group_bound(self.manifest.limits, group.num_rows)
        ):
            raise RecordingError("oversized parquet row group")
        rows: list[dict[str, object]] = parquet.read_row_group(number).to_pylist()
        if len(rows) != group.num_rows:
            raise RecordingError("parquet row group count mismatch")
        size = sys.getsizeof(rows) + sum(
            sys.getsizeof(row)
            + sum(sys.getsizeof(key) + _size(value) for key, value in row.items())
            for row in rows
        )
        self._group_cache.put((relative, number), rows, size)
        return rows

    def _batch(self, row) -> RecordedBatch:
        (
            delivery,
            stream,
            ordinal,
            first,
            last,
            relative,
            number,
            offset,
            count,
            wall,
            mono,
        ) = row
        if (
            any(
                type(value) is not int
                for value in (delivery, first, last, number, offset, count)
            )
            or delivery <= 0
            or not isinstance(ordinal, str)
            or str(int(ordinal)) != ordinal
        ):
            raise RecordingError("invalid batch index identity")
        cached = self._batch_cache.get((relative, delivery))
        if cached is not None:
            self._file(relative, "normalized")
            event = cached.events[0]
            if (
                cached.delivery_index != delivery
                or event.stream_id != stream
                or str(event.ingest_ordinal) != ordinal
                or first != 0
                or last != len(cached.events) - 1
                or count != len(cached.events)
                or str(event.receive_wall_ns) != wall
                or str(event.receive_mono_ns) != mono
            ):
                raise RecordingError("cached batch index mismatch")
            return cached
        # New decoded evidence after verify() must not seed a later reusable
        # navigation just because the files again have their original hashes.
        self._unverified_rows = True
        try:
            rows = self._group_rows(relative, number)
            if not 0 <= offset < len(rows):
                raise RecordingError("row offset outside normalized group")
            stored = rows[offset]
            payload = stored["payload"]
            if (
                not isinstance(payload, bytes)
                or len(payload) > self.manifest.limits.max_row_bytes
            ):
                raise RecordingError("oversized normalized payload")
            events = wire.loads(
                payload,
                tuple[EventEnvelope, ...],
                max_bytes=self.manifest.limits.max_row_bytes,
            )
        except (ValueError, TypeError, IndexError, OSError) as exc:
            raise RecordingError("corrupt normalized batch") from exc
        if (
            not events
            or len(events) != count
            or stored["event_count"] != count
            or stored["delivery_index"] != delivery
            or stored["stream_id"] != stream
            or stored["ingest_ordinal"] != ordinal
            or stored["receive_wall_ns"] != wall
            or stored["receive_mono_ns"] != mono
            or first != 0
            or last != count - 1
            or stored["instrument_id"] != str(events[0].key.instrument_id)
            or stored["venue"] != events[0].key.venue
            or stored["segment_id"] != str(events[0].segment_id)
            or stored["source_mode"] != events[0].source_mode
            or stored["payload_kind"]
            != ",".join(sorted({type(e.payload).__name__ for e in events}))
        ):
            raise RecordingError("batch index mismatch")
        spec = self._specs.get(stream)
        for index, event in enumerate(events):
            if (
                spec is None
                or event.session_id != self.manifest.session_id
                or event.clock_id != self.manifest.clock_id
                or event.stream_id != stream
                or event.ingest_ordinal != int(ordinal)
                or event.event_index != index
                or event.receive_wall_ns != int(wall)
                or event.receive_mono_ns != int(mono)
                or event.key != spec.key
                or event.instrument_metadata_version != spec.instrument.metadata_version
            ):
                raise RecordingError("normalized metadata/provenance mismatch")
        batch = RecordedBatch(delivery, events)
        self._batch_cache.put((relative, delivery), batch, _size(batch))
        return batch

    def iter_batches(
        self, *, start_delivery: int = 1, stop_delivery: int | None = None
    ) -> Iterator[RecordedBatch]:
        if (
            start_delivery < 1
            or stop_delivery is not None
            and stop_delivery < start_delivery
        ):
            raise ValueError("invalid delivery range")
        rows = self._db.execute(
            _BATCH_SELECT
            + "WHERE delivery>=? AND (? IS NULL OR delivery<=?) ORDER BY delivery",
            (start_delivery, stop_delivery, stop_delivery),
        )
        for row in rows:
            yield self._batch(row)

    def _navigation_ready(self) -> bool:
        # A later verify(), connection swap or relaxed open is not the original
        # immutable, fully verified index. Large sources keep linear replay.
        return (
            self._verified
            and self._verified_index is not None
            and self._db is self._verified_index[0]
            and self.manifest is self._verified_index[1]
            and self.manifest.complete
            and len(self.manifest.files) <= 256
            and sum(item.size_bytes for item in self.manifest.files) <= 32 * 1024 * 1024
        )

    def _check_navigation_files(self, manifest_hash: str, *, before: bool) -> None:
        """Reacquire the complete verified evidence, not just warm batch keys."""
        marker = _capture_marker(self.path, self._active)
        if (
            not self._navigation_ready()
            or marker is None
            or not _capture_unchanged(self.path, marker, self._active)
            or not _capture_committed(marker, self._active)
            or _hash(_safe(self.path, "manifest.json")) != manifest_hash
        ):
            raise RecordingError("observer source authority changed")
        for item in self.manifest.files:
            path = self._file(item.path, item.kind)
            if (
                not path.is_file()
                or path.stat().st_size != item.size_bytes
                or _hash(path) != item.sha256
            ):
                raise RecordingError("observer source content changed: " + item.path)
        if before and self._unverified_rows:
            # Both levels matter: dropping only decoded batches can re-decode
            # the same substituted Parquet row. Never trust a cache key.
            self._batch_cache.clear()
            self._group_cache.clear()
        self._unverified_rows = False

    def _clock_witnesses(self, stop_delivery: int) -> tuple[RecordedBatch, ...] | None:
        if not self._verified or not self.manifest.complete:
            return None
        if (
            type(stop_delivery) is not int
            or not 0 < stop_delivery <= self.manifest.batch_count
        ):
            return None
        if stop_delivery > len(self._batch_cache.entries):
            return None
        first: RecordedBatch | None = None
        maximum: RecordedBatch | None = None
        last: RecordedBatch | None = None
        maximum_mono = -1
        checked: set[str] = set()
        count = 0
        for delivery, relative in self._db.execute(
            "SELECT delivery,path FROM batches WHERE delivery<=? ORDER BY delivery",
            (stop_delivery,),
        ):
            if delivery != count + 1:
                return None
            batch = self._batch_cache.get((relative, delivery))
            if batch is None or batch.delivery_index != delivery:
                return None
            if relative not in checked:
                self._file(relative, "normalized")
                checked.add(relative)
            count += 1
            if first is None:
                first = batch
            mono = batch.events[0].receive_mono_ns
            if mono > maximum_mono:
                maximum, maximum_mono = batch, mono
            last = batch
        if count != stop_delivery:
            return None
        # Verification proves contiguous deliveries and a single clock domain.
        witnesses: list[RecordedBatch] = []
        for batch in (first, maximum, last):
            if batch is not None and all(batch is not earlier for earlier in witnesses):
                witnesses.append(batch)
        return tuple(witnesses)

    def resolve_delivery(self, ordinal: int, event_index: int = 0) -> int:
        if ordinal < 0 or event_index < 0:
            raise ValueError("invalid seek position")
        # The requested event resolves to the END of its atomic source batch.
        row = self._db.execute(
            "SELECT delivery FROM batches WHERE ordinal=? AND first_event<=? AND last_event>=? "
            "ORDER BY delivery LIMIT 1",
            (str(ordinal), event_index, event_index),
        ).fetchone()
        if row is None:
            raise RecordingError("seek position is not a captured transaction")
        return row[0]

    def _checkpoint_aux(self, relative: str) -> bytes:
        path = self._file(relative, "checkpoint_aux")
        cached = self._aux_cache.get((relative, 0))
        if cached is not None:
            return cached
        state = wire.loads(
            self._read_gzip(path),
            bytes,
            max_bytes=self.manifest.limits.max_row_bytes,
        )
        expected = f"checkpoints/aux-{sha256(state).hexdigest()}.json.gz"
        if relative != expected:
            raise RecordingError("checkpoint auxiliary content identity mismatch")
        self._aux_cache.put((relative, 0), state, sys.getsizeof(state))
        return state

    def _checkpoint_rows(self, relative: str) -> tuple[bytes, ...]:
        path = self._file(relative, "checkpoint")
        cached = self._checkpoint_cache.get((relative, 0))
        if cached is not None:
            return cast(tuple[bytes, ...], cached)
        payload = self._read_gzip(path)
        if not payload.endswith(b"\n"):
            raise RecordingError("truncated checkpoint row group")
        limits = self.manifest.limits
        if self.manifest.schema_version >= 3:
            split_rows = payload.split(
                b"\n", maxsplit=limits.checkpoint_group_count + 1
            )
            if len(split_rows) > limits.checkpoint_group_count + 1:
                raise RecordingError("checkpoint row group count outside bounds")
            split_rows.pop()
            rows = tuple(split_rows)
        else:
            rows = tuple(payload.splitlines())
        if not 1 <= len(rows) <= limits.checkpoint_group_count:
            raise RecordingError("checkpoint row group count outside bounds")
        if len(rows) != self._file_map[relative].row_count:
            raise RecordingError("checkpoint row group count mismatch")
        if (
            self.manifest.schema_version >= 3
            and len(rows) > 1
            and len(payload) > min(limits.checkpoint_group_bytes, limits.max_row_bytes)
        ):
            raise RecordingError("oversized checkpoint row group")
        self._checkpoint_cache.put((relative, 0), rows, _size(rows))
        return rows

    def _checkpoint_value(
        self, relative: str, offset: int, *, reference_stream: str | None = None
    ) -> _DecodedCheckpoint | tuple[int, int, bytes]:
        if type(offset) is not int or offset < 0:
            raise RecordingError("checkpoint row offset outside group")
        if reference_stream is not None:
            cached = self._checkpoint_cache.get((reference_stream, -1))
            if (
                isinstance(cached, _DecodedCheckpoint)
                and cached.path == relative
                and cached.row_offset == offset
            ):
                self._file(relative, "checkpoint")
                return cached
        payloads = self._checkpoint_rows(relative)
        if offset >= len(payloads):
            raise RecordingError("checkpoint row offset outside group")
        payload = payloads[offset]
        value = wire.loads(
            payload,
            tuple[int, BookCheckpoint] | tuple[int, int, bytes]
            if self.manifest.schema_version >= 3
            else tuple[int, BookCheckpoint],
            max_bytes=self.manifest.limits.max_row_bytes,
        )
        if len(value) == 3:
            return cast(tuple[int, int, bytes], value)
        position, checkpoint = value
        decoded = _DecodedCheckpoint(
            position,
            checkpoint,
            sha256(payload).digest(),
            len(payload),
            relative,
            offset,
        )
        if reference_stream is not None:
            self._checkpoint_cache.put((reference_stream, -1), decoded, _size(decoded))
        return decoded

    def _checkpoint_metadata(
        self, value: _DecodedCheckpoint, delivery: int, stream: str
    ) -> None:
        checkpoint = value.checkpoint
        spec = (
            None
            if checkpoint.stream_id is None
            else self._specs.get(checkpoint.stream_id)
        )
        if (
            value.delivery_index != delivery
            or checkpoint.stream_id != stream
            or spec is None
            or checkpoint.session_id != self.manifest.session_id
            or checkpoint.metadata_version != spec.instrument.metadata_version
        ):
            raise RecordingError("checkpoint index/metadata mismatch")

    def _checkpoint_records(
        self, before_delivery: int | None
    ) -> Iterator[tuple[RecordedCheckpoint, str, str]]:
        # Descending aliases often share a very old anchor. Retain only one
        # proven batch-free interval per stream rather than rescan its prefix.
        proven: dict[str, tuple[int, int]] = {}
        rows = self._db.execute(
            "SELECT delivery,stream,path,row_offset,aux_path FROM checkpoints WHERE (? IS NULL OR delivery<=?) "
            "ORDER BY delivery DESC,stream",
            (before_delivery, before_delivery),
        )
        for delivery, stream, relative, offset, auxiliary_path in rows:
            try:
                if self.manifest.schema_version >= 3 and (
                    type(delivery) is not int
                    or not 0 <= delivery <= self.manifest.batch_count
                ):
                    raise RecordingError("checkpoint delivery outside capture")
                value = self._checkpoint_value(relative, offset)
                if isinstance(value, _DecodedCheckpoint):
                    self._checkpoint_metadata(value, delivery, stream)
                else:
                    position, origin, digest = value
                    if (
                        position != delivery
                        or not 0 <= origin < delivery
                        or len(digest) != 32
                    ):
                        raise RecordingError("invalid checkpoint reference")
                    anchor = self._db.execute(
                        "SELECT path,row_offset,aux_path FROM checkpoints "
                        "WHERE delivery=? AND stream=?",
                        (origin, stream),
                    ).fetchone()
                    if anchor is None:
                        raise RecordingError("missing checkpoint reference anchor")
                    value = self._checkpoint_value(
                        anchor[0], anchor[1], reference_stream=stream
                    )
                    if not isinstance(value, _DecodedCheckpoint):
                        raise RecordingError("checkpoint reference chain")
                    self._checkpoint_metadata(value, origin, stream)
                    if value.digest != digest:
                        raise RecordingError("checkpoint reference digest mismatch")
                    interval = proven.get(stream)
                    if interval is None or not (
                        interval[0] <= origin < delivery <= interval[1]
                    ):
                        upper = delivery
                        if (
                            interval is not None
                            and interval[0] <= delivery <= interval[1]
                        ):
                            upper = interval[0]
                        if (
                            self._db.execute(
                                "SELECT 1 FROM batches WHERE delivery>? AND delivery<=? "
                                "AND stream=? LIMIT 1",
                                (origin, upper, stream),
                            ).fetchone()
                            is not None
                        ):
                            raise RecordingError(
                                "checkpoint reference crosses stream batch"
                            )
                        proven[stream] = (
                            origin,
                            interval[1]
                            if interval is not None
                            and interval[0] <= delivery <= interval[1]
                            else delivery,
                        )
                    if (
                        value.payload_bytes + 1 + len(str(delivery)) - len(str(origin))
                        > self.manifest.limits.max_row_bytes
                    ):
                        raise RecordingError("oversized checkpoint")
                    self._file(anchor[2], "checkpoint_aux")
                state = self._checkpoint_aux(auxiliary_path)
            except (ValueError, TypeError) as exc:
                raise RecordingError("invalid checkpoint") from exc
            yield (
                RecordedCheckpoint(delivery, value.checkpoint, state),
                relative,
                auxiliary_path,
            )

    def iter_checkpoints(
        self, *, before_delivery: int | None = None
    ) -> Iterator[RecordedCheckpoint]:
        for record, _, _ in self._checkpoint_records(before_delivery):
            yield record

    def _check_checkpoint_prefix(self, records: tuple[RecordedCheckpoint, ...]) -> bool:
        for record in records:
            checkpoint = record.checkpoint
            if (
                record.delivery_index <= 0
                or checkpoint.stream_id not in self._specs
                or checkpoint.ordinal is None
                or checkpoint.event_index is None
                or not 0 <= checkpoint.event_index <= 2**63 - 1
                or self._db.execute(
                    "SELECT 1 FROM batches WHERE ordinal=? AND delivery>0 "
                    "AND delivery<=? AND stream=? AND first_event<=? AND last_event>=? "
                    "LIMIT 1",
                    (
                        str(checkpoint.ordinal),
                        record.delivery_index,
                        checkpoint.stream_id,
                        checkpoint.event_index,
                        checkpoint.event_index,
                    ),
                ).fetchone()
                is None
            ):
                raise ValueError("checkpoint position is not in its delivery prefix")
        return (
            bool(records)
            and self._db.execute(
                "SELECT 1 FROM metadata WHERE key=?",
                (f"explicit:{records[0].delivery_index}",),
            ).fetchone()
            is not None
        )

    def query_history(
        self,
        *,
        stream_id: str | None = None,
        start_ordinal: int | None = None,
        end_ordinal: int | None = None,
        limit: int = 1000,
    ) -> tuple[EventEnvelope, ...]:
        import duckdb

        if (
            not isinstance(limit, int)
            or not 1 <= limit <= self.manifest.limits.max_query_rows
        ):
            raise ValueError("query row limit outside bounds")
        if any(v is not None and v < 0 for v in (start_ordinal, end_ordinal)):
            raise ValueError("negative history ordinal")
        paths = [
            str(self._file(f.path, "normalized"))
            for f in self.manifest.files
            if f.kind == "normalized"
            and (stream_id is None or f.stream_id == stream_id)
            and (
                start_ordinal is None
                or f.last_ordinal is not None
                and f.last_ordinal >= start_ordinal
            )
            and (
                end_ordinal is None
                or f.first_ordinal is not None
                and f.first_ordinal <= end_ordinal
            )
        ]
        if not paths:
            return ()
        db = duckdb.connect(
            config={
                "memory_limit": "128MB",
                "threads": "1",
                "enable_external_access": "true",
                "temp_directory": "",
            }
        )
        try:
            relation = db.read_parquet(paths)
            relation.create_view("capture")
            # Decimal strings are compared by length then lexically: no lossy cast
            # or int64 narrowing for arbitrary-sized source ordinals.
            clauses: list[str] = []
            parameters: list[int | str] = []
            for value, operator in ((start_ordinal, ">="), (end_ordinal, "<=")):
                if value is not None:
                    text = str(value)
                    clauses.append(
                        f"(length(ingest_ordinal) {operator[0]} ? OR "
                        f"(length(ingest_ordinal) = ? AND ingest_ordinal {operator} ?))"
                    )
                    parameters.extend((len(text), len(text), text))
            where = " WHERE " + " AND ".join(clauses) if clauses else ""
            cursor = db.execute(
                "SELECT delivery_index FROM capture"
                + where
                + " ORDER BY delivery_index LIMIT ?",
                [*parameters, limit],
            )
            deliveries = cursor.fetchall()
            result: list[EventEnvelope] = []
            for (delivery,) in deliveries:
                row = self._db.execute(
                    _BATCH_SELECT + "WHERE delivery=?",
                    (delivery,),
                ).fetchone()
                if row is None:
                    raise RecordingError("query/catalog mismatch")
                batch = self._batch(row)
                result.extend(batch.events[: limit - len(result)])
                if len(result) == limit:
                    break
            return tuple(result)
        finally:
            db.close()

    def verify(self) -> None:
        self._verified = False
        self._verified_index = None
        manifest = self.manifest
        self._raw_cache.clear()
        self._group_cache.clear()
        self._aux_cache.clear()
        self._batch_cache.clear()
        self._checkpoint_cache.clear()
        self._file_paths.clear()
        if (
            len(self._file_map) != len(manifest.files)
            or len(manifest.files) > manifest.limits.max_files
        ):
            raise RecordingError("duplicate/excessive manifest files")
        if [f.path for f in manifest.files if f.kind == "catalog"] != [
            "index.sqlite3"
        ] or any(
            f.kind
            not in ("catalog", "raw", "normalized", "checkpoint", "checkpoint_aux")
            for f in manifest.files
        ):
            raise RecordingError("invalid catalog/file kinds")
        try:
            from .projection import adapter_for_stream

            _pairs(manifest.config)
            if len(manifest.streams) > manifest.limits.max_streams:
                raise RecordingError("manifest stream capacity exceeded")
            for spec in manifest.streams:
                adapter_for_stream(spec)
            if self._db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RecordingError("catalog integrity check failed")
            # Do not trust declared SQL constraints: a rewritten catalog can
            # retain the rows and hashes while dropping its unique indexes.
            # Contiguous deliveries below already prove batch uniqueness, and
            # each normalized physical row must match that unique delivery.
            # Raw ordinals are global; checkpoint logical and physical identities
            # need independent checks because references can share book state.
            for table, columns in (
                ("metadata", "key"),
                ("files", "path"),
                ("raw", "ordinal"),
                ("checkpoints", "delivery,stream"),
                ("checkpoints", "path,row_offset"),
            ):
                if (
                    self._db.execute(
                        f"SELECT 1 FROM {table} GROUP BY {columns} HAVING count(*)>1 LIMIT 1"
                    ).fetchone()
                    is not None
                ):
                    raise RecordingError("duplicate catalog identity")
            for key, value in (
                ("session_id", manifest.session_id),
                ("clock_id", manifest.clock_id),
            ):
                if self._db.execute(
                    "SELECT value FROM metadata WHERE key=?", (key,)
                ).fetchone() != (value,):
                    raise RecordingError("catalog provenance mismatch")
            for item in manifest.files:
                path = _safe(self.path, item.path)
                if (
                    not path.is_file()
                    or path.stat().st_size != item.size_bytes
                    or _hash(path) != item.sha256
                ):
                    raise RecordingError(
                        "capture file hash/size mismatch: " + item.path
                    )
                if item.kind != "catalog":
                    row = self._db.execute(
                        "SELECT metadata FROM files WHERE path=?", (item.path,)
                    ).fetchone()
                    if row != (_json(_encode(item)),):
                        raise RecordingError("catalog file metadata mismatch")
                if item.kind == "normalized":
                    import pyarrow.parquet as pq

                    metadata = pq.ParquetFile(path).metadata
                    if (
                        metadata.num_rows != item.row_count
                        or metadata.num_row_groups
                        != (item.row_count + manifest.limits.parquet_batch_count - 1)
                        // manifest.limits.parquet_batch_count
                    ):
                        raise RecordingError("parquet row count mismatch")
            if (
                self._db.execute("SELECT count(*) FROM files").fetchone()[0]
                != len(manifest.files) - 1
            ):
                raise RecordingError("catalog file count mismatch")
            raw_count = batch_count = event_count = checkpoint_count = 0
            stats: dict[str, _FileStats] = {}
            raw_ends: dict[str, int] = {}

            def add(
                relative: str, ordinal: int | None, delivery: int | None = None
            ) -> None:
                stats.setdefault(relative, _FileStats()).add(ordinal, delivery)

            for stream, ordinal, relative, offset, length in self._db.execute(
                "SELECT stream,ordinal,path,offset,length FROM raw ORDER BY path,offset"
            ):
                if not isinstance(ordinal, str) or str(int(ordinal)) != ordinal:
                    raise RecordingError("invalid raw ordinal identity")
                self.raw_frame(stream, int(ordinal))
                if (
                    offset != raw_ends.get(relative, 0)
                    or offset + length > self._file_map[relative].size_bytes
                ):
                    raise RecordingError("raw offset gap/overlap/outside file")
                raw_ends[relative] = offset + length
                add(relative, int(ordinal))
                raw_count += 1
            if any(
                end != self._file_map[path].size_bytes for path, end in raw_ends.items()
            ):
                raise RecordingError("unindexed raw bytes")
            gaps = []
            for row in self._db.execute(_BATCH_SELECT + "ORDER BY delivery"):
                batch = self._batch(row)
                batch_count += 1
                if batch.delivery_index != batch_count:
                    raise RecordingError("missing delivery transaction")
                event_count += len(batch.events)
                add(row[5], int(row[2]), batch.delivery_index)
                first = batch.events[0]
                frame = self.raw_frame(first.stream_id, first.ingest_ordinal)
                for event in batch.events:
                    if isinstance(event.payload, Gap):
                        gaps.append(event)
                    if frame is None:
                        if not is_local_control(event):
                            raise RecordingError("missing required raw evidence")
                        continue
                    if is_local_control(event):
                        raise RecordingError("local origin conflicts with indexed raw")
                    if event.raw_ref != frame.ref():
                        raise RecordingError("missing/mismatched raw event reference")
                    if (
                        frame.connection_id,
                        frame.connection_epoch,
                        frame.receive_wall_ns,
                        frame.receive_mono_ns,
                    ) != (
                        event.connection_id,
                        event.connection_epoch,
                        event.receive_wall_ns,
                        event.receive_mono_ns,
                    ):
                        raise RecordingError(
                            "raw/normalized receive provenance mismatch"
                        )
            for record, relative, auxiliary_path in self._checkpoint_records(None):
                if record.delivery_index > batch_count:
                    raise RecordingError("checkpoint beyond normalized history")
                add(relative, record.checkpoint.ordinal, record.delivery_index)
                if auxiliary_path not in stats:
                    add(auxiliary_path, None)
                checkpoint_count += 1
            for item in manifest.files:
                if item.kind != "catalog" and stats.get(item.path) != _FileStats(
                    item.row_count,
                    item.first_ordinal,
                    item.last_ordinal,
                    item.first_delivery,
                    item.last_delivery,
                ):
                    raise RecordingError("capture file count/range mismatch")
            if (raw_count, event_count, batch_count, checkpoint_count) != (
                manifest.raw_count,
                manifest.event_count,
                manifest.batch_count,
                manifest.checkpoint_count,
            ):
                raise RecordingError("manifest count mismatch")
            if tuple(gaps) != manifest.gaps:
                raise RecordingError("manifest gap evidence mismatch")
            if manifest.complete and (
                manifest.incomplete_reasons
                or any(
                    isinstance(g.payload, Gap) and g.payload.capture_lost for g in gaps
                )
            ):
                raise RecordingError("contradictory completeness metadata")
        except (
            OSError,
            sqlite3.Error,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
        ) as exc:
            raise RecordingError("capture verification failed") from exc
        self._verified = True
