"""Manual, transient PerpFinder funding reference; never native market evidence."""

import asyncio
from datetime import datetime
from decimal import Decimal
import re
import time
from weakref import WeakKeyDictionary

from .adapters.base import TransportRequest
from .ownership import join_owned
from .precision import decimal, exact_json_loads
from .transport import fetch_public


_FRESH_SECONDS = 300
_COOLDOWN_SECONDS = 30
_MAX_RESPONSE_BYTES = 256 * 1024
_VENUE = re.compile(r"[A-Za-z][A-Za-z0-9 ._-]{0,63}\Z", re.ASCII)
_INTERVAL_SOURCE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}\Z", re.ASCII)
_ASSET = re.compile(r"[A-Za-z0-9]{1,32}\Z", re.ASCII)
_STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?Z\Z", re.ASCII)


class FundingGate:
    """One in-flight request and one 30-second start reservation per profile."""

    def __init__(self):
        self.busy = False
        self.next_at = 0.0

    def reserve(self) -> bool:
        now = time.monotonic()
        if self.busy or now < self.next_at:
            return False
        self.busy = True
        self.next_at = now + _COOLDOWN_SECONDS
        return True

    def release(self) -> None:
        self.busy = False


_GATES: WeakKeyDictionary[object, FundingGate] = WeakKeyDictionary()


def gate_for(profile) -> FundingGate:
    gate = _GATES.get(profile)
    if gate is None:
        gate = _GATES[profile] = FundingGate()
    return gate


def _number(value, *, positive=False, ceiling=Decimal("1")) -> str | None:
    if value is None:
        return None
    number = decimal(value, positive=positive)
    if abs(number) > ceiling:
        raise ValueError("funding field out of range")
    return str(value) if isinstance(value, str) else str(number)


def _age(value) -> str | None:
    if value is None:
        return None
    if type(value) is not int or not 0 <= value <= 86_400_000:
        raise ValueError("invalid interval age")
    return str(value)


def parse_funding(
    payload: bytes, asset: str, *, received_at: float | None = None
) -> dict:
    """Discard unrelated/malformed fields; never infer a rate or interval."""
    if not _ASSET.fullmatch(asset):
        raise ValueError("unsupported reference asset")
    document = exact_json_loads(payload, max_bytes=_MAX_RESPONSE_BYTES)
    if not isinstance(document, dict) or document.get("error") not in (None, ""):
        raise ValueError("funding reference refused")
    stamp = document.get("updatedAt")
    if not isinstance(stamp, str) or not _STAMP.fullmatch(stamp):
        return {"asset": asset, "updated_at": "", "quality": "unavailable", "rows": []}
    try:
        source_time = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError):
        return {"asset": asset, "updated_at": "", "quality": "unavailable", "rows": []}
    now = time.time() if received_at is None else received_at
    if source_time > now + 30 or now - source_time > _FRESH_SECONDS:
        return {"asset": asset, "updated_at": stamp, "quality": "stale", "rows": []}
    matrix = document.get("rows")
    if not isinstance(matrix, list) or len(matrix) > 32:
        raise ValueError("invalid funding matrix")
    matches = [
        row for row in matrix if isinstance(row, dict) and row.get("asset") == asset
    ]
    if not matches:
        return {
            "asset": asset,
            "updated_at": stamp,
            "quality": "unavailable",
            "rows": [],
        }
    if len(matches) != 1:
        raise ValueError("ambiguous funding asset")
    exchanges = matches[0].get("exchanges")
    if not isinstance(exchanges, dict) or len(exchanges) > 32:
        raise ValueError("invalid funding exchanges")
    rows = []
    seen = set()
    for venue, values in exchanges.items():
        if (
            not isinstance(venue, str)
            or not _VENUE.fullmatch(venue)
            or venue.casefold() in seen
        ):
            raise ValueError("ambiguous funding venue")
        seen.add(venue.casefold())
        if not isinstance(values, dict):
            raise ValueError("invalid funding row")
        interval = _number(
            values.get("intervalHours"), positive=True, ceiling=Decimal("24")
        )
        source = values.get("intervalSource")
        if source is not None and (
            not isinstance(source, str) or not _INTERVAL_SOURCE.fullmatch(source)
        ):
            raise ValueError("invalid funding interval source")
        age = _age(values.get("intervalAgeMs"))
        if (age is not None and source != "last-known") or (
            source == "last-known" and age is None
        ):
            raise ValueError("unattributed interval age")
        rate = _number(values.get("rate1h"))
        if rate is not None and interval is None:
            raise ValueError("rate without funding interval")
        rows.append(
            {
                "venue": venue,
                "rate_1h": rate,
                "raw_rate": _number(values.get("rawRate")),
                "interval_hours": interval,
                "interval_source": source,
                "interval_age_ms": age,
            }
        )
    status = document.get("dataStatus")
    quality = (
        "fresh" if status in ("ok", "available", "fresh", "complete") else "partial"
    )
    coverage = document.get("coverage")
    if isinstance(coverage, dict) and any(
        coverage.get(key) for key in ("failed", "rejected", "partial", "stale")
    ):
        quality = "partial"
    if any(row["interval_source"] not in (None, "reported") for row in rows):
        quality = "partial"
    if not rows:
        quality = "unavailable"
    return {"asset": asset, "updated_at": stamp, "quality": quality, "rows": rows}


async def reference_funding(profile, asset: str) -> dict:
    """Only the explicit endpoint may call this, inside its profile reservation."""
    profile.transport.check("perpfinder")
    if profile._fixture is not None:
        payload = await profile._fixture.funding_reference(asset)
    else:
        request = TransportRequest(
            "GET",
            f"https://perpfinder.com/api/data/funding-rates?asset={asset}&limit=1",
        )
        with profile.transport.http_scope():
            payload = await fetch_public(request, attempts=1)
    profile.transport.check("perpfinder")
    if not isinstance(payload, bytes):
        raise ValueError("invalid funding reference")
    received_at = time.time()
    worker = asyncio.create_task(
        asyncio.to_thread(parse_funding, payload, asset, received_at=received_at)
    )
    result = await join_owned(worker)
    profile.transport.check("perpfinder")
    return result
