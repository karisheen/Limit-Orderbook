"""TEST ONLY: rehearse rollback on a disposable copy of a controlled population.

Run with ``python -m tools.pr8_rollback --population-root PRIVATE_SEED
--state-dir ABSENT_PRIVATE_STATE``. Never accepts a production catalog, existing
native state, credentials, or a server address. Output contains no IDs or paths.
"""

from __future__ import annotations

import argparse
import asyncio
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
from tempfile import TemporaryDirectory
import time

import httpx

from src.market_intelligence.catalog import Catalog, Unavailable
from src.workstation.api import create_app
from src.workstation.runtime import TerminalRuntime

REPOSITORY = Path(__file__).resolve().parents[1]
MAX_FILES = 256
MAX_BYTES = 64 * 1024 * 1024
MAX_RESPONSE = 2 * 1024 * 1024
ENVIRONMENT = "LOB_INTELLIGENCE_ROOT"
NOTICE = "TEST ONLY: deterministic authored synthetic data; not market evidence"


class Refused(ValueError):
    """A fixed, non-sensitive refusal code."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise Refused(code)


def private_path(path: Path, *, absent: bool = False) -> Path:
    require(
        path.is_absolute() and ".." not in path.parts, "absolute_private_path_required"
    )
    require(not path.resolve().is_relative_to(REPOSITORY), "checkout_path_refused")
    for ancestor in (path, *path.parents):
        require(not ancestor.is_symlink(), "symlink_refused")
    require(path.parent.is_dir(), "existing_private_parent_required")
    owner = path.parent.stat()
    require(
        owner.st_uid == os.getuid() and owner.st_mode & 0o077 == 0,
        "private_owned_parent_required",
    )
    if absent:
        require(not path.exists(), "existing_native_state_refused")
    else:
        info = path.stat()
        require(
            stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.getuid()
            and info.st_mode & 0o077 == 0,
            "private_owned_directory_required",
        )
    return path


def inventory(root: Path, check) -> dict:
    """Bounded byte/metadata inventory; never follows links or prints filenames."""
    result = {}
    size = 0
    pending = [root]
    while pending:
        check()
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                check()
                require(len(result) < MAX_FILES, "file_count_limit")
                path = Path(entry.path)
                info = entry.stat(follow_symlinks=False)
                require(info.st_uid == os.getuid(), "foreign_owner_refused")
                name = path.relative_to(root).as_posix()
                if stat.S_ISDIR(info.st_mode):
                    result[name] = ("directory", stat.S_IMODE(info.st_mode))
                    pending.append(path)
                    continue
                require(
                    stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                    "nonregular_or_linked_file_refused",
                )
                size += info.st_size
                require(size <= MAX_BYTES, "file_bytes_limit")
                digest = sha256()
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
                with os.fdopen(fd, "rb") as stream:
                    opened = os.fstat(stream.fileno())
                    require(
                        (opened.st_dev, opened.st_ino) == (info.st_dev, info.st_ino),
                        "file_changed_during_inventory",
                    )
                    consumed = 0
                    while block := stream.read(1024 * 1024):
                        check()
                        consumed += len(block)
                        require(
                            consumed <= info.st_size, "file_changed_during_inventory"
                        )
                        digest.update(block)
                    after = os.fstat(stream.fileno())
                require(
                    consumed == info.st_size and after.st_mtime_ns == info.st_mtime_ns,
                    "file_changed_during_inventory",
                )
                result[name] = (
                    "file",
                    stat.S_IMODE(info.st_mode),
                    info.st_size,
                    info.st_mtime_ns,
                    digest.digest(),
                )
    return result


def accounting_digest(state: Path, check) -> tuple[bytes, int]:
    """Read normal owner-created SQLite stores, including schema and every row."""
    digest = sha256()
    count = 0
    total = 0
    for path in sorted(state.glob("*.sqlite3")):
        check()
        count += 1
        digest.update(path.name.encode())
        with closing(
            sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)
        ) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            for statement in db.iterdump():
                check()
                encoded = statement.encode()
                total += len(encoded)
                require(total <= MAX_BYTES, "accounting_dump_limit")
                digest.update(len(encoded).to_bytes(8, "big"))
                digest.update(encoded)
    return digest.digest(), count


@contextmanager
def sidecar_environment(root: Path | None):
    previous = os.environ.pop(ENVIRONMENT, None)
    if root is not None:
        os.environ[ENVIRONMENT] = str(root)
    try:
        yield
    finally:
        os.environ.pop(ENVIRONMENT, None)
        if previous is not None:
            os.environ[ENVIRONMENT] = previous


async def request(client, method: str, route: str, *, payload=None, params=None):
    response = await client.request(method, route, json=payload, params=params)
    require(response.status_code in (200, 201), "public_route_failed")
    require(len(response.content) <= MAX_RESPONSE, "response_limit")
    return response.json()


async def view(client, **selectors):
    response = await client.get(
        "/api/v1/intelligence/view",
        params={
            "generation": "1",
            "basis": "aggregate",
            "resolution": "minute",
            "limit": "60",
            **{key: str(value) for key, value in selectors.items()},
        },
    )
    require(
        response.status_code == 200 and len(response.content) <= MAX_RESPONSE,
        "public_view_failed",
    )
    require(
        response.headers.get("cache-control") == "private, no-store",
        "public_view_cache_boundary_failed",
    )
    value = response.json()
    require(
        value.get("schema") == "market-intelligence.v1", "public_view_schema_failed"
    )
    return value


def owner_snapshot(frame: dict) -> dict:
    require(
        frame.get("status") == "paused" and frame.get("replay") is not None,
        "native_owner_not_paused",
    )
    require(frame["replay"].get("status") == "paused", "native_owner_not_paused")
    return {
        key: frame[key]
        for key in (
            "session_id",
            "generation",
            "selection",
            "source",
            "replay",
            "book",
            "analytics",
        )
    }


async def rehearse(population: Path, state: Path) -> dict:
    deadline = time.monotonic() + 120

    def check():
        require(time.monotonic() < deadline, "rehearsal_deadline")

    def remaining():
        check()
        return min(10.0, deadline - time.monotonic())

    population = private_path(population)
    state = private_path(state, absent=True)
    require(not state.is_relative_to(population), "overlapping_roots_refused")
    marker = population / "controlled-receipt.json"
    require(
        not marker.is_symlink()
        and marker.is_file()
        and marker.stat().st_nlink == 1
        and marker.stat().st_size <= 8192,
        "controlled_marker_required",
    )
    receipt = json.loads(marker.read_bytes())
    require(
        receipt.get("evidence_class") == "controlled"
        and receipt.get("notice") == NOTICE,
        "controlled_marker_required",
    )
    identities = (receipt.get("first_bundle"), receipt.get("second_bundle"))
    require(
        all(
            isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
            for value in identities
        ),
        "controlled_marker_invalid",
    )
    require(identities[0] != identities[1], "two_publications_required")
    original = inventory(population, check)

    # All administrative mutation is confined to this tool-owned copy. Even a
    # mistaken controlled marker cannot authorize mutation of the source root.
    with TemporaryDirectory(prefix="pr8-rollback-", dir=state.parent) as temporary:
        disposable = Path(temporary)
        copied = disposable / "catalog"
        shutil.copytree(population, copied, symlinks=True)
        require(inventory(copied, check) == original, "copied_population_changed")
        require(inventory(population, check) == original, "source_changed_during_copy")
        catalog = Catalog(copied)
        with catalog.pin(
            identities[0], timeout=remaining(), verify_all=False
        ) as target:
            require(
                target.context.get("test_only") is True
                and target.context.get("evidence_class") == "controlled"
                and target.context.get("controlled_revision") == 1,
                "controlled_target_required",
            )
            for fact in target.facts.values():
                require(
                    fact.meta.get("evidence_class") == "controlled",
                    "controlled_facts_required",
                )
                catalog.path(fact, timeout=remaining())
        with catalog.pin(timeout=remaining(), verify_all=False) as rejected:
            require(
                rejected.id == identities[1]
                and rejected.context.get("test_only") is True
                and rejected.context.get("evidence_class") == "controlled"
                and rejected.context.get("controlled_revision") == 2,
                "controlled_current_required",
            )
            require(target.facts != rejected.facts, "distinct_fact_revisions_required")
            for fact in rejected.facts.values():
                require(
                    fact.meta.get("evidence_class") == "controlled",
                    "controlled_facts_required",
                )
                catalog.path(fact, timeout=remaining())

        state.mkdir(mode=0o700)
        runtime = TerminalRuntime(state_dir=state, enable_live=False, max_sessions=1)
        checks = {}
        with sidecar_environment(copied):
            app = create_app(runtime)
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://127.0.0.1",
                    timeout=15,
                    trust_env=False,
                ) as client:
                    owner = await request(
                        client, "POST", "/api/v1/sessions", payload={"mode": "demo"}
                    )
                    session = owner["session_id"]
                    try:
                        await request(
                            client,
                            "POST",
                            "/api/v1/replay",
                            payload={
                                "session_id": session,
                                "generation": owner["generation"],
                                "action": "pause",
                            },
                        )
                        before = owner_snapshot(
                            await request(client, "GET", f"/api/v1/sessions/{session}")
                        )
                        finances_before, stores = accounting_digest(state, check)
                        require(stores > 0, "native_accounting_store_required")
                        files_before = inventory(state, check)
                        current_view = await view(client, known_ns=rejected.known_ns)
                        require(
                            current_view.get("status") == "ready"
                            and current_view.get("evidence") == "controlled"
                            and current_view.get("bundle") == rejected.id,
                            "current_view_not_ready",
                        )
                        with catalog.pin(
                            rejected.id, timeout=remaining(), verify_all=False
                        ) as held:
                            held_paths = tuple(
                                catalog.path(fact, timeout=remaining())
                                for fact in held.facts.values()
                            )
                            rolled = catalog.rollback(
                                target.id,
                                reason="controlled rollback rehearsal",
                                timeout=remaining(),
                            )
                            require(
                                rolled.id not in identities
                                and rolled.known_ns > rejected.known_ns,
                                "rollback_not_new_publication",
                            )
                            require(
                                held == rejected
                                and all(path.is_file() for path in held_paths),
                                "pinned_reader_changed",
                            )
                            for fact in held.facts.values():
                                catalog.path(fact, timeout=remaining())
                            checks["pinned_reader_stable"] = True
                        with catalog.pin(
                            known_ns=rejected.known_ns,
                            timeout=remaining(),
                            verify_all=False,
                        ) as historical:
                            require(historical == rejected, "historical_cut_changed")
                        with catalog.pin(
                            target.id, timeout=remaining(), verify_all=False
                        ) as retained:
                            require(retained == target, "rollback_target_not_retained")
                        with catalog.pin(
                            timeout=remaining(), verify_all=False
                        ) as current:
                            require(
                                current.id == rolled.id
                                and current.facts == target.facts
                                and current.context == target.context,
                                "rollback_facts_changed",
                            )
                        history = catalog.history()
                        require(
                            history[-1]["kind"] == "rollback"
                            and history[-1]["parent"] == rejected.id,
                            "rollback_journal_missing",
                        )
                        expected_view = await view(
                            client, bundle=target.id, known_ns=rolled.known_ns
                        )
                        rolled_view = await view(client, known_ns=rolled.known_ns)
                        require(
                            expected_view.get("status")
                            == rolled_view.get("status")
                            == "ready"
                            and rolled_view.get("bundle") == rolled.id
                            and expected_view["lanes"] == rolled_view["lanes"],
                            "public_rollback_projection_changed",
                        )
                        old_cohort = [
                            row["values"]
                            for lane in rolled_view["lanes"]
                            if lane["id"] == "cohort"
                            for row in lane["rows"]
                        ]
                        new_cohort = [
                            row["values"]
                            for lane in current_view["lanes"]
                            if lane["id"] == "cohort"
                            for row in lane["rows"]
                        ]
                        require(
                            bool(old_cohort)
                            and bool(new_cohort)
                            and old_cohort != new_cohort,
                            "public_cohort_revision_not_observable",
                        )
                        historical_view = await view(client, known_ns=rejected.known_ns)
                        require(
                            historical_view.get("status") == "ready"
                            and historical_view.get("bundle") == rejected.id
                            and historical_view["lanes"] == current_view["lanes"],
                            "public_historical_cut_changed",
                        )
                        checks.update(
                            new_publication=True,
                            historical_cut_stable=True,
                            target_retained=True,
                            current_returns_old_facts=True,
                            public_view_rollback=True,
                        )
                        # Rights withdrawal overrides reproducibility, including
                        # new reads through a still-retained pre-revocation pin.
                        with catalog.pin(
                            rolled.id, timeout=remaining(), verify_all=False
                        ) as held:
                            catalog.revoke(
                                target.id,
                                reason="controlled rights withdrawal rehearsal",
                                timeout=remaining(),
                            )
                            for fact in held.facts.values():
                                try:
                                    catalog.path(fact, timeout=remaining())
                                except Unavailable:
                                    continue
                                raise Refused("revoked_fact_still_readable")
                        for selectors in (
                            {},
                            {"bundle": target.id},
                            {"bundle": rolled.id},
                            {"known_ns": rejected.known_ns},
                        ):
                            suppressed = await view(client, **selectors)
                            require(
                                suppressed.get("status") == "unavailable"
                                and suppressed.get("bundle") is None
                                and suppressed.get("reason")
                                in ("bundle_unavailable", "catalog_unavailable")
                                and all(
                                    lane["status"] == "unavailable"
                                    and not lane["rows"]
                                    and not lane["tiles"]
                                    for lane in suppressed["lanes"]
                                ),
                                "revoked_public_view_not_suppressed",
                            )
                        checks["revocation_suppressed"] = True
                        after = owner_snapshot(
                            await request(client, "GET", f"/api/v1/sessions/{session}")
                        )
                        finances_after, stores_after = accounting_digest(state, check)
                        require(before == after, "native_owner_changed")
                        require(
                            (finances_before, stores) == (finances_after, stores_after),
                            "native_accounting_changed",
                        )
                        require(
                            files_before == inventory(state, check),
                            "native_files_changed",
                        )
                        checks.update(
                            native_owner_stable=True,
                            native_accounting_unchanged=True,
                            native_files_unchanged=True,
                        )
                    finally:
                        await request(client, "DELETE", f"/api/v1/sessions/{session}")
                    require(
                        (await request(client, "GET", "/api/v1/sessions"))["sessions"]
                        == []
                        and not runtime.sessions
                        and not runtime.captures.active
                        and runtime.registry is None,
                        "owned_registry_not_empty",
                    )
                    checks["owned_registry_empty_before_shutdown"] = True

        # Disable at a safe app-construction boundary, not a pretend hot reload.
        # This separate empty app makes no claim about continuity across restart.
        disabled_state = disposable / "disabled-state"
        disabled_runtime = TerminalRuntime(state_dir=disabled_state, enable_live=False)
        with sidecar_environment(None):
            disabled_app = create_app(disabled_runtime)
            async with disabled_app.router.lifespan_context(disabled_app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=disabled_app),
                    base_url="http://127.0.0.1",
                    timeout=15,
                    trust_env=False,
                ) as client:
                    disabled_before = inventory(disabled_state, check)
                    disabled = await view(client)
                    require(
                        disabled.get("status") == "unavailable"
                        and disabled.get("reason") == "not_configured"
                        and disabled.get("bundle") is None
                        and all(
                            lane["status"] == "unavailable"
                            and not lane["rows"]
                            and not lane["tiles"]
                            for lane in disabled["lanes"]
                        ),
                        "feature_disable_failed",
                    )
                    require(
                        disabled_before == inventory(disabled_state, check)
                        and not disabled_runtime.sessions,
                        "disabled_route_modified_state",
                    )
                    checks["feature_disabled_on_separate_app"] = True
        require(original == inventory(population, check), "source_population_changed")
        checks["source_population_unchanged"] = True
        return {
            "schema": "pr8-rollback.v1",
            "status": "passed",
            "evidence_class": "controlled",
            "checks": checks,
            "native_accounting_stores": stores,
            "limits": {
                "seconds": 120,
                "files_per_root": MAX_FILES,
                "bytes_per_root": MAX_BYTES,
            },
            "boundaries": [
                "paused synthetic demo owner; no funded activity or orders",
                "no external server, personal catalog, or live transport",
                "feature disable verified on separate app; active-owner restart continuity unproven",
                "rights revocation deliberately makes shared historical evidence unavailable",
            ],
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--population-root",
        required=True,
        type=Path,
        help="existing private tools.pr8_population output; read-only source",
    )
    parser.add_argument(
        "--state-dir",
        required=True,
        type=Path,
        help="absent private native-state directory; never an existing state store",
    )
    args = parser.parse_args(argv)

    async def bounded():
        async with asyncio.timeout(120):
            return await rehearse(args.population_root, args.state_dir)

    try:
        result = asyncio.run(bounded())
    except (
        OSError,
        ValueError,
        RuntimeError,
        TimeoutError,
        sqlite3.Error,
        httpx.HTTPError,
    ) as error:
        # Exception details may contain paths, raw bundle IDs, or native records.
        result = {
            "schema": "pr8-rollback.v1",
            "status": "failed",
            "evidence_class": "controlled",
            "reason": str(error) if isinstance(error, Refused) else "rehearsal_failed",
        }
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
