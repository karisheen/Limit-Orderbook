"""Explicit tagged schema: decimal and integer fields are JSON strings, never floats."""

import base64
import binascii
from collections.abc import Hashable
from dataclasses import fields, is_dataclass
from decimal import Decimal
from functools import lru_cache
import json
import types
from typing import Literal, Union, cast, get_args, get_origin, get_type_hints

from .precision import (
    DEFAULT_DECIMAL_POLICY,
    DecimalPolicy,
    canonical_decimal,
    decimal,
    exact_json_loads,
)

WIRE_SCHEMA_VERSION = 1
# Three native 5,000-level/side books can exceed 8,192 distinct prices alone.
# Keep a fill-only, per-call memo large enough for their prices and quantities;
# cap retained text as well, including when a caller supplies a wider policy.
_DECIMAL_MEMO_LIMIT = 65536
_DECIMAL_MEMO_ENTRY_CHARS = 512

# Only these complete historical shapes may omit fields.
_LEGACY_ADDITIONS = {
    "Instrument": frozenset({"metadata_status"}),
    "PaperConfig": frozenset({"risk_models", "funding_models"}),
    "PaperOrderRequest": frozenset({"reduce_only"}),
    "PaperSnapshot": frozenset(
        {"perpetual_positions", "funding_payments", "liquidations"}
    ),
    "PaperCheckpoint": frozenset(
        {
            "perpetual_positions",
            "funding_payments",
            "funding_cursors",
            "liquidations",
            "frozen_reason",
        }
    ),
}


@lru_cache(maxsize=1)
def _registry() -> dict[str, type]:
    from . import (
        alerts,
        analytics,
        book,
        context,
        costs,
        events,
        instruments,
        journal,
        paper,
        perpetual,
        precision,
        quality,
        research,
    )
    from .recording import RecordedBatch, StreamSpec
    from .replay import ReplaySourceDescriptor

    result: dict[str, type] = {}
    for module in (
        book,
        events,
        instruments,
        precision,
        quality,
        analytics,
        costs,
        alerts,
        context,
        journal,
        paper,
        perpetual,
        research,
    ):
        for name, cls in vars(module).items():
            if (
                isinstance(cls, type)
                and is_dataclass(cls)
                and cls.__module__ == module.__name__
            ):
                result[name] = cls
    # Exact replay provenance carriers, not recorder configuration with floats.
    for cls in (RecordedBatch, StreamSpec, ReplaySourceDescriptor):
        result[cls.__name__] = cls
    return result


@lru_cache(maxsize=128)
def _record_hints(record_type):
    return get_type_hints(record_type)


def _record_shape(
    record_type: type,
) -> tuple[tuple[str, ...], frozenset[str], frozenset[str] | None]:
    names = tuple(field.name for field in fields(record_type))
    allowed = frozenset((*names, "$type"))
    additions = _LEGACY_ADDITIONS.get(record_type.__name__)
    legacy = None if additions is None else allowed - additions
    return names, allowed, legacy


@lru_cache(maxsize=128)
def _record_fields(
    record_type: type,
) -> tuple[tuple[str, ...], frozenset[str], frozenset[str] | None]:
    # Call only for exact registered classes, never caller annotation graphs.
    return _record_shape(record_type)


def to_wire(
    value,
    *,
    canonical: bool = True,
    decimal_policy: DecimalPolicy = DEFAULT_DECIMAL_POLICY,
):
    # Only lexical scalar strings are memoized, for this one call/policy/mode.
    # Numeric Decimal equality would merge scales and bypass exponent bounds.
    # No shared state or mutable wire containers are retained across callers.
    return _to_wire(value, canonical, {}, decimal_policy)


def _to_wire(value, canonical, decimal_memo, decimal_policy):
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, Decimal):
        lexical = str(Decimal(value))
        encoded = decimal_memo.get(lexical)
        if encoded is None:
            if canonical:
                encoded = canonical_decimal(value, policy=decimal_policy)
            else:
                decimal(value, policy=decimal_policy)
                encoded = lexical
            if (
                len(decimal_memo) < _DECIMAL_MEMO_LIMIT
                and len(lexical) + len(encoded) <= _DECIMAL_MEMO_ENTRY_CHARS
            ):
                decimal_memo[lexical] = encoded
        return encoded
    if isinstance(value, int):
        return str(value)
    if isinstance(value, bytes):
        return {"$bytes": base64.b64encode(value).decode("ascii")}
    if isinstance(value, (tuple, frozenset)):
        items = sorted(value) if isinstance(value, frozenset) else value
        return [
            _to_wire(item, canonical, decimal_memo, decimal_policy) for item in items
        ]
    record_type = type(value)
    record_name = record_type.__name__
    if (
        is_dataclass(value)
        and (registered_type := _registry().get(record_name)) is not None
        and registered_type is record_type
    ):
        result = {"$type": record_name}
        for name in _record_fields(cast(Hashable, registered_type))[0]:
            item = getattr(value, name)
            # Keep existing verified capture identities byte-compatible.
            if (
                record_name == "Instrument"
                and name == "metadata_status"
                and item == "verified"
            ):
                continue
            result[name] = _to_wire(item, canonical, decimal_memo, decimal_policy)
        return result
    raise ValueError(f"unsupported wire type: {type(value).__name__}")


