"""Small exact wire types shared by the local read-only projectors."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Iterable

SCHEMA = "market-intelligence.v1"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_ROWS = 16384
MAX_COLUMNS = 64
MAX_TILES = 4096
MAX_CANDIDATE_TILES = 32768
MAX_PAGE = 240
MAX_OFFSET = 1_000_000
MAX_NS = 2**63 - 1
BASES = frozenset(("aggregate", "execution", "kline", "observed"))
RESOLUTIONS = frozenset(("minute", "hour", "day", "week", "year"))
LANES = (
    ("datasets", "Datasets"),
    ("flow", "Signed flow"),
    ("cohort", "Cohort exposure"),
    ("forced", "Forced-order observations"),
    ("thresholds", "Reported thresholds"),
    ("zones", "Hypothetical liquidation zones"),
)


class ViewLimit(ValueError):
    """A projection cannot fit the bounded wire contract."""


class InvalidQuery(ValueError):
    """The requester supplied something outside the fixed read descriptor."""


@dataclass(frozen=True)
class ViewQuery:
    generation: str
    basis: str
    resolution: str
    bundle: str | None = None
    known_ns: int | None = None
    valid_ns: int | None = None
    start_ns: int | None = None
    limit: int = 60
    offset: int = 0


@dataclass(frozen=True)
class ViewRequest:
    known_ns: int
    valid_ns: int
    start_ns: int
    basis: str
    resolution: str
    offset: int = 0
    limit: int = 60


def parse_query(items: Iterable[tuple[str, str]]) -> ViewQuery:
    """No coercion, duplicate keys, open-ended filters, or filesystem selectors."""
    allowed = {
        "generation",
        "basis",
        "resolution",
        "bundle",
        "known_ns",
        "valid_ns",
        "start_ns",
        "limit",
        "offset",
    }
    values = {}
    for key, value in items:
        if key not in allowed or key in values:
            raise InvalidQuery("unknown or repeated query argument")
        if not isinstance(value, str) or len(value) > 64:
            raise InvalidQuery("query argument too long")
        values[key] = value
    if not {"generation", "basis", "resolution"} <= values.keys():
        raise InvalidQuery("generation, basis and resolution are required")
    if values["basis"] not in BASES or values["resolution"] not in RESOLUTIONS:
        raise InvalidQuery("unsupported basis or resolution")

    def integer(name, maximum, default=None):
        value = values.get(name)
        if value is None:
            return default
        if len(value) > 20 or re.fullmatch(r"[0-9]+", value) is None:
            raise InvalidQuery("expected bounded unsigned decimal integer")
        number = int(value)
        if number > maximum:
            raise InvalidQuery("query integer outside range")
        return number

    integer("generation", MAX_NS)
    bundle = values.get("bundle")
    if bundle is not None and re.fullmatch(r"[0-9a-f]{64}", bundle) is None:
        raise InvalidQuery("invalid publication identity")
    limit = integer("limit", MAX_PAGE, 60)
    offset = integer("offset", MAX_OFFSET, 0)
    if limit < 1:
        raise InvalidQuery("limit must be positive")
    known = integer("known_ns", MAX_NS)
    valid = integer("valid_ns", MAX_NS)
    start = integer("start_ns", MAX_NS)
    if start is not None and valid is not None and start >= valid:
        raise InvalidQuery("start_ns must precede valid_ns")
    return ViewQuery(
        values["generation"],
        values["basis"],
        values["resolution"],
        bundle,
        known,
        valid,
        start,
        limit,
        offset,
    )


def _text(value, maximum=1024):
    if not isinstance(value, str) or len(value) > maximum:
        raise ViewLimit("invalid or oversized public text")
    return value


def _time(value):
    if value is None:
        return None
    if type(value) is int and 0 <= value <= MAX_NS:
        return str(value)
    if isinstance(value, str) and len(value) <= 19 and re.fullmatch(r"[0-9]+", value):
        if int(value) <= MAX_NS:
            return value
    raise ViewLimit("invalid exact public time")


def row(key, values, *, status, source, reason=None, valid_ns=None, known_ns=None):
    cells: list[str | None] = []
    for value in values:
        if len(cells) >= MAX_COLUMNS:
            raise ViewLimit("too many row cells")
        cells.append(None if value is None else _text(value))
    if any(value is None for value in cells) and not reason:
        raise ViewLimit("null cells require an explicit reason")
    return {
        "key": _text(key, 256),
        "values": cells,
        "status": _text(status, 128),
        "source": _text(source),
        "reason": None if reason is None else _text(reason),
        "valid_ns": _time(valid_ns),
        "known_ns": _time(known_ns),
    }


def lane(
    id,
    title,
    *,
    status,
    source,
    unit,
    formula,
    coverage,
    note,
    columns,
    rows,
    tiles=(),
    offset=0,
    limit=60,
):
    """Validate all rows; page exact rows and retain only their plot links."""
    if id not in {name for name, _ in LANES}:
        raise ViewLimit("unknown lane")
    if type(offset) is not int or not 0 <= offset <= MAX_OFFSET:
        raise ViewLimit("invalid page offset")
    if type(limit) is not int or not 1 <= limit <= MAX_PAGE:
        raise ViewLimit("invalid page limit")
    names: list[str] = []
    for column in columns:
        if len(names) >= MAX_COLUMNS:
            raise ViewLimit("too many columns")
        names.append(_text(column, 256))
    page, keys, exact_values = [], set(), {}
    total = 0
    for item in rows:
        if total >= MAX_ROWS:
            raise ViewLimit("projection row bound exceeded")
        if not isinstance(item, dict) or set(item) != {
            "key",
            "values",
            "status",
            "source",
            "reason",
            "valid_ns",
            "known_ns",
        }:
            raise ViewLimit("invalid public row shape")
        validated = row(**item)
        if len(validated["values"]) != len(names) or validated["key"] in exact_values:
            raise ViewLimit("unaligned cells or repeated row key")
        exact_values[validated["key"]] = validated["values"]
        if offset <= total < offset + limit:
            page.append(validated)
            keys.add(validated["key"])
        total += 1
    plotted: list[dict[str, str | int | None]] = []
    pairs = set()
    bounds = frozenset(("x0", "x1", "y0", "y1"))
    for index, tile in enumerate(tiles):
        if index >= MAX_CANDIDATE_TILES:
            raise ViewLimit("candidate tile bound exceeded")
        if not isinstance(tile, dict):
            raise ViewLimit("invalid public tile shape")
        fields = set(tile)
        if fields - bounds != {
            "key",
            "series",
            "x",
            "y",
            "magnitude",
            "value",
            "state",
        }:
            raise ViewLimit("invalid public tile shape")
        if fields & bounds and not bounds <= fields:
            raise ViewLimit("tile bounds must be all four coordinates")
        for field in ("x", "y", "magnitude"):
            if type(tile[field]) is not int or not 0 <= tile[field] <= 1000:
                raise ViewLimit("tile coordinates must be bounded display integers")
        if bounds <= fields:
            for field in bounds:
                if type(tile[field]) is not int or not 0 <= tile[field] <= 1000:
                    raise ViewLimit("tile bounds must be bounded display integers")
            if not (
                tile["x0"] <= tile["x"] <= tile["x1"]
                and tile["y0"] <= tile["y"] <= tile["y1"]
            ):
                raise ViewLimit("tile center must be inside ordered bounds")
        _text(tile["key"], 256)
        _text(tile["series"], 256)
        _text(tile["state"], 128)
        if tile["value"] is not None:
            _text(tile["value"])
        if tile["key"] not in exact_values:
            raise ViewLimit("tile has no exact row")
        if tile["value"] not in exact_values[tile["key"]]:
            raise ViewLimit("tile value is absent from its exact row")
        pair = (tile["key"], tile["series"])
        if pair in pairs:
            raise ViewLimit("repeated tile key and series")
        pairs.add(pair)
        if tile["key"] in keys:
            if len(plotted) >= MAX_TILES:
                raise ViewLimit("returned tile bound exceeded")
            plotted.append(dict(tile))
    return {
        "id": id,
        "title": _text(title, 256),
        "status": _text(status, 128),
        "source": _text(source),
        "unit": _text(unit),
        "formula": _text(formula),
        "coverage": _text(coverage),
        "note": _text(note),
        "columns": names,
        "rows": page,
        "total": total,
        "omitted": total - len(page),
        "tiles": plotted,
    }


def unavailable(query: ViewQuery, reason: str):
    """Fixed-size failure envelope; never serializes exception or source payloads."""
    return {
        "schema": SCHEMA,
        "status": "unavailable",
        "reason": reason,
        "bundle": None,
        "published_ns": None,
        "known_ns": _time(query.known_ns),
        "valid_ns": _time(query.valid_ns),
        "start_ns": _time(query.start_ns),
        "generation": query.generation,
        "basis": query.basis,
        "resolution": query.resolution,
        "evidence": "unavailable",
        "lanes": [
            lane(
                name,
                title,
                status="unavailable",
                source="Unavailable",
                unit="Unavailable",
                formula="Unavailable",
                coverage="Unavailable",
                note=reason,
                columns=(),
                rows=(),
            )
            for name, title in LANES
        ],
    }


def encode_view(value, check=lambda: None) -> bytes:
    """Enforce the byte budget during UTF-8 serialization, not after a giant dump."""
    output = bytearray()
    encoder = json.JSONEncoder(
        ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    for chunk in encoder.iterencode(value):
        check()
        encoded = chunk.encode("utf-8")
        if len(output) + len(encoded) > MAX_RESPONSE_BYTES:
            raise ViewLimit("serialized response bound exceeded")
        output.extend(encoded)
    return bytes(output)
