"""Offline-default, single-invocation capture of the fixed public HLP parent only."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import aclosing, closing, contextmanager
from dataclasses import asdict
from datetime import date, timedelta
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time

import httpx

from . import evidence
from .acquisition import _private_path, _sync_dir, load_grant
from .catalog import Catalog
from .cohort import Mark
from .cohort_source import (
    MAX_CONTEXT_BYTES,
    MAX_RESPONSE_BYTES,
    decode_scoped_clearinghouse,
    import_asset_context,
)
from .policy import (
    HLP_ADDRESS,
    HLP_POPULATION,
    HYPERLIQUID_HLP,
    PermissionDenied,
    PermissionExpired,
    Policy,
    ResourceLimit,
    admit_space,
)

_URL = "https://api.hyperliquid.xyz/info"
_STATE = {"type": "clearinghouseState", "user": HLP_ADDRESS, "dex": ""}
_CONTEXT = {"type": "metaAndAssetCtxs", "dex": ""}
_LEDGER = ".hlp-capture.sqlite"


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def plan():
    """Literal plan only: no authorization, filesystem mutation, or source contact."""
    return {
        "status": "plan",
        "network": False,
        "population": "hlp-parent/default-dex",
        "requests": [
            {"method": "POST", "url": _URL, "body": _STATE, "weight": 2},
            {"method": "POST", "url": _URL, "body": _CONTEXT, "weight": 20},
        ],
        "max_requests": 2,
        "max_response_bytes": 1 << 20,
    }


@contextmanager
def _ledger(root):
    fd = os.open(
        root / ".hlp-capture.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
    )
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ResourceLimit("another fixed protocol capture is active") from exc
        path = root / _LEDGER
        if path.is_symlink():
            raise PermissionDenied("capture ledger cannot be a symlink")
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA synchronous=FULL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS invocations (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, grant_id TEXT UNIQUE NOT NULL,
                    started_ns INTEGER NOT NULL, deadline_ns INTEGER NOT NULL,
                    requests INTEGER NOT NULL, reserved_bytes INTEGER NOT NULL,
                    weight INTEGER NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS requests (
                    invocation INTEGER NOT NULL, operation TEXT NOT NULL, minute INTEGER NOT NULL,
                    weight INTEGER NOT NULL, reserved_bytes INTEGER NOT NULL,
                    PRIMARY KEY(invocation,operation));
                CREATE INDEX IF NOT EXISTS request_minute ON requests(minute);
            """)
            with db:
                db.execute(
                    "UPDATE invocations SET status='interrupted' WHERE status='running'"
                )
            _sync_dir(root)
            yield db
    finally:
        os.close(fd)


