"""Independent JSON expectations for exact scalar and schema wire contracts."""

import base64
from collections import OrderedDict
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from itertools import combinations
import json

from hypothesis import example, given, settings, strategies as st
import pytest

from src.workstation.book import Level
from src.workstation.instruments import OrderConstraints, synthetic_instrument
from src.workstation.paper import (
    PaperCheckpoint,
    PaperConfig,
    PaperOrderRequest,
    PaperSnapshot,
)
from src.workstation.wire import dumps, from_wire, loads


def envelope(value):
    return json.dumps(
        {"schema_version": 1, "value": value},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")


def decimal_case(coefficient, scale, negative, canonical):
    """Build both representations from integers, without production formatting."""
    digits = str(coefficient)
    parts = (int(negative), tuple(int(digit) for digit in digits), -scale)
    sign = "-" if negative else ""
    if scale <= 0:
        fixed = digits + "0" * -scale
    else:
        padded = digits.zfill(scale + 1)
        fixed = padded[:-scale] + "." + padded[-scale:]
    if canonical:
        text = "0" if coefficient == 0 else sign + fixed
        if "." in text:
            text = text.rstrip("0").rstrip(".")
    else:
        adjusted = len(digits) - scale - 1
        if scale < 0 or adjusted < -6:
            mantissa = digits[0] + ("." + digits[1:] if len(digits) > 1 else "")
            text = sign + mantissa + "E" + f"{adjusted:+d}"
        else:
            text = sign + fixed
    return Decimal(parts), text


@pytest.mark.parametrize("canonical", [False, True])
@settings(max_examples=50, deadline=None, derandomize=True, database=None)
@given(
    coefficient=st.integers(0, 10**18 - 1),
    scale=st.integers(-12, 18),
    negative=st.booleans(),
    integer=st.integers(-(2**80), 2**80),
    text=st.text(max_size=20),
    blob=st.binary(max_size=20),
)
@example(
    coefficient=0,
    scale=8,
    negative=True,
    integer=0,
    text="雪\U0001f680",
    blob=b"\x00\xff",
)
@example(
    coefficient=0,
    scale=-8,
    negative=True,
    integer=-1,
    text='\x00"\\',
    blob=b"",
)
@example(
    coefficient=1200,
    scale=3,
    negative=False,
    integer=2**80,
    text="é",
    blob=b"abc",
)
def test_nested_exact_bytes_from_integer_decimal_model(
    canonical, coefficient, scale, negative, integer, text, blob
):
    value, encoded = decimal_case(coefficient, scale, negative, canonical)
    positive, positive_text = decimal_case(coefficient + 1, scale, False, canonical)
    level = Level(positive, positive)
    actual = ((value, integer, text, blob), (level, (value, value)))
    expected = [
        [
            encoded,
            str(integer),
            text,
            {"$bytes": base64.b64encode(blob).decode("ascii")},
        ],
        [
            {"$type": "Level", "price": positive_text, "quantity": positive_text},
            [encoded, encoded],
        ],
    ]
    schema = tuple[
        tuple[Decimal, int, str, bytes], tuple[Level, tuple[Decimal, Decimal]]
    ]
    payload = envelope(expected)
    assert dumps(actual, canonical=canonical) == payload
    restored = loads(payload, schema)
    expected_parts = Decimal(encoded).as_tuple() if canonical else value.as_tuple()
    assert restored[0][0].as_tuple() == expected_parts
    assert restored[0][1:] == (integer, text, blob)
    assert tuple(item.as_tuple() for item in restored[1][1]) == (expected_parts,) * 2
    assert restored[1][0].price.as_tuple() == Decimal(positive_text).as_tuple()
    assert restored[1][0].quantity.as_tuple() == Decimal(positive_text).as_tuple()


@pytest.mark.parametrize("reverse", [False, True])
def test_union_precedence_survives_alternating_scalar_and_nested_decodes(reverse):
    cases = [(int | str, int), (str | int, str)]
    if reverse:
        cases.reverse()
    for _ in range(2):
        for annotation, kind in cases:
            scalar = loads(envelope("007"), annotation)
            assert type(scalar) is kind
            assert scalar == (7 if kind is int else "007")
            nested = loads(
                envelope([["007", "-2"], "003"]),
                tuple[tuple[annotation, ...], annotation],
            )
            assert all(type(item) is kind for item in (*nested[0], nested[1]))
            assert nested == (((7, -2), 3) if kind is int else (("007", "-2"), "003"))
    mixed = loads(
        envelope([["007"], ["007"]]),
        tuple[tuple[int | str, ...], tuple[str | int, ...]],
    )
    assert type(mixed[0][0]) is int and type(mixed[1][0]) is str


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "value",
    [
        {"$type": "Level", "price": "1", "quantity": "2", "extra": None},
        {"$type": "Level", "price": "1"},
        {"$type": "Level", "price": True, "quantity": "2"},
        {"$type": "AssetIdentity", "price": "1", "quantity": "2"},
        {"$type": "Unknown", "price": "1", "quantity": "2"},
        {"$bytes": "!not-base64!"},
        {"$bytes": "YQ==", "$type": "Level"},
        ["1", "2"],
        None,
    ],
)
def test_tagged_union_never_repairs_a_malformed_record(value, reverse):
    annotation = bytes | Level if reverse else Level | bytes
    valid = {"$type": "Level", "price": "1", "quantity": "2"}
    assert loads(envelope(valid), annotation) == Level(Decimal(1), Decimal(2))
    assert loads(envelope({"$bytes": "YQ=="}), annotation) == b"a"
    with pytest.raises(ValueError):
        loads(envelope(value), annotation)
    with pytest.raises(ValueError):
        loads(envelope([value]), tuple[annotation, ...])


