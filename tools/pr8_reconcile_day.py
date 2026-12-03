#!/usr/bin/env python3
"""Offline reconciliation; network requires a new, independently issued one-use grant."""

from __future__ import annotations

import argparse
from collections.abc import Buffer, Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import date
import hashlib
import http.client
import json
import os
import platform
import re
import signal
import ssl
import stat
import sys
import threading
import time
from io import BytesIO
from pathlib import Path

import pyarrow

from src.market_intelligence.archive import ArchiveSpec, convert
from src.market_intelligence.reconcile import (
    InvalidStructure,
    LEGS,
    PRODUCTS,
    MAX_PARQUET_BYTES,
    reconcile_day,
)

MAX_CHECKSUM = 4096
MAX_ZIP = 256 * 1024 * 1024
MAX_EXPANDED = 4 * 1024 * 1024 * 1024
APPROVED_DAY = "2025-01-01"
APPROVED_HOST = "data.binance.vision"
APPROVED_ZIP_BYTES = 32 * 1024 * 1024
APPROVED_TOTAL_BYTES = 64 * 1024 * 1024
APPROVED_NETWORK_SECONDS = 600
RECEIPT_VERSION = "pr8-ram-day-v1"
GRANT_SCHEMA = "pr8-ram-day-grant-v1"
GRANT_PURPOSE = "private noncommercial RAM-only qualification"
MAX_GRANT_BYTES = 16384


def _approved_specs() -> tuple[ArchiveSpec, ...]:
    return tuple(
        ArchiveSpec(leg, product, APPROVED_DAY) for leg in LEGS for product in PRODUCTS
    )


def _route(spec: ArchiveSpec) -> str:
    namespace = "spot" if spec.leg == "spot" else "futures/um"
    product = "klines" if spec.product == "1m" else spec.product
    interval = "1m/" if spec.product == "1m" else ""
    return f"/data/{namespace}/daily/{product}/BTCUSDT/{interval}{spec.basename}"


class ApprovedRunError(RuntimeError):
    """A redacted receipt accompanies every attempted approved run failure."""

    def __init__(self, receipt: dict) -> None:
        super().__init__("approved RAM qualification failed; no retry authorized")
        self.receipt = receipt


def _identity(info: os.stat_result) -> tuple:
    return (
        info.st_dev,
        info.st_ino,
        info.st_uid,
        info.st_mode,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _private_directory(path: Path) -> int:
    """Open an existing canonical path component by component, never following links."""
    if (
        not path.is_absolute()
        or ".." in path.parts
        or len(str(path)) > 4096
        or len(path.parts) > 64
    ):
        raise InvalidStructure(
            "grant directory must be a bounded canonical absolute path"
        )
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in path.parts[1:]:
            child = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd
            )
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise InvalidStructure(
                "grant directory must be existing, private and owner controlled"
            )
        return fd
    except BaseException:
        os.close(fd)
        raise


class _RamAuthority:
    def __init__(self, path, directory, identity, sha256, grant):
        self.path, self.directory, self.identity = path, directory, identity
        self.sha256, self.grant = sha256, grant
        info = os.fstat(directory)
        self.directory_identity = (info.st_dev, info.st_ino)
        self.seen_ns = time.time_ns()
        self.deadline = time.monotonic() + grant["max_seconds"]
        self.intent = f"ram-day-{grant['id']}.intent.json"
        self.intent_identity = None

    def check(self):
        fd = _private_directory(self.path.parent)
        try:
            info = os.fstat(fd)
            if (info.st_dev, info.st_ino) != self.directory_identity:
                raise InvalidStructure("grant directory replaced")
            info = os.stat(self.path.name, dir_fd=fd, follow_symlinks=False)
            if _identity(info) != self.identity:
                raise InvalidStructure("grant removed or changed")
            if self.intent_identity is not None:
                info = os.stat(self.intent, dir_fd=fd, follow_symlinks=False)
                if _identity(info) != self.intent_identity:
                    raise InvalidStructure("one-use intent removed or changed")
        finally:
            os.close(fd)
        now = time.time_ns()
        if now < self.seen_ns or now >= self.grant["expires_at_ns"]:
            raise InvalidStructure("grant expired or clock regressed")
        self.seen_ns = now
        if time.monotonic() >= self.deadline:
            raise TimeoutError("grant run deadline exhausted")


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise InvalidStructure("duplicate grant field")
    return result


