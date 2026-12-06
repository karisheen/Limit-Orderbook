"""Explicit official metadata discovery; reads never acquire provider data."""

from dataclasses import asdict
import math

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .adapter_catalog import DiscoveryReceipt, REFERENCE_INSTRUMENT_ID
from .instruments import UnknownInstrument
from .transport import PublicTransportError


class DiscoverVenue(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    venue: str = Field(min_length=1, max_length=64)


def install_live_directory(app: FastAPI, runtime) -> None:
    def local_status():
        registry = runtime.registry
        enabled = bool(
            runtime.enable_live and runtime.owns_registry and not runtime.closed
        )
        if registry is None:
            return {
                "enabled": False,
                "reason": "live_directory_unavailable",
                "venues": [],
            }
        catalog = registry.catalog
        rows = []
        for venue, status in catalog.statuses.items():
            receipt = catalog.discovery_receipts.get(venue, DiscoveryReceipt(venue))
            row = asdict(receipt)
            for key in ("started_wall_ns", "settled_wall_ns"):
                row[key] = str(row[key]) if row[key] is not None else None
            row["metadata_state"] = status.state
            row["metadata_detail"] = status.detail
            row["metadata_checked_wall_ns"] = (
                str(status.checked_wall_ns)
                if status.checked_wall_ns is not None
                else None
            )
            row["dependencies"] = dict(status.dependencies)
            rows.append(row)
        return {
            "enabled": enabled,
            "reason": None if enabled else "provider_discovery_disabled",
            "venues": rows,
        }

    def response(status_code=200, *, reason=None, headers=None):
        payload = local_status()
        if reason is not None:
            payload["reason"] = reason
        return JSONResponse(
            payload,
            status_code=status_code,
            headers={"Cache-Control": "private, no-store", **(headers or {})},
        )

    @app.get("/api/v1/discovery")
    async def discovery_status():
        return response()

    @app.post("/api/v1/discovery")
    async def discover_venue(request: DiscoverVenue):
        if not (
            runtime.enable_live
            and runtime.owns_registry
            and runtime.registry is not None
            and not runtime.closed
        ):
            return response(403, reason="provider_discovery_disabled")
        catalog = runtime.registry.catalog
        if request.venue not in catalog.statuses:
            return response(422, reason="venue_not_admitted")
        try:
            await catalog.discover_venue(request.venue)
            if not runtime.closed:
                try:
                    reference = catalog.instruments.get(REFERENCE_INSTRUMENT_ID)
                except UnknownInstrument:
                    ready = False
                else:
                    ready = reference.metadata_status == "verified"
                runtime.sources["live"]["directory_state"] = (
                    "ready" if ready else "unavailable"
                )
        except PublicTransportError as exc:
            if exc.reason == "discovery_in_progress":
                return response(409, reason=exc.reason)
            if exc.reason == "rate_limited":
                return response(
                    429,
                    reason=exc.reason,
                    headers={"Retry-After": str(max(1, math.ceil(exc.retry_after)))},
                )
            return response(403, reason=exc.reason)
        finally:
            if not runtime.closed:
                # Publish metadata only. Existing sessions retain their exact
                # selected product, generation, leases and observed history.
                runtime._publish_live_catalog()
        return response()
