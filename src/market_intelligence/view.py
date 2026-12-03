"""One publication, six real projectors, one bounded local response.

The workstation runs this module in a separately owned, killable process. It has
no runtime, recording, Paper, transport or acquisition dependencies.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import sys
import time

from .view_model import (
    LANES,
    MAX_NS,
    MAX_TILES,
    SCHEMA,
    ViewLimit,
    ViewQuery,
    ViewRequest,
    encode_view,
    lane,
    parse_query,
    unavailable,
)


class ViewCancelled(Exception):
    """The owner no longer needs this projection."""


class Budget:
    def __init__(self, deadline, cancel=None):
        self.deadline = deadline
        self._cancel = cancel

    def cancelled(self):
        return self._cancel is not None and self._cancel()

    def __call__(self):
        if self.cancelled():
            raise ViewCancelled()
        if time.monotonic() >= self.deadline:
            raise TimeoutError("view deadline exceeded")

    def remaining(self):
        self()
        return self.deadline - time.monotonic()


def _ns(value):
    if type(value) is int and 0 <= value <= MAX_NS:
        return value
    return None


def _request(bundle, query):
    valid = query.valid_ns
    if valid is None:
        valid = _ns(bundle.context.get("default_valid_ns"))
    if valid is None:
        valid = max(
            (_ns(fact.meta.get("end_ns")) or 0 for fact in bundle.facts.values()),
            default=0,
        )
    if not valid:
        return None
    start = query.start_ns
    if start is None:
        start = _ns(bundle.context.get("default_start_ns"))
    if start is None:
        seconds = {
            "minute": 60,
            "hour": 3600,
            "day": 86400,
            "week": 604800,
            "year": 31622400,
        }
        start = max(0, valid - seconds[query.resolution] * 1_000_000_000 * query.limit)
    if start >= valid:
        return None
    return ViewRequest(
        query.known_ns,
        valid,
        start,
        query.basis,
        query.resolution,
        query.offset,
        query.limit,
    )


def _evidence(bundle):
    from .evidence import RIGHTS_VERSION

    # Only typed administrative rights are not data. A key prefix or bundle
    # context cannot turn an unknown data fact into known or controlled evidence.
    classes = set()
    for key, fact in bundle.facts.items():
        if (
            key.startswith("evidence-rights:")
            and fact.meta.get("schema") == RIGHTS_VERSION
        ):
            continue
        value = fact.meta.get("evidence_class")
        classes.add(value if isinstance(value, str) else None)
    if classes and classes <= {"controlled", "controlled_engineering"}:
        return "controlled"
    market_classes = {
        "market",
        "historical_archive",
        "arrival_only",
        "native_delivery",
        "authorized_observation",
    }
    recognized = market_classes | {"hypothetical"}
    if len(classes) == 1 and classes <= recognized:
        return next(iter(classes))
    if classes and classes <= recognized | {"controlled", "controlled_engineering"}:
        return "mixed"
    return "unclassified"


def _lanes(projected, request):
    """Revalidate the wire boundary, preserving projector pagination accounting."""
    if len(projected) != len(LANES):
        raise ViewLimit("all six lanes are required")
    by_id = {}
    tile_count = 0
    fields = {
        "id",
        "title",
        "status",
        "source",
        "unit",
        "formula",
        "coverage",
        "note",
        "columns",
        "rows",
        "total",
        "omitted",
        "tiles",
    }
    for item in projected:
        if not isinstance(item, dict) or set(item) != fields or item["id"] in by_id:
            raise ViewLimit("invalid lane shape")
        if not isinstance(item["rows"], list) or len(item["rows"]) > request.limit:
            raise ViewLimit("projector exceeded page size")
        if type(item["total"]) is not int or type(item["omitted"]) is not int:
            raise ViewLimit("invalid omission accounting")
        if item["total"] < len(item["rows"]) or item["omitted"] != item["total"] - len(
            item["rows"]
        ):
            raise ViewLimit("invalid omission accounting")
        expected = min(request.limit, max(0, item["total"] - request.offset))
        if len(item["rows"]) != expected:
            raise ViewLimit("inconsistent page accounting")
        clean = lane(
            item["id"],
            item["title"],
            status=item["status"],
            source=item["source"],
            unit=item["unit"],
            formula=item["formula"],
            coverage=item["coverage"],
            note=item["note"],
            columns=item["columns"],
            rows=item["rows"],
            tiles=item["tiles"],
            limit=request.limit,
        )
        clean["total"], clean["omitted"] = item["total"], item["omitted"]
        for exact in clean["rows"]:
            if (
                exact["known_ns"] is not None
                and int(exact["known_ns"]) > request.known_ns
            ):
                raise ViewLimit("row exceeds the knowledge cut")
            if (
                exact["valid_ns"] is not None
                and int(exact["valid_ns"]) > request.valid_ns
            ):
                raise ViewLimit("row exceeds the valid-time cut")
        tile_count += len(clean["tiles"])
        if tile_count > MAX_TILES:
            raise ViewLimit("combined tile budget exceeded")
        by_id[clean["id"]] = clean
    if set(by_id) != {name for name, _ in LANES}:
        raise ViewLimit("missing required lane")
    return [by_id[name] for name, _ in LANES]


class _ReadScope:
    """Track selected rights horizons without hashing unselected history."""

    def __init__(self, catalog, check, ids):
        self._catalog, self._check, self._ids = catalog, check, ids
        self.root = catalog.root
        self.expiries = {}

    def _first_published_ns(self, bundle, facts, check):
        def bounded_check():
            self._check()
            check()

        return self._catalog._first_published_ns(bundle, facts, bounded_check)

    def path(self, fact, *, timeout=10, cancel=None):
        def cancelled():
            self._check()
            return cancel is not None and cancel()

        path = self._catalog.path(
            fact,
            timeout=min(timeout, self._check.remaining()),
            cancel=cancelled,
        )
        meta = fact.meta
        scope = meta.get("scope", {})
        kinds = meta.get("kinds", scope.get("kinds", ()))
        affected: set[str] = set()
        for kind in kinds:
            affected.update(
                {
                    "roster": ("cohort", "thresholds"),
                    "membership": ("cohort", "thresholds"),
                    "account": ("cohort", "thresholds"),
                    "mark": ("cohort", "thresholds"),
                    "forced": ("forced",),
                    "scenario": ("zones",),
                    "print": ("flow",),
                    "flow_coverage": ("flow",),
                }.get(kind, ())
            )
        affected = (affected or set(self._ids)).intersection(self._ids)
        for container in (meta, scope):
            for field in ("expires_ns", "rights_expires_ns", "review_expires_ns"):
                expiry = container.get(field)
                if type(expiry) is int:
                    for name in affected:
                        self.expiries[name] = min(
                            expiry, self.expiries.get(name, expiry)
                        )
        return path


def render_view(root: Path, query: ViewQuery, *, deadline: float, cancel=None) -> bytes:
    """Pin once, verify selected files in projectors, serialize before unpinning."""
    from .catalog import Cancelled, Catalog, CatalogError, IntegrityError, Unavailable
    from .policy import (
        PermissionDenied,
        PermissionExpired,
        ResourceLimit,
        UnknownPermission,
    )

    check = Budget(min(deadline, time.monotonic() + 10), cancel)
    if query.known_ns is None:
        query = replace(query, known_ns=time.time_ns())
    try:
        check()
        catalog = Catalog(root)
        with catalog.pin(
            query.bundle,
            query.known_ns,
            timeout=check.remaining(),
            cancel=check.cancelled,
            verify_all=False,
        ) as bundle:
            request = _request(bundle, query)
            if request is None:
                return encode_view(unavailable(query, "no_valid_time"), check)
            # Imports and expensive domain work happen only in the admitted child.
            from .archive_view import archive_lanes
            from .observation_view import position_lanes

            projected, expiries = [], {}
            for projector, ids in (
                (archive_lanes, ("datasets", "flow")),
                (position_lanes, ("cohort", "forced", "thresholds", "zones")),
            ):
                check()
                scope = _ReadScope(catalog, check, ids)
                try:
                    group = projector(scope, bundle, request, check)
                except (ViewCancelled, Cancelled, TimeoutError):
                    raise
                except (PermissionDenied, PermissionExpired, UnknownPermission) as exc:
                    reason = "rights_" + exc.code
                except (ViewLimit, ResourceLimit):
                    reason = "resource_limit"
                except IntegrityError:
                    reason = "integrity_error"
                except (CatalogError, OSError):
                    reason = "catalog_unavailable"
                except ValueError:
                    reason = "invalid_evidence"
                else:
                    projected.extend(group)
                    expiries.update(scope.expiries)
                    continue
                projected.extend(
                    item
                    for item in unavailable(query, reason)["lanes"]
                    if item["id"] in ids
                )
            check()
            value = {
                "schema": SCHEMA,
                "status": "ready",
                "reason": None,
                "bundle": bundle.id,
                "published_ns": str(bundle.known_ns),
                "known_ns": str(request.known_ns),
                "valid_ns": str(request.valid_ns),
                "start_ns": str(request.start_ns),
                "generation": query.generation,
                "basis": query.basis,
                "resolution": query.resolution,
                "evidence": _evidence(bundle),
                "lanes": _lanes(projected, request),
            }
            # Check selected rights again after serialization. At most six lanes
            # can expire; every retry permanently withholds one or more lanes,
            # never re-scans, and shares the original absolute deadline.
            expired_lane = {
                item["id"]: item
                for item in unavailable(query, "rights_expired")["lanes"]
            }
            for _ in range(len(LANES) + 1):
                payload = encode_view(value, check)
                now = time.time_ns()
                expired = {name for name, expiry in expiries.items() if expiry <= now}
                if not expired:
                    return payload
                value["lanes"] = [
                    expired_lane[item["id"]] if item["id"] in expired else item
                    for item in value["lanes"]
                ]
                for name in expired:
                    del expiries[name]
            raise AssertionError("finite rights horizons did not converge")
    except (ViewCancelled, Cancelled):
        reason = "cancelled"
    except TimeoutError:
        reason = "deadline_exceeded"
    except IntegrityError:
        reason = "integrity_error"
    except Unavailable:
        reason = "bundle_unavailable" if query.bundle else "catalog_unavailable"
    except (ViewLimit, ResourceLimit):
        reason = "resource_limit"
    except (PermissionDenied, PermissionExpired, UnknownPermission) as exc:
        reason = "rights_" + exc.code
    except (CatalogError, ValueError):
        reason = "invalid_evidence"
    except OSError:
        reason = "catalog_unavailable"
    # This fixed six-lane failure has no source-derived strings and cannot grow.
    return encode_view(unavailable(query, reason))


def _main():
    import json

    # Only the trusted server constructs this process command, never a requester.
    root, descriptor, deadline = sys.argv[1:]
    query = parse_query(json.loads(descriptor))
    payload = render_view(Path(root), query, deadline=float(deadline))
    sys.stdout.buffer.write(payload)
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    _main()