@pytest.mark.parametrize(
    "payload,annotation",
    [
        (b'{"schema_version":1,"schema_version":1,"value":"1"}', int),
        (b'{"schema_version":1,"value":"1","value":"2"}', int | str),
        (b'{"schema_version":1,"value":{"$bytes":"YQ==","$bytes":"Yg=="}}', bytes),
        (
            b'{"schema_version":1,"value":[{"$type":"Level","price":"1","price":"2","quantity":"3"}]}',
            tuple[Level, ...],
        ),
        (
            b'{"schema_version":1,"value":{"$type":"Level","$type":"Level","price":"1","quantity":"2"}}',
            Level | bytes,
        ),
    ],
)
def test_duplicate_keys_are_rejected_before_typed_decoding(payload, annotation):
    with pytest.raises(ValueError):
        loads(payload, annotation)


class _HiddenExtraDict(dict):
    def keys(self):
        return dict.keys(self) - {"extra"}

    def __iter__(self):
        return iter(self.keys())


class _StoredFieldsDict(dict):
    def _reject_override(self, *args):
        raise AssertionError("wire decoding must use stored dict fields")

    keys = get = __getitem__ = __contains__ = __iter__ = __len__ = _reject_override


@pytest.mark.parametrize(
    "value,expected_type",
    [
        ({"$type": "Level", "price": "1", "quantity": "2"}, None),
        ({"$type": "Level", "price": "1", "quantity": "2"}, Level),
        ({"$bytes": "YQ=="}, bytes),
    ],
)
def test_direct_decode_rejects_unknown_fields_hidden_by_dict_overrides(
    value, expected_type
):
    hidden = _HiddenExtraDict(value, extra=None)
    with pytest.raises(ValueError):
        from_wire(hidden, expected_type)


@pytest.mark.parametrize(
    "mapping_type", [dict, OrderedDict, _HiddenExtraDict, _StoredFieldsDict]
)
def test_direct_decode_uses_stored_fields_and_preserves_historical_omission(
    mapping_type,
):
    level = mapping_type({"$type": "Level", "price": "1.00", "quantity": "2.00"})
    expected_level = Level(Decimal("1.00"), Decimal("2.00"))
    assert from_wire(level, Level) == expected_level
    assert from_wire(level) == expected_level
    assert from_wire(mapping_type({"$bytes": "YQ=="}), bytes) == b"a"

    instrument = synthetic_instrument(tick_size="0.0100", lot_size="0.0010")
    legacy = instrument_fields()
    assert "metadata_status" not in legacy
    assert from_wire(mapping_type(legacy)) == instrument
    assert (
        from_wire(mapping_type({**legacy, "metadata_status": "verified"})) == instrument
    )


def instrument_fields(streaming=False):
    def asset(ticker):
        return {
            "$type": "AssetIdentity",
            "asset_id": ticker,
            "ticker": ticker,
            "native_token_id": None,
            "network": None,
            "contract_address": None,
            "reference_asset_id": None,
        }

    result = {
        "$type": "Instrument",
        "instrument_id": "synthetic:spot:BTC-USD",
        "metadata_version": "synthetic-v1",
        "venue": "synthetic",
        "api_family": "synthetic",
        "native_symbol": "BTC-USD",
        "base": asset("BTC"),
        "quote": asset("USD"),
        "tick_size": None if streaming else "0.0100",
        "lot_size": None if streaming else "0.0010",
        "native_asset_id": None,
        "dex_namespace": None,
        "settlement": None,
        "market_type": "spot",
        "expiry_wall_ns": None,
        "constraints": {
            "$type": "OrderConstraints",
            "min_base": None,
            "max_base": None,
            "min_notional": None,
            "max_notional": None,
            "min_notional_currency": None,
            "price_rule": "unconstrained" if streaming else "fixed_tick",
            "size_rule": "unconstrained" if streaming else "fixed_lot",
            "max_limit_base": None,
            "max_market_base": None,
        },
        "contract_multiplier": "1",
        "quantity_unit": "base",
        "contract_value_currency": None,
        "inverse": False,
        "status": "unknown" if streaming else "active",
        "data_access": "available",
        "execution_access": "unknown",
        "metadata_asof_wall_ns": "0",
        "metadata_source": "synthetic",
        "reference_multiplier": None,
        "settlement_conversion": "unknown",
        "contract_specification_source": None,
    }
    if streaming:
        result["metadata_status"] = "streaming_only"
    return result