class _Invocation:
    def __init__(self, catalog, grant_file, db, max_weight):
        self.catalog, self.grant_file, self.db = catalog, grant_file, db
        self.grant = load_grant(grant_file)
        self.max_weight = max_weight
        if type(max_weight) is not int or not 1 <= max_weight <= 22:
            raise ResourceLimit("fixed capture weight bound must be within 1..22")
        grant = self.grant
        root = catalog.root.resolve(strict=True)
        if (
            grant.source != HYPERLIQUID_HLP
            or grant.population != HLP_POPULATION
            or grant.destination_root.resolve(strict=True) != root
            or grant.operations != frozenset({"hlp_state", "hlp_context"})
            or grant.status != "granted"
        ):
            raise PermissionDenied(
                "only the fixed public parent/default DEX grant is accepted"
            )
        info = root.stat()
        self.root_identity = (info.st_dev, info.st_ino)
        self.root = root
        self.started = self.seen = time.time_ns()
        self.deadline = min(
            grant.expires_at_ns, self.started + grant.max_seconds * 10**9
        )
        self.monotonic_deadline = time.monotonic_ns() + self.deadline - self.started
        self.day = date(1970, 1, 1) + timedelta(days=self.started // 86_400_000_000_000)
        self.check()
        try:
            with db:
                cursor = db.execute(
                    "INSERT INTO invocations(grant_id,started_ns,deadline_ns,requests,"
                    "reserved_bytes,weight,status,detail) VALUES (?,?,?,0,0,0,'running','')",
                    (grant.id, self.started, self.deadline),
                )
                self.sequence = cursor.lastrowid
        except sqlite3.IntegrityError as exc:
            raise PermissionDenied(
                "grant invocation was already consumed; restart cannot refill it"
            ) from exc
        self.policy = Policy()
        self.policy.install(grant)
        self.receipts = {}

    def check(self):
        if load_grant(self.grant_file) != self.grant:
            raise PermissionDenied("capture grant changed or was withdrawn")
        info = self.root.stat()
        if (info.st_dev, info.st_ino) != self.root_identity:
            raise PermissionDenied("private capture destination changed")
        now = time.time_ns()
        if now < self.seen:
            raise ResourceLimit("capture wall clock regressed")
        self.seen = now
        today = date(1970, 1, 1) + timedelta(days=now // 86_400_000_000_000)
        if (
            today != self.day
            or not self.grant.start_date <= today < self.grant.end_date
            or now >= self.grant.expires_at_ns
        ):
            raise PermissionExpired(
                "capture grant expired or current UTC scope changed"
            )
        if now >= self.deadline or time.monotonic_ns() >= self.monotonic_deadline:
            raise ResourceLimit("capture invocation deadline exhausted")

    def charge(self, operation, cap, weight):
        self.check()
        minute = self.seen // 60_000_000_000
        with self.db:
            used = self.db.execute(
                "SELECT COALESCE(SUM(weight),0) FROM requests WHERE minute=?", (minute,)
            ).fetchone()[0]
            if used + weight > 360:
                raise ResourceLimit("durable fixed-source minute weight exhausted")
            cursor = self.db.execute(
                "UPDATE invocations SET requests=requests+1,reserved_bytes=reserved_bytes+?,weight=weight+? "
                "WHERE seq=? AND requests<? AND reserved_bytes+?<=? AND weight+?<=?",
                (
                    cap,
                    weight,
                    self.sequence,
                    min(2, self.grant.max_requests),
                    cap,
                    self.grant.max_bytes,
                    weight,
                    self.max_weight,
                ),
            )
            if cursor.rowcount != 1:
                raise ResourceLimit(
                    "durable capture request/byte/weight budget exhausted"
                )
            self.db.execute(
                "INSERT INTO requests VALUES (?,?,?,?,?)",
                (self.sequence, operation, minute, weight, cap),
            )

    async def fetch(self, operation, stage):
        ceiling, weight = (
            (MAX_RESPONSE_BYTES, 2)
            if operation == "hlp_state"
            else (MAX_CONTEXT_BYTES, 20)
        )
        cap = min(
            1 << 20,
            ceiling,
            self.grant.max_request_bytes,
            self.grant.max_partition_bytes,
            self.grant.max_staging_bytes,
        )
        self.charge(operation, cap, weight)
        receipt = {
            "operation": operation,
            "sent_ns": None,
            "received_ns": None,
            "sha256": None,
            "bytes": 0,
            "clock": "local_receipt",
            "http_status": None,
        }
        self.receipts[operation] = receipt
        body = bytearray()
        try:
            with self.policy.begin_hlp(
                self.grant.id,
                operation=operation,
                observation_date=self.day,
                destination=stage / operation,
                staging_bytes=cap,
                partition_bytes=cap,
            ) as permit:
                expected = _STATE if operation == "hlp_state" else _CONTEXT
                if (
                    permit.plan.url != _URL
                    or permit.plan.body is None
                    or json.loads(permit.plan.body) != expected
                ):
                    raise PermissionDenied("fixed protocol request scope drifted")
                receipt["sent_ns"] = time.time_ns()
                async with asyncio.timeout(
                    min(
                        permit.remaining_seconds(),
                        (self.monotonic_deadline - time.monotonic_ns()) / 1e9,
                    )
                ):
                    async with aclosing(permit.aiter_bytes()) as stream:
                        async for chunk in stream:
                            self.check()
                            body.extend(chunk)
                receipt["http_status"] = 200
            self.check()
            return bytes(body)
        except PermissionDenied as exc:
            prefix = "source returned HTTP "
            if str(exc).startswith(prefix):
                receipt["http_status"] = int(str(exc)[len(prefix) :].split(";", 1)[0])
            raise
        finally:
            receipt.update(
                received_ns=time.time_ns() if receipt["sent_ns"] is not None else None,
                sha256=hashlib.sha256(body).hexdigest(),
                bytes=len(body),
            )


def _rights(catalog, run):
    run.check()
    with catalog.pin(verify_all=False) as bundle:
        _, fact, scope = evidence._grant(
            catalog, bundle, run.grant.rights_reference, HYPERLIQUID_HLP, run.check
        )
        roster = scope.get("protocol_roster", [])
        matches = [item for item in roster if item.get("member_id") == "hlp-parent"]
        if len(matches) != 1:
            raise PermissionDenied(
                "independently installed fixed-parent role/instrument descriptor required"
            )
        descriptor = matches[0]
        if (
            descriptor.get("dexes") != [""]
            or descriptor.get("role") != "public_protocol_parent"
            or descriptor.get("request_scope_sha256")
            != hashlib.sha256(_json(_STATE).encode()).hexdigest()
            or not {"roster", "membership", "account", "mark"} <= set(scope["kinds"])
        ):
            raise PermissionDenied(
                "installed rights do not cover this literal parent poll"
            )
        return scope, descriptor, fact.sha256


def _records(run, descriptor, raw, observation, marks, failure, known):
    first = run.receipts["hlp_state"]
    sent = first["sent_ns"]
    received = first["received_ns"]
    account = {
        "member_id": "hlp-parent",
        "dex": "",
        "source_ns": observation.source_ns
        if observation and observation.status == "ok"
        else None,
        "sent_ns": sent,
        "received_ns": received,
        "receipt_seq": run.sequence,
        "status": failure or "ok",
        "positions": [] if failure else [asdict(p) for p in observation.positions],
        "source": HYPERLIQUID_HLP,
        "payload_sha256": first["sha256"],
        "mode": descriptor["mode"],
        "revision_of": None,
        "request_scope_sha256": descriptor["request_scope_sha256"],
    }
    if raw is not None and not failure:
        account["native_body_utf8"] = raw.decode("utf-8")
        account["universe"] = {
            coin: list(units[:2]) for coin, units in descriptor["universe"].items()
        }
        native_positions = json.loads(raw)["assetPositions"]
        for position, native in zip(
            account["positions"], native_positions, strict=True
        ):
            leverage = native["position"].get("leverage")
            if isinstance(leverage, dict) and leverage.get("type") in {
                "cross",
                "isolated",
                "portfolio",
            }:
                position["margin_mode"] = leverage["type"]
    records = [
        {
            "kind": "roster",
            "valid_ns": sent,
            "known_ns": known,
            "key": "hlp-parent",
            "payload": {"member_id": "hlp-parent", "dexes": [""], "public": True},
        },
        {
            "kind": "membership",
            "valid_ns": sent,
            "known_ns": known,
            "key": f"hlp-membership-{run.sequence}",
            "payload": {
                "member_id": "hlp-parent",
                "effective_from_ns": sent,
                "effective_to_ns": None,
                "known_ns": known,
                "revision": f"capture-{run.sequence}",
                "state": "active",
                "reason": "independently qualified public protocol scope",
            },
        },
        {
            "kind": "account",
            "valid_ns": sent,
            "known_ns": known,
            "key": f"hlp-account-{run.sequence}",
            "payload": account,
        },
    ]
    if not failure:
        for index, mark in enumerate(marks):
            payload = asdict(mark)
            payload["source"] = HYPERLIQUID_HLP
            records.append(
                {
                    "kind": "mark",
                    "valid_ns": mark.source_ns,
                    "known_ns": known,
                    "key": f"hlp-mark-{run.sequence}-{index}",
                    "payload": payload,
                }
            )
    return records


async def capture(catalog: Catalog, grant_file: Path, *, max_weight=22):
    """Two literal requests at most; requires separately installed evidence rights."""
    _private_path(catalog.root)
    # Require preexisting operator initialization, never create a catalog here.
    with catalog.pin(verify_all=False):
        pass
    with _ledger(catalog.root) as db:
        run = _Invocation(catalog, grant_file, db, max_weight)
        try:
            scope, descriptor, rights_sha = _rights(catalog, run)
            raw = observation = None
            marks: tuple[Mark, ...] = ()
            failure = None
            with tempfile.TemporaryDirectory(
                prefix=".hlp-capture-", dir=catalog.root
            ) as temporary:
                try:
                    raw = await run.fetch("hlp_state", Path(temporary))
                    receipt = run.receipts["hlp_state"]
                    observation = decode_scoped_clearinghouse(
                        raw,
                        member_id="hlp-parent",
                        dex="",
                        approved_scope=descriptor,
                        universe={
                            coin: tuple(units[:2])
                            for coin, units in descriptor["universe"].items()
                        },
                        sent_ns=receipt["sent_ns"],
                        received_ns=receipt["received_ns"],
                        receipt_seq=run.sequence,
                        mode=descriptor["mode"],
                    )
                    if observation.status != "ok":
                        failure = observation.status
                    else:
                        if _rights(catalog, run)[2] != rights_sha:
                            raise PermissionDenied(
                                "installed source rights changed during poll"
                            )
                        context = await run.fetch("hlp_context", Path(temporary))
                        marks = import_asset_context(
                            context,
                            dex="",
                            universe=descriptor["universe"],
                            received_ns=run.receipts["hlp_context"]["received_ns"],
                            version=descriptor["instrument_version"],
                        )
                except PermissionDenied as exc:
                    if not str(exc).startswith("source returned HTTP "):
                        raise
                    failure = "failed"
                except (
                    ResourceLimit,
                    TimeoutError,
                    OSError,
                    ValueError,
                    httpx.HTTPError,
                ):
                    failure = "failed"
            run.check()
            if _rights(catalog, run)[2] != rights_sha:
                raise PermissionDenied(
                    "installed source rights changed before publication"
                )
            known = time.time_ns()
            if run.receipts.get("hlp_state", {}).get("sent_ns") is None:
                raise ResourceLimit(
                    "no source request was dispatched; no receipt may be invented"
                )
            records = _records(run, descriptor, raw, observation, marks, failure, known)
            expiry = min(
                run.grant.expires_at_ns, scope["expires_ns"], scope["review_expires_ns"]
            )
            admit_space(catalog.root, 2 << 20, 1 << 20)
            with catalog.writer("capture-fixed-public-hlp") as writer:
                run.check()
                packet_id = f"hlp-capture-{run.sequence}"
                fact = evidence.store_packet(
                    writer,
                    packet_id,
                    records,
                    source=HYPERLIQUID_HLP,
                    evidence_class="market",
                    rights_reference=run.grant.rights_reference,
                    expires_ns=expiry,
                )
                current = writer.current
                assert current is not None  # store_packet requires installed rights.
                facts = dict(current.facts)
                facts["evidence:" + packet_id] = fact
                context = dict(current.context)
                context["hlp_capture"] = {
                    "sequence": run.sequence,
                    "status": "gap" if failure else "captured",
                    "receipts": list(run.receipts.values()),
                    "clock_relationship": "separate non-atomic requests",
                }
                run.check()
                bundle = writer.publish(facts, context)
            with db:
                db.execute(
                    "UPDATE invocations SET status=?,detail=? WHERE seq=?",
                    ("gap" if failure else "published", bundle.id, run.sequence),
                )
            return {
                "status": "gap" if failure else "captured",
                "bundle": bundle.id,
                "reason": failure,
                "requests": len(run.receipts),
            }
        except BaseException as exc:
            with db:
                db.execute(
                    "UPDATE invocations SET status='failed',detail=? WHERE seq=?",
                    (
                        _json(
                            {
                                "error": type(exc).__name__,
                                "receipts": list(run.receipts.values()),
                            }
                        ),
                        run.sequence,
                    ),
                )
            raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path)
    parser.add_argument("--grant", type=Path)
    parser.add_argument("--max-weight", type=int, default=22)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    if args.execute:
        if args.catalog is None or args.grant is None:
            parser.error("--execute requires explicit --catalog and local --grant")
        result = asyncio.run(
            capture(Catalog(args.catalog), args.grant, max_weight=args.max_weight)
        )
    else:
        result = plan()
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