def _decode(value, expected, decimal_policy):
    # Scalar annotations dominate book rows; they need no typing reflection.
    if expected is type(None):
        if value is not None:
            raise ValueError("expected null")
        return None
    if expected is Decimal:
        if not isinstance(value, str):
            raise ValueError("decimal wire value must be text")
        return decimal(value, policy=decimal_policy)
    if expected is bytes:
        if (
            not isinstance(value, dict)
            or dict.__len__(value) != 1
            or not dict.__contains__(value, "$bytes")
        ):
            raise ValueError("expected encoded bytes")
        try:
            return base64.b64decode(dict.__getitem__(value, "$bytes"), validate=True)
        except (ValueError, TypeError, binascii.Error) as exc:
            raise ValueError("invalid bytes") from exc
    if isinstance(expected, type):
        if issubclass(expected, bool):
            if type(value) is not bool:
                raise ValueError("expected boolean")
            return value
        if issubclass(expected, int):
            if (
                not isinstance(value, str)
                or len(value) > 128
                or not value
                or (value[0] == "-" and not value[1:].isascii())
                or not value.lstrip("-").isdigit()
            ):
                raise ValueError("integer wire value must be decimal text")
            return expected(int(value))
        if issubclass(expected, str):
            if not isinstance(value, str):
                raise ValueError("expected text")
            return expected(value)
        if is_dataclass(expected):
            if (
                not isinstance(value, dict)
                or dict.get(value, "$type") != expected.__name__
            ):
                raise ValueError("incorrect wire record type")
            registered = _registry().get(expected.__name__) is expected
            names, allowed, legacy = (
                _record_fields(expected) if registered else _record_shape(expected)
            )
            # Inspect stored fields, not overridable dict-subclass views/accessors.
            keys = dict.keys(value)
            if keys != allowed and (legacy is None or keys != legacy):
                raise ValueError("missing/unknown wire fields")
            hints = _record_hints(expected) if registered else get_type_hints(expected)
            return expected(
                **{
                    name: _decode(
                        dict.__getitem__(value, name), hints[name], decimal_policy
                    )
                    for name in names
                    if name in keys
                }
            )
    # Do not cache by annotation equality: int | str == str | int, but the
    # first successful decoder (and therefore the result type) is different.
    origin, args = get_origin(expected), get_args(expected)
    if origin in (Union, types.UnionType):
        for option in args:
            try:
                return _decode(value, option, decimal_policy)
            except (ValueError, TypeError):
                continue
        raise ValueError("wire value does not match union")
    if origin is Literal:
        if value not in args:
            raise ValueError("invalid literal")
        return value
    if origin in (tuple, frozenset):
        if not isinstance(value, list):
            raise ValueError("expected wire array")
        if origin is frozenset:
            result = frozenset(_decode(item, args[0], decimal_policy) for item in value)
            if len(result) != len(value):
                raise ValueError("duplicate set member")
            return result
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(_decode(item, args[0], decimal_policy) for item in value)
        if len(value) != len(args):
            raise ValueError("tuple length mismatch")
        return tuple(
            _decode(item, kind, decimal_policy)
            for item, kind in zip(value, args, strict=True)
        )
    raise ValueError(f"unsupported wire annotation: {expected}")


def from_wire(
    value,
    expected_type=None,
    *,
    decimal_policy: DecimalPolicy = DEFAULT_DECIMAL_POLICY,
):
    if expected_type is None:
        if not isinstance(value, dict):
            raise ValueError("unknown wire record")
        registry = _registry()
        record_name = dict.get(value, "$type")
        expected_type = None if record_name is None else registry.get(record_name)
        if expected_type is None:
            raise ValueError("unknown wire record")
    return _decode(value, expected_type, decimal_policy)


def _json_bytes(value) -> bytes:
    """Serialize an already wire-transformed value without adding an envelope."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")


def dumps(
    value,
    *,
    canonical: bool = True,
    decimal_policy: DecimalPolicy = DEFAULT_DECIMAL_POLICY,
) -> bytes:
    return _json_bytes(
        {
            "schema_version": WIRE_SCHEMA_VERSION,
            "value": to_wire(value, canonical=canonical, decimal_policy=decimal_policy),
        }
    )


def loads(
    payload: bytes | str,
    expected_type=None,
    *,
    max_bytes: int = 268_435_456,
    decimal_policy: DecimalPolicy = DEFAULT_DECIMAL_POLICY,
):
    value = exact_json_loads(payload, max_bytes=max_bytes)
    if (
        not isinstance(value, dict)
        or set(value) != {"schema_version", "value"}
        or type(value["schema_version"]) is not int
        or value["schema_version"] != WIRE_SCHEMA_VERSION
    ):
        raise ValueError("unsupported wire schema")
    return from_wire(value["value"], expected_type, decimal_policy=decimal_policy)