@pytest.mark.parametrize("streaming", [False, True])
def test_metadata_shapes_have_independent_exact_bytes_and_strict_nested_fields(
    streaming,
):
    expected = instrument_fields(streaming)
    instrument = synthetic_instrument(tick_size="0.0100", lot_size="0.0010")
    if streaming:
        instrument = replace(
            instrument,
            tick_size=None,
            lot_size=None,
            status="unknown",
            metadata_status="streaming_only",
            constraints=OrderConstraints(
                price_rule="unconstrained", size_rule="unconstrained"
            ),
        )
    payload = envelope(expected)
    assert dumps(instrument, canonical=False) == payload
    restored = loads(payload)
    assert restored == instrument
    if not streaming:
        assert restored.tick_size.as_tuple() == (0, (1, 0, 0), -4)
        assert restored.lot_size.as_tuple() == (0, (1, 0), -4)
        explicit = loads(envelope({**expected, "metadata_status": "verified"}))
        assert dumps(explicit, canonical=False) == payload
    for status in (None, True, 0, "inferred"):
        with pytest.raises(ValueError):
            loads(envelope({**expected, "metadata_status": status}))
    for path in ((), ("base",), ("constraints",)):
        for key, value in (("unknown", None), ("metadata_status", "verified")):
            bad = deepcopy(expected)
            node = bad
            for part in path:
                node = node[part]
            if not path and key == "metadata_status" and not streaming:
                continue
            node[key] = value
            with pytest.raises(ValueError):
                loads(envelope(bad))
        bad = deepcopy(expected)
        node = bad
        for part in path:
            node = node[part]
        field = (
            "metadata_version"
            if not path
            else "ticker"
            if path == ("base",)
            else "min_base"
        )
        del node[field]
        with pytest.raises(ValueError):
            loads(envelope(bad))


PAPER_SHAPES = (
    (
        PaperConfig,
        {
            "balances": [],
            "fees": [],
            "feed_latency_ns": "0",
            "decision_latency_ns": "0",
            "order_latency_ns": "0",
            "policy": {
                "$type": "EligibilityPolicy",
                "max_age_ns": "5000000000",
                "max_asof_skew_ns": "1000000000",
                "allow_snapshot_quotes": True,
                "require_execution_access": False,
                "required_capabilities": [],
                "version": "eligibility-v1",
            },
        },
        {"risk_models": [], "funding_models": []},
    ),
    (
        PaperOrderRequest,
        {
            "instrument_id": "synthetic:spot:BTC-USD",
            "side": "buy",
            "quantity": "1.00",
            "order_type": "market",
            "limit_price": None,
        },
        {"reduce_only": False},
    ),
    (
        PaperSnapshot,
        {
            "run": None,
            "delivery_index": "7",
            "at": None,
            "balances": [],
            "orders": [],
            "fills": [],
            "positions": [],
            "reasons": ["synthetic"],
            "assumptions": [],
        },
        {"perpetual_positions": [], "funding_payments": [], "liquidations": []},
    ),
    (
        PaperCheckpoint,
        {
            "run_id": None,
            "revision": "0",
            "applied": "0",
            "delivery_index": "7",
            "at": None,
            "activated": False,
            "books": [],
            "source_books": [],
            "delayed": [],
            "reservations": [],
            "balances": [],
            "orders": [],
            "fills": [],
            "positions": [],
            "instruments": [instrument_fields()],
            "clock_mismatch": False,
        },
        {
            "perpetual_positions": [],
            "funding_payments": [],
            "funding_cursors": [],
            "liquidations": [],
            "frozen_reason": None,
        },
    ),
)


@pytest.mark.parametrize("record_type,base,additions", PAPER_SHAPES)
def test_only_complete_legacy_or_complete_new_paper_shapes_are_accepted(
    record_type, base, additions
):
    legacy = {"$type": record_type.__name__, **base}
    full = {**legacy, **additions}
    restored = loads(envelope(full), record_type)
    assert loads(envelope(legacy), record_type) == restored
    assert dumps(restored, canonical=False) == envelope(full)
    if record_type is PaperOrderRequest:
        assert restored.quantity.as_tuple() == (0, (1, 0, 0), -2)
    if record_type is PaperCheckpoint:
        assert restored.instruments[0].tick_size.as_tuple() == (0, (1, 0, 0), -4)
    for count in range(1, len(additions)):
        for subset in combinations(additions, count):
            partial = {**legacy, **{key: additions[key] for key in subset}}
            with pytest.raises(ValueError, match="missing/unknown"):
                loads(envelope(partial), record_type)
    for shape in (legacy, full):
        for field in base:
            with pytest.raises(ValueError, match="missing/unknown"):
                loads(
                    envelope(
                        {key: value for key, value in shape.items() if key != field}
                    ),
                    record_type,
                )
        with pytest.raises(ValueError, match="missing/unknown"):
            loads(envelope({**shape, "unknown": None}), record_type)
    for field in additions:
        with pytest.raises(ValueError):
            loads(envelope({**full, field: {"invalid": True}}), record_type)