@contextmanager
def _consume_grant(grant_file: str | Path) -> Iterator[_RamAuthority]:
    raw_path = str(grant_file)
    path = Path(raw_path)
    if (
        raw_path != str(path)
        or path.anchor != "/"
        or path.name in ("", ".", "..")
        or len(raw_path) > 4096
        or len(path.parts) > 64
    ):
        raise InvalidStructure("grant path must be canonical")
    directory = _private_directory(path.parent)
    try:
        fd = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            identity = _identity(info)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or info.st_nlink != 1
                or not 0 < info.st_size <= MAX_GRANT_BYTES
            ):
                raise InvalidStructure(
                    "grant must be a bounded private owner-controlled regular file"
                )
            raw = stream.read(MAX_GRANT_BYTES + 1)
            if (
                len(raw) != info.st_size
                or _identity(os.fstat(stream.fileno())) != identity
            ):
                raise InvalidStructure("grant changed during read")
        grant = json.loads(raw, object_pairs_hook=_unique_fields)
        scope = {
            "schema": GRANT_SCHEMA,
            "purpose": GRANT_PURPOSE,
            "host": APPROVED_HOST,
            "symbol": "BTCUSDT",
            "start_date": APPROVED_DAY,
            "end_date": "2025-01-02",
            "intent_directory": str(path.parent),
            "routes": sorted(
                _route(spec) + suffix
                for spec in _approved_specs()
                for suffix in ("", ".CHECKSUM")
            ),
        }
        fields = {
            "id",
            "issued_at_ns",
            "expires_at_ns",
            "max_requests",
            "max_bytes",
            "max_seconds",
        }
        if (
            not isinstance(grant, dict)
            or set(grant) != set(scope) | fields
            or any(grant[key] != value for key, value in scope.items())
            or not isinstance(grant["id"], str)
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", grant["id"]) is None
        ):
            raise InvalidStructure(
                "grant must authorize exactly the fixed RAM-only scope"
            )
        for key, maximum in (
            ("issued_at_ns", 9223372036854775807),
            ("expires_at_ns", 9223372036854775807),
            ("max_requests", 12),
            ("max_bytes", APPROVED_TOTAL_BYTES),
            ("max_seconds", APPROVED_NETWORK_SECONDS),
        ):
            if type(grant[key]) is not int or not 0 < grant[key] <= maximum:
                raise InvalidStructure("grant exceeds fixed run limits")
        now = time.time_ns()
        if (
            not grant["issued_at_ns"] <= now < grant["expires_at_ns"]
            or grant["max_requests"] != 12
        ):
            raise InvalidStructure(
                "grant expired, not yet issued or insufficient for twelve objects"
            )
        authority = _RamAuthority(
            path, directory, identity, hashlib.sha256(raw).hexdigest(), grant
        )
        authority.check()
        # Exclusive durable intent consumes even a crash/failure before the first GET.
        try:
            fd = os.open(
                authority.intent,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=directory,
            )
        except FileExistsError:
            raise InvalidStructure("one-use grant already attempted") from None
        with os.fdopen(fd, "wb") as stream:
            stream.write(
                json.dumps(
                    {
                        "schema": "pr8-ram-day-intent-v1",
                        "grant_id": grant["id"],
                        "grant_sha256": authority.sha256,
                        "expires_at_ns": grant["expires_at_ns"],
                        "purpose": grant["purpose"],
                        "attempted_at_ns": now,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("ascii")
            )
            stream.flush()
            os.fsync(stream.fileno())
            authority.intent_identity = _identity(os.fstat(stream.fileno()))
        os.fsync(directory)
        authority.check()
        yield authority
    finally:
        os.close(directory)


def approved_ram_day(
    *, grant_file: str | Path | None = None, approved: bool = False
) -> dict:
    """Require fresh operator authority; the commissioning grant is already consumed."""
    if approved is not True or grant_file is None:
        raise InvalidStructure(
            "fixed-day flag and independently issued grant file are both required"
        )
    with _consume_grant(grant_file) as authority:
        return _ram_day(_get, authority)


@contextmanager
def _network_deadline(seconds: float = APPROVED_NETWORK_SECONDS) -> Iterator[float]:
    # Socket timeouts alone do not bound DNS, TLS or a slow trickling response.
    # This operator command is deliberately main-thread/POSIX only.
    if threading.current_thread() is not threading.main_thread():
        raise InvalidStructure("approved network mode requires the main thread")
    if signal.getitimer(signal.ITIMER_REAL) != (0.0, 0.0):
        raise InvalidStructure("an existing process alarm prevents approved mode")
    previous = signal.getsignal(signal.SIGALRM)

    def expired(signum: int, frame: object) -> None:
        raise TimeoutError("absolute network deadline exhausted")

    deadline = time.monotonic() + seconds
    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield deadline
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("absolute network deadline exhausted")
    return remaining


def _get(
    route: str,
    limit: int,
    deadline: float,
    receipt: dict,
    object_receipt: dict,
    *,
    check: Callable[[], None] = lambda: None,
    max_bytes: int | None = None,
) -> BytesIO:
    """One direct HTTPS GET: no proxy, cookie jar, credentials, redirects or retry."""
    check()
    allowed = {
        _route(spec) + suffix
        for spec in _approved_specs()
        for suffix in ("", ".CHECKSUM")
    }
    if route not in allowed or receipt["requests"] >= 12:
        raise InvalidStructure("request outside fixed one-run authorization")
    available = (
        min(
            APPROVED_TOTAL_BYTES,
            max_bytes if max_bytes is not None else APPROVED_TOTAL_BYTES,
        )
        - receipt["network_bytes"]
    )
    limit = min(limit, available)
    if limit <= 0:
        raise InvalidStructure("whole-run network byte cap exhausted")
    started = time.monotonic()
    output = BytesIO()
    connection = http.client.HTTPSConnection(
        APPROVED_HOST,
        timeout=_remaining(deadline),
        context=ssl.create_default_context(),
    )
    try:
        check()
        receipt["requests"] += 1
        connection.request(
            "GET",
            route,
            headers={
                "Accept-Encoding": "identity",
                "Connection": "close",
                "User-Agent": "pr8-private-noncommercial-qualification/1",
            },
        )
        with connection.getresponse() as response:
            check()
            object_receipt["http_status"] = response.status
            if response.status != 200:
                raise InvalidStructure("public object unavailable; stop without retry")
            length_text = response.getheader("Content-Length")
            if (
                response.getheader("Transfer-Encoding") is not None
                or response.getheader("Content-Encoding") not in (None, "identity")
                or length_text is None
                or re.fullmatch(r"[0-9]+", length_text) is None
            ):
                raise InvalidStructure("unbounded or encoded HTTP object")
            length = int(length_text)
            object_receipt["declared_bytes"] = length
            if length <= 0 or length > limit:
                raise InvalidStructure("object or whole-run network byte cap exceeded")
            while output.tell() < length:
                check()
                remaining = _remaining(deadline)
                if connection.sock is not None:
                    connection.sock.settimeout(remaining)
                block = response.read(min(64 * 1024, length - output.tell()))
                receipt["network_bytes"] += len(block)
                object_receipt["received_bytes"] += len(block)
                check()
                _remaining(deadline)
                if not block:
                    raise InvalidStructure("truncated HTTP object")
                output.write(block)
            output.seek(0)
            return output
    except BaseException:
        output.close()
        raise
    finally:
        connection.close()
        object_receipt["elapsed_seconds"] = time.monotonic() - started


class _ParquetBuffer(BytesIO):
    """Enforce the cumulative in-RAM canonical budget while Arrow is writing."""

    def __init__(self, available: int) -> None:
        super().__init__()
        self.available = available

    def write(self, data: Buffer) -> int:
        if self.tell() + memoryview(data).nbytes > self.available:
            raise InvalidStructure("six-product Parquet memory budget exceeded")
        return super().write(data)


def _ram_day(fetch: Callable, authority: _RamAuthority | None = None) -> dict:
    """RAM codec/reconciliation machinery with an explicitly supplied transport."""
    check = authority.check if authority is not None else lambda: None
    max_bytes = (
        authority.grant["max_bytes"] if authority is not None else APPROVED_TOTAL_BYTES
    )
    started = time.monotonic()
    receipt: dict = {
        "status": "failed",
        "receipt_version": RECEIPT_VERSION,
        "day_utc": APPROVED_DAY,
        "symbol": "BTCUSDT",
        "purpose": "private noncommercial qualification only",
        "rights": "Binance Vision dataset terms; no raw/event-level publication or commercial grant",
        "funds": "public unauthenticated objects only; no paid access or trading",
        "storage": "RAM only; no files, spill, persistent Arrow cache or catalog",
        "clock": "historical exchange-event time only; no arrival or historical knowledge evidence",
        "versions": {
            "python": platform.python_version(),
            "pyarrow": pyarrow.__version__,
            "reconciliation": "ordered-batch-merge-v1",
        },
        "limits": {
            "requests": 12,
            "network_bytes": APPROVED_TOTAL_BYTES,
            "zip_bytes": APPROVED_ZIP_BYTES,
            "sidecar_bytes": MAX_CHECKSUM,
            "absolute_network_seconds": APPROVED_NETWORK_SECONDS,
        },
        "requests": 0,
        "network_bytes": 0,
        "objects": [],
    }
    if authority is not None:
        receipt["authorization"] = {
            "grant_id": authority.grant["id"],
            "grant_sha256": authority.sha256,
            "expires_at_ns": authority.grant["expires_at_ns"],
        }
        receipt["storage"] = (
            "market data in RAM only; non-event one-use authorization intent retained"
        )
        receipt["limits"]["network_bytes"] = max_bytes
        receipt["limits"]["absolute_run_seconds"] = authority.grant["max_seconds"]
    try:
        with ExitStack() as stack:
            check()
            seconds = (
                min(
                    authority.deadline - time.monotonic(),
                    (authority.grant["expires_at_ns"] - time.time_ns()) / 1_000_000_000,
                )
                if authority is not None
                else APPROVED_NETWORK_SECONDS
            )
            if seconds <= 0:
                raise InvalidStructure("grant expired before execution")
            deadline = stack.enter_context(_network_deadline(seconds))
            inputs: dict[tuple[str, str], tuple[BytesIO, bytes]] = {}
            objects: dict[tuple[str, str], dict] = {}
            network_start = time.monotonic()
            for spec in _approved_specs():
                item = {"leg": spec.leg, "product": spec.product, "objects": []}
                receipt["objects"].append(item)
                objects[spec.leg, spec.product] = item
                buffers: list[BytesIO] = []
                for suffix, cap in (
                    ("", APPROVED_ZIP_BYTES),
                    (".CHECKSUM", MAX_CHECKSUM),
                ):
                    request_receipt = {
                        "kind": "sidecar" if suffix else "zip",
                        "http_status": None,
                        "received_bytes": 0,
                    }
                    item["objects"].append(request_receipt)
                    buffers.append(
                        stack.enter_context(
                            fetch(
                                _route(spec) + suffix,
                                cap,
                                deadline,
                                receipt,
                                request_receipt,
                                check=check,
                                max_bytes=max_bytes,
                            )
                        )
                    )
                inputs[spec.leg, spec.product] = (buffers[0], buffers[1].getvalue())
                buffers[1].close()
            receipt["network_seconds"] = time.monotonic() - network_start
            parquet: dict[tuple[str, str], Path | BytesIO] = {}
            total = 0
            for spec in _approved_specs():
                check()
                key = spec.leg, spec.product
                archive, checksum = inputs.pop(key)
                destination = stack.enter_context(
                    _ParquetBuffer(MAX_PARQUET_BYTES - total)
                )
                conversion_start = time.monotonic()
                meta = convert(
                    spec,
                    archive,
                    checksum,
                    destination,
                    max_rows=20_000_000,
                    max_decoded_bytes=MAX_EXPANDED,
                    max_archive_bytes=APPROVED_ZIP_BYTES,
                )
                check()
                archive.close()
                total += destination.getbuffer().nbytes
                parquet[key] = destination
                objects[key]["conversion_seconds"] = time.monotonic() - conversion_start
                objects[key]["validation"] = {
                    field: meta[field]
                    for field in (
                        "schema_version",
                        "source_sha256",
                        "checksum_sha256",
                        "logical_sha256",
                        "parquet_sha256",
                        "proof_sha256",
                        "readback_sha256",
                        "rows",
                        "source_bytes",
                        "parquet_bytes",
                        "decoded_bytes",
                        "crc_verified",
                        "full_readback",
                    )
                }
            merge_start = time.monotonic()
            check()
            comparison = reconcile_day(APPROVED_DAY, parquet)
            check()
            receipt["reconciliation_seconds"] = time.monotonic() - merge_start
            # No record, event ID, per-minute series, source tokens or local path.
            receipt["legs"] = {
                leg: {
                    key: value
                    for key, value in report.items()
                    if key not in ("aggregate_id_span", "raw_id_span")
                }
                for leg, report in comparison["legs"].items()
            }
            receipt["paired"] = comparison["paired"]
            um = receipt["legs"]["um"]
            receipt["um_discriminator"] = {
                "basis": "actual selected raw members, never constituent ID width",
                "economic_coverage": um["economic_coverage"],
                "count_differs_from_id_span": um["groups_count_different_from_id_span"],
                "native_minute_mismatches": um["raw_native_time_vs_bars"][
                    "different_economic_bins"
                ],
                "retimed_minute_mismatches": um[
                    "assigned_on_aggregate_time_vs_aggregates"
                ]["different_economic_bins"],
                "aggregate_minute_mismatches": um["aggregate_vs_bars"][
                    "different_economic_bins"
                ],
            }
            receipt["status"] = "completed"
            receipt["elapsed_seconds"] = time.monotonic() - started
            return receipt
    except Exception as exc:
        receipt["error_type"] = type(exc).__name__
        receipt["elapsed_seconds"] = time.monotonic() - started
        receipt["claim_scope"] = (
            "no comparison qualified; authorization consumed; no retry"
        )
        raise ApprovedRunError(receipt) from None


def _input(root: Path, spec: ArchiveSpec) -> tuple[Path, bytes]:
    name = f"BTCUSDT-{spec.product}-{spec.period}.zip"
    path = root / spec.leg / name
    sidecar = path.with_name(name + ".CHECKSUM")
    if (
        path.is_symlink()
        or sidecar.is_symlink()
        or not path.is_file()
        or not sidecar.is_file()
    ):
        raise InvalidStructure(
            "required named local ZIP/sidecar absent or symbolic link"
        )
    if path.stat().st_size > MAX_ZIP or sidecar.stat().st_size > MAX_CHECKSUM:
        raise InvalidStructure("source ZIP or sidecar exceeds offline bound")
    checksum = sidecar.read_bytes()
    match = re.fullmatch(rb"([0-9a-fA-F]{64})[ \t]+\*?([A-Za-z0-9_.-]+)\s*", checksum)
    if match is None or match[2].decode("ascii") != name:
        raise InvalidStructure("checksum record does not name the exact ZIP")
    return path, checksum


def reconcile_mirror(root: Path, day: str) -> dict:
    """Read six existing verified local archives and keep every output in RAM."""
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day) is None:
        raise InvalidStructure("expected canonical ISO UTC day")
    try:
        if date.fromisoformat(day).isoformat() != day:
            raise InvalidStructure("expected canonical ISO UTC day")
    except ValueError as exc:
        raise InvalidStructure("expected canonical ISO UTC day") from exc
    specs = {
        (leg, product): ArchiveSpec(leg, product, day)
        for leg in LEGS
        for product in PRODUCTS
    }
    # Cheap named-set preflight; convert owns hash/CRC and full canonical readback.
    inputs = {key: _input(root, spec) for key, spec in specs.items()}
    parquet: dict[tuple[str, str], Path | BytesIO] = {}
    metadata: dict[tuple[str, str], dict] = {}
    total = 0
    with ExitStack() as stack:
        for key, spec in specs.items():
            destination = stack.enter_context(_ParquetBuffer(MAX_PARQUET_BYTES - total))
            archive, checksum = inputs[key]
            metadata[key] = convert(
                spec,
                archive,
                checksum,
                destination,
                max_rows=20_000_000,
                max_decoded_bytes=MAX_EXPANDED,
                max_archive_bytes=MAX_ZIP,
            )
            total += destination.getbuffer().nbytes
            parquet[key] = destination
        return reconcile_day(day, parquet, metadata=metadata)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Offline reconciliation; a new independent grant is required for a fixed RAM-only day"
    )
    parser.add_argument(
        "mirror",
        type=Path,
        nargs="?",
        help="local mirror root containing spot/ and um/ named ZIPs and sidecars",
    )
    parser.add_argument("--day", help="UTC archive day YYYY-MM-DD; offline mode only")
    parser.add_argument(
        "--approved-ram-day",
        action="store_true",
        help="explicitly select the fixed day; does not grant rights or renew the consumed commissioning run",
    )
    parser.add_argument(
        "--grant-file", help="independently issued private one-use RAM-day grant"
    )
    args = parser.parse_args(argv)
    if args.approved_ram_day:
        if args.mirror is not None or args.day is not None:
            parser.error("--approved-ram-day accepts no mirror or day override")
        if args.grant_file is None:
            parser.error(
                "--approved-ram-day also requires an independently issued --grant-file"
            )
    elif args.grant_file is not None:
        parser.error("--grant-file requires the explicit --approved-ram-day flag")
    elif args.mirror is None or args.day is None:
        parser.error(
            "offline mode requires mirror and --day; network is never implicit"
        )
    try:
        result = (
            approved_ram_day(grant_file=args.grant_file, approved=True)
            if args.approved_ram_day
            else reconcile_mirror(args.mirror, args.day)
        )
    except ApprovedRunError as exc:
        print(json.dumps(exc.receipt, sort_keys=True, separators=(",", ":")))
        return 2
    except Exception as exc:
        # Source paths, raw data, and sidecar contents never enter error reports.
        result = {
            "status": "invalid_structure"
            if isinstance(exc, (InvalidStructure, ValueError))
            else "failed",
            "error_type": type(exc).__name__,
            "day_utc": APPROVED_DAY if args.approved_ram_day else args.day,
            "claim_scope": "no comparison qualified; no retry or broader grant",
        }
        print(json.dumps(result, sort_keys=True, separators=(",", ":")))
        return 2
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
