"""Private, bounded source packets. This module is not a public record serializer.

The pure codec establishes schema, not permission. Production publication needs a
separately installed, dossier-backed operator grant; packet labels cannot grant
rights. Controlled codec output is readable only in segregated test catalogs.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable, Iterator
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time

import pyarrow as pa
import pyarrow.parquet as pq

from . import cohort, cohort_source, flow, flow_adapters, liquidations, zones
from .catalog import Bundle, Catalog, Fact, Writer
from .policy import PermissionDenied, PermissionExpired, ResourceLimit, admit_space

SCHEMA_VERSION = "market-intelligence.evidence.v1"
RIGHTS_VERSION = "market-intelligence.evidence-rights.v1"
KINDS = (
    "roster",
    "membership",
    "account",
    "mark",
    "forced",
    "scenario",
    "print",
    "flow_coverage",
)
MAX_ROWS = 10_000
MAX_PACKETS = 32
MAX_SCAN_ROWS = 40_000
MAX_ROW_BYTES = 128 * 1024
MAX_DECODED_BYTES = 32 * 1024 * 1024
MAX_COMPRESSED_BYTES = 16 * 1024 * 1024
MAX_NS = 2**63 - 1
_TOKEN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,95}\Z")
_DECIMAL = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}")
SOURCES = {
    "controlled": frozenset(KINDS),
    "hyperliquid_hlp": frozenset(("roster", "membership", "account", "mark")),
    "binance_forced": frozenset(("forced",)),
    "bybit_forced": frozenset(("forced",)),
    "hyperliquid_forced": frozenset(("forced",)),
    "binance_sensor": frozenset(("print", "flow_coverage")),
    "bybit_sensor": frozenset(("print", "flow_coverage")),
    "authorized-scenario": frozenset(("scenario",)),
}
ENVELOPE = pa.schema(
    [
        pa.field("kind", pa.string(), nullable=False),
        pa.field("valid_ns", pa.int64(), nullable=False),
        pa.field("known_ns", pa.int64(), nullable=False),
        pa.field("key", pa.string(), nullable=False),
        pa.field("payload", pa.string(), nullable=False),
    ]
)


class EvidenceError(ValueError):
    """Invalid or untrusted evidence, without echoing its private contents."""


def _ns(value):
    if type(value) is not int or not 0 <= value <= MAX_NS:
        raise EvidenceError("expected nonnegative int64 nanoseconds")
    return value


def _token(value, *, empty=False):
    if empty and value == "":
        return value
    if (
        not isinstance(value, str)
        or not _TOKEN.fullmatch(value)
        or _ADDRESS.search(value)
    ):
        raise EvidenceError("invalid opaque token")
    return value


def _label(value):
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= 160
        or not value.isascii()
        or any(ord(c) < 32 for c in value)
        or any(c in value for c in "<>\\/")
        or _ADDRESS.search(value)
    ):
        raise EvidenceError("invalid bounded method label")
    return value


def _fields(value, required, optional=()):
    if (
        not isinstance(value, dict)
        or not set(required) <= value.keys()
        or value.keys() - set(required) - set(optional)
    ):
        raise EvidenceError("unexpected or missing normalized fields")


def _number(value, *, nullable=False, positive=False):
    if nullable and value is None:
        return
    if not isinstance(value, str) or len(value) > 96 or not _DECIMAL.fullmatch(value):
        raise EvidenceError("quantity must be a bounded exact decimal string")
    if positive and Decimal(value) <= 0:
        raise EvidenceError("positive quantity required")


def _json_tree(value, depth=0, budget=None, *, string_limit=8192):
    if budget is None:
        budget = [8192]
    budget[0] -= 1
    if depth > 16 or budget[0] < 0:
        raise ResourceLimit("packet JSON work budget exceeded")
    if value is None or type(value) is bool:
        return
    if type(value) is int:
        if not -MAX_NS <= value <= MAX_NS:
            raise EvidenceError("JSON integer exceeds int64")
        return
    if isinstance(value, str):
        if len(value) > string_limit:
            raise ResourceLimit("packet string budget exceeded")
        return
    if isinstance(value, list):
        if len(value) > 1024:
            raise ResourceLimit("packet array budget exceeded")
        for item in value:
            _json_tree(item, depth + 1, budget)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or len(key) > 96:
                raise EvidenceError("invalid JSON field name")
            _json_tree(
                item,
                depth + 1,
                budget,
                string_limit=cohort_source.MAX_RESPONSE_BYTES
                if key == "native_body_utf8"
                else 8192,
            )
        return
    raise EvidenceError("only exact JSON values are permitted; floats are forbidden")


def _json(value):
    _json_tree(value)
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise EvidenceError("duplicate JSON field")
        result[key] = value
    return result


def _loads(raw):
    def invalid(_):
        raise EvidenceError("floating point and nonfinite JSON are forbidden")

    try:
        return json.loads(
            raw, object_pairs_hook=_pairs, parse_float=invalid, parse_constant=invalid
        )
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise EvidenceError("invalid packet JSON") from exc


def _source(source, evidence_class):
    if not isinstance(source, str) or source not in SOURCES:
        raise EvidenceError("unapproved source")
    expected = (
        "controlled"
        if source == "controlled"
        else "hypothetical"
        if source == "authorized-scenario"
        else "market"
    )
    if evidence_class != expected:
        raise EvidenceError("source and evidence class disagree")


def _actor(value, source):
    _token(value)
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", value):
        raise EvidenceError("bounded opaque protocol alias required")
    if source == "hyperliquid_forced" and value != "hlp-parent":
        raise PermissionDenied("native fill scope is restricted to the reviewed parent")


def _known(inner, outer, source):
    _ns(inner)
    if inner > outer or (source != "controlled" and inner != outer):
        raise EvidenceError("payload knowledge does not match the envelope")


def _native_body(p):
    if not {"native_body_utf8", "universe", "request_scope_sha256"} <= p.keys():
        raise EvidenceError(
            "real account requires original native response and reviewed scope"
        )
    if not isinstance(p["native_body_utf8"], str):
        raise EvidenceError("original native response must be UTF-8 text")
    try:
        raw = p["native_body_utf8"].encode("utf-8")
    except UnicodeError as exc:
        raise EvidenceError("invalid original UTF-8 source response") from exc
    if len(raw) > cohort_source.MAX_RESPONSE_BYTES:
        raise ResourceLimit("original native response byte limit exceeded")
    if hashlib.sha256(raw).hexdigest() != p["payload_sha256"]:
        raise EvidenceError("original native response byte hash mismatch")
    if not isinstance(p["request_scope_sha256"], str) or not _DIGEST.fullmatch(
        p["request_scope_sha256"]
    ):
        raise EvidenceError("native request-scope digest required")
    if not isinstance(p["universe"], dict) or len(p["universe"]) > 256:
        raise EvidenceError("invalid account universe")
    for coin, units in p["universe"].items():
        _token(coin)
        if not isinstance(units, list) or len(units) != 2:
            raise EvidenceError("invalid account unit mapping")
        for unit in units:
            _token(unit)
    document = _loads(raw)
    _json_tree(document)
    return raw, document


def _native_account(p, approved_scope):
    if p["status"] != "ok":
        return
    raw, document = _native_body(p)
    actual = cohort_source.decode_scoped_clearinghouse(
        raw,
        member_id=p["member_id"],
        dex=p["dex"],
        approved_scope=approved_scope,
        universe=p["universe"],
        sent_ns=p["sent_ns"],
        received_ns=p["received_ns"],
        receipt_seq=p["receipt_seq"],
        mode=p["mode"],
        revision_of=p["revision_of"],
    )
    if (
        actual.status != p["status"]
        or actual.source_ns != p["source_ns"]
        or actual.payload_sha256 != p["payload_sha256"]
        or len(actual.positions) != len(p["positions"])
        or any(
            any(
                getattr(position, field) != expected[field]
                for field in (
                    "coin",
                    "contract_id",
                    "signed_size",
                    "base_unit",
                    "liquidation_px",
                )
            )
            for position, expected in zip(actual.positions, p["positions"], strict=True)
        )
    ):
        raise EvidenceError("normalized account disagrees with native source")
    for position, native in zip(
        p["positions"], document["assetPositions"], strict=True
    ):
        if "margin_mode" in position:
            leverage = native["position"].get("leverage", {})
            if leverage.get("type") != position["margin_mode"]:
                raise EvidenceError("reported margin mode lacks native evidence")


def _controlled_native_scope(p):
    # A shape-validation descriptor only, never installed or used for market
    # permission/valuation. Its quote sentinel cannot become a mark or FX rate.
    return {
        "member_id": p["member_id"],
        "dexes": [p["dex"]],
        "role": "public_protocol_vault",
        "role_evidence_sha256": hashlib.sha256(
            b"authored-controlled-fixture"
        ).hexdigest(),
        "request_scope_sha256": p["request_scope_sha256"],
        "mode": p["mode"],
        "universe": {
            coin: [*units, "AUTHORED"] for coin, units in p["universe"].items()
        },
        "instrument_version": "authored",
    }


def _flow_member(p, source):
    venue, leg = p["venue"], p["leg"]
    if venue not in ("binance", "bybit") or leg not in ("spot", "perp"):
        raise EvidenceError("unsupported public sensor population")
    if source != "controlled" and source != venue + "_sensor":
        raise EvidenceError("sensor venue differs from source grant")
    family = "spot" if leg == "spot" else "um" if venue == "binance" else "linear"
    return flow.Member(
        venue + "-" + leg,
        source,
        venue,
        family,
        "BTCUSDT",
        leg,
        p["representation"],
        "BTC",
        "USDT",
        "BTC",
        "base" if leg == "spot" else "linear",
        flow.exact(1),
        0,
        MAX_NS,
        0,
        "fixed-btcusdt-public-all-trades",
        rpi_policy="all",
    )


def _validate(record, source):
    _fields(record, ("kind", "valid_ns", "known_ns", "key", "payload"))
    kind, valid, known, p = (
        record["kind"],
        _ns(record["valid_ns"]),
        _ns(record["known_ns"]),
        record["payload"],
    )
    _token(record["key"])
    if kind not in SOURCES[source] or not isinstance(p, dict):
        raise EvidenceError("unknown kind or kind outside source scope")
    _json_tree(p)
    if valid > known:
        raise EvidenceError("effective time exceeds packet availability")
    if kind == "roster":
        _fields(p, ("member_id", "dexes", "public"))
        _actor(p["member_id"], source)
        if type(p["public"]) is not bool or p["public"] is not True:
            raise PermissionDenied("personal/private wallet rosters are not admitted")
        if (
            not isinstance(p["dexes"], list)
            or not 1 <= len(p["dexes"]) <= cohort.MAX_DEXS
            or len(set(p["dexes"])) != len(p["dexes"])
        ):
            raise EvidenceError("invalid DEX population")
        for dex in p["dexes"]:
            _token(dex, empty=True)
        return (p["member_id"],)
    if kind == "membership":
        _fields(
            p,
            (
                "member_id",
                "effective_from_ns",
                "effective_to_ns",
                "known_ns",
                "revision",
                "state",
                "reason",
            ),
        )
        _actor(p["member_id"], source)
        _known(p["known_ns"], known, source)
        if _ns(p["effective_from_ns"]) != valid:
            raise EvidenceError("membership clock mismatch")
        if p["effective_to_ns"] is not None and _ns(p["effective_to_ns"]) <= valid:
            raise EvidenceError("empty membership interval")
        if p["state"] not in ("active", "inactive", "exited", "tombstone"):
            raise EvidenceError("invalid membership state")
        _token(p["revision"])
        _label(p["reason"])
        cohort.Membership(**p)
        return (p["member_id"], valid)
    if kind == "account":
        _fields(
            p,
            (
                "member_id",
                "dex",
                "source_ns",
                "sent_ns",
                "received_ns",
                "receipt_seq",
                "status",
                "positions",
                "source",
                "payload_sha256",
                "mode",
                "revision_of",
            ),
            ("native_body_utf8", "request_scope_sha256", "universe"),
        )
        _actor(p["member_id"], source)
        _token(p["dex"], empty=True)
        for field in ("sent_ns", "received_ns", "receipt_seq"):
            _ns(p[field])
        if p["source_ns"] is not None:
            _ns(p["source_ns"])
        if not p["sent_ns"] <= p["received_ns"] <= known or valid != p["sent_ns"]:
            raise EvidenceError("account receipt/envelope clocks disagree")
        if p["status"] not in (
            "ok",
            "failed",
            "malformed",
            "unknown_symbol",
            "unsupported_mode",
        ) or p["mode"] not in ("standard", "unified", "portfolio"):
            raise EvidenceError("unsupported account status/mode")
        if (
            p["source"] != source
            or not isinstance(p["payload_sha256"], str)
            or not _DIGEST.fullmatch(p["payload_sha256"])
        ):
            raise EvidenceError("invalid account source provenance")
        if p["revision_of"] is not None and (
            not isinstance(p["revision_of"], str)
            or not _DIGEST.fullmatch(p["revision_of"])
        ):
            raise EvidenceError("invalid correction reference")
        if (
            not isinstance(p["positions"], list)
            or len(p["positions"]) > 256
            or (p["status"] != "ok" and p["positions"])
        ):
            raise EvidenceError("invalid bounded positions")
        identities = set()
        for position in p["positions"]:
            _fields(
                position,
                ("coin", "contract_id", "signed_size", "base_unit", "liquidation_px"),
                ("margin_mode",),
            )
            for field in ("coin", "contract_id", "base_unit"):
                _token(position[field])
            identity = position["coin"], position["contract_id"]
            if identity in identities:
                raise EvidenceError("duplicate account position")
            identities.add(identity)
            _number(position["signed_size"])
            _number(position["liquidation_px"], nullable=True)
            if (
                position["liquidation_px"] is not None
                and Decimal(position["liquidation_px"]) < 0
            ):
                raise EvidenceError("reported threshold cannot be negative")
            if "margin_mode" in position and position["margin_mode"] not in (
                "isolated",
                "cross",
                "portfolio",
            ):
                raise EvidenceError("invalid reported margin mode")
        if p["status"] == "ok" and (source != "controlled" or "native_body_utf8" in p):
            _native_body(p)
            if source == "controlled":
                _native_account(p, _controlled_native_scope(p))
        return (p["member_id"], p["dex"], p["receipt_seq"])
    if kind == "mark":
        _fields(
            p,
            (
                "dex",
                "coin",
                "contract_id",
                "base_unit",
                "quote_unit",
                "price",
                "source_ns",
                "received_ns",
                "source",
                "version",
                "clock_domain",
            ),
        )
        for field in ("coin", "contract_id", "base_unit", "quote_unit", "version"):
            _token(p[field])
        _token(p["dex"], empty=True)
        _number(p["price"], positive=True)
        if (
            p["source"] != source
            or _ns(p["source_ns"]) != valid
            or not valid <= _ns(p["received_ns"]) <= known
            or p["clock_domain"] not in ("venue", "local_receipt")
        ):
            raise EvidenceError("mark source/clock mismatch")
        if p["clock_domain"] == "local_receipt" and valid != p["received_ns"]:
            raise EvidenceError("receipt mark clock mismatch")
        cohort.Mark(**p)
        return (p["dex"], p["coin"], p["contract_id"], valid)
    if kind == "forced":
        _fields(
            p,
            ("venue", "symbol", "base", "quote", "delivery", "message"),
            ("selector", "scope"),
        )
        venue = p["venue"]
        if venue not in ("binance", "bybit", "hyperliquid") or (
            source != "controlled" and source != venue + "_forced"
        ):
            raise EvidenceError("forced source/venue mismatch")
        for field in ("symbol", "base", "quote"):
            _token(p[field])
        if venue != "hyperliquid" and (p["symbol"], p["base"], p["quote"]) != (
            "BTCUSDT",
            "BTC",
            "USDT",
        ):
            raise EvidenceError("unreviewed forced instrument")
        _fields(
            p["delivery"],
            (
                "session",
                "sequence",
                "received_ns",
                "known_ns",
                "schema_version",
                "provenance",
            ),
        )
        for field in ("session", "schema_version", "provenance"):
            _token(p["delivery"][field])
        delivery = liquidations.Delivery(**p["delivery"])
        _known(delivery.known_ns, known, source)
        instrument = liquidations.Instrument(venue, p["symbol"], p["base"], p["quote"])
        forced_observations: tuple[liquidations.Observation, ...]
        if venue == "binance":
            if "scope" in p or "selector" not in p:
                raise EvidenceError("explicit Binance selector required")
            _fields(
                p["selector"],
                ("documented", "document_version", "effective"),
                ("effective_evidence",),
            )
            _token(p["selector"]["document_version"])
            if p["selector"].get("effective_evidence") is not None:
                _token(p["selector"]["effective_evidence"])
            forced_observations = (
                liquidations.binance_force_order(
                    p["message"],
                    instrument=instrument,
                    delivery=delivery,
                    selector=liquidations.BinanceSelector(**p["selector"]),
                ),
            )
        elif venue == "bybit":
            if "scope" in p or "selector" in p:
                raise EvidenceError("unexpected Bybit selector/scope")
            forced_observations = liquidations.bybit_all_liquidation(
                p["message"], instrument=instrument, delivery=delivery
            )
        else:
            if "scope" not in p or "selector" in p:
                raise EvidenceError("explicit protocol fill scope required")
            scope = p["scope"]
            _fields(
                scope,
                (
                    "label",
                    "accounts",
                    "start_ns",
                    "end_ns",
                    "max_records",
                    "aggregate_by_time",
                ),
            )
            _token(scope["label"])
            if (
                not isinstance(scope["accounts"], list)
                or not 1 <= len(scope["accounts"]) <= cohort.MAX_MEMBERS
            ):
                raise EvidenceError("invalid protocol fill population")
            for actor in scope["accounts"]:
                _actor(actor, source)
            if (
                type(scope["max_records"]) is not int
                or not 1 <= scope["max_records"] <= 1024
                or scope["aggregate_by_time"] is not False
            ):
                raise EvidenceError("invalid protocol fill bound")
            if not isinstance(p["message"], list):
                raise EvidenceError("scoped native fills must be a list")
            fills = []
            for pair in p["message"]:
                if not isinstance(pair, list) or len(pair) != 2:
                    raise EvidenceError("fill requires owner token and native object")
                _actor(pair[0], source)
                if pair[0] not in scope["accounts"]:
                    raise PermissionDenied("fill owner outside reviewed scope")
                owner = pair[0] if source == "controlled" else cohort.HLP_PARENT
                fills.append((owner, pair[1]))
            accounts = (
                frozenset(scope["accounts"])
                if source == "controlled"
                else frozenset((cohort.HLP_PARENT,))
            )
            forced_observations = liquidations.hyperliquid_fills(
                fills,
                instrument=instrument,
                delivery=delivery,
                scope=liquidations.FillScope(**{**scope, "accounts": accounts}),
            )
        if (
            not forced_observations
            or min(item.trade_ns for item in forced_observations) != valid
            or any(item.trade_ns > known for item in forced_observations)
        ):
            raise EvidenceError("forced batch event clock mismatch")
        return (venue, delivery.session, delivery.sequence)
    if kind == "scenario":
        _fields(
            p,
            (
                "scenario_id",
                "population",
                "instrument",
                "input_vintage",
                "cutoff_ns",
                "known_ns",
                "oi_base",
                "lots",
                "assumptions",
                "mark",
                "schedule",
                "grid",
            ),
        )
        for field in ("scenario_id", "population", "input_vintage"):
            _token(p[field])
        _known(p["known_ns"], known, source)
        if p["cutoff_ns"] != valid:
            raise EvidenceError("scenario cutoff mismatch")
        _fields(p["instrument"], ("venue", "symbol", "base", "quote"))
        for value in p["instrument"].values():
            _token(value)
        instrument = liquidations.Instrument(**p["instrument"])
        if (
            not isinstance(p["lots"], list)
            or len(p["lots"]) > 256
            or not isinstance(p["assumptions"], list)
            or not 1 <= len(p["assumptions"]) <= 16
        ):
            raise ResourceLimit("scenario work budget exceeded")
        for assumption in p["assumptions"]:
            _label(assumption)
        _number(p["oi_base"])
        lots = []
        for lot in p["lots"]:
            _fields(
                lot,
                (
                    "lot_id",
                    "side",
                    "created_ns",
                    "size_base",
                    "entry",
                    "collateral_quote",
                    "closing_reserve_rate",
                    "margin_mode",
                ),
            )
            _token(lot["lot_id"])
            for field in (
                "size_base",
                "entry",
                "collateral_quote",
                "closing_reserve_rate",
            ):
                _number(lot[field], nullable=field in ("entry", "collateral_quote"))
            lots.append(zones.ScenarioLot(**lot))
        zones.ScenarioInventory(
            **{
                k: p[k]
                for k in (
                    "scenario_id",
                    "population",
                    "cutoff_ns",
                    "known_ns",
                    "input_vintage",
                    "oi_base",
                )
            },
            instrument=instrument,
            lots=tuple(lots),
            assumptions=tuple(p["assumptions"]),
        )
        mark = None
        if p["mark"] is not None:
            _fields(p["mark"], ("price", "event_ns", "known_ns", "source"))
            _number(p["mark"]["price"], positive=True)
            _token(p["mark"]["source"])
            mark = zones.Mark(instrument=instrument, **p["mark"])
        schedule = p["schedule"]
        _fields(
            schedule,
            (
                "version",
                "known_ns",
                "valid_from_ns",
                "valid_until_ns",
                "tiers",
                "provenance",
            ),
        )
        _token(schedule["version"])
        _token(schedule["provenance"])
        if (
            not isinstance(schedule["tiers"], list)
            or not 1 <= len(schedule["tiers"]) <= 64
        ):
            raise ResourceLimit("scenario tier budget exceeded")
        tiers = []
        for tier in schedule["tiers"]:
            _fields(tier, ("lower", "upper", "rate", "deduction"))
            for field in tier:
                _number(tier[field], nullable=field == "upper")
            tiers.append(zones.MaintenanceTier(**tier))
        zones.TierSchedule(
            instrument=instrument,
            **{k: v for k, v in schedule.items() if k != "tiers"},
            tiers=tuple(tiers),
        )
        _fields(
            p["grid"],
            (
                "price_origin",
                "price_width",
                "price_count",
                "time_origin_ns",
                "time_step_ns",
            ),
        )
        for field in ("price_origin", "price_width"):
            _number(p["grid"][field])
        grid = zones.PriceTimeGrid(**p["grid"])
        if (
            grid.price_count > 1024
            or (mark is not None and mark.known_ns > p["known_ns"])
            or schedule["known_ns"] > p["known_ns"]
        ):
            raise EvidenceError("scenario grid or input knowledge fence exceeded")
        return (p["scenario_id"], valid)
    if kind == "print":
        _fields(
            p,
            (
                "venue",
                "leg",
                "representation",
                "clock",
                "received_ns",
                "evidence",
                "message",
            ),
        )
        _token(p["clock"])
        if p["evidence"] != "arrival_only" or _ns(p["received_ns"]) > known:
            raise EvidenceError("public sensor cannot claim native delivery")
        member = _flow_member(p, source)
        arguments = {
            "known_ns": known,
            "receive_ns": p["received_ns"],
            "clock": p["clock"],
            "provenance": source,
        }
        flow_observations: tuple[flow.Observation, ...] = (
            (flow_adapters.binance_sensor_trade(member, p["message"], **arguments),)
            if p["venue"] == "binance"
            else flow_adapters.bybit_sensor_trades(member, p["message"], **arguments)
        )
        if (
            not flow_observations
            or min(item.event_ns for item in flow_observations) != valid
            or any(item.event_ns > known for item in flow_observations)
        ):
            raise EvidenceError("sensor batch event clock mismatch")
        return (
            p["venue"],
            p["leg"],
            p["representation"],
            p["clock"],
            p["received_ns"],
            tuple(item.identity for item in flow_observations),
        )
    _fields(
        p,
        ("venue", "leg", "start_ns", "end_ns", "status", "procedure", "clock", "basis"),
    )
    if (
        p["venue"] not in ("binance", "bybit")
        or p["leg"] not in ("spot", "perp")
        or (source != "controlled" and source != p["venue"] + "_sensor")
    ):
        raise EvidenceError("coverage population mismatch")
    _token(p["procedure"])
    _token(p["clock"])
    if _ns(p["start_ns"]) != valid or _ns(p["end_ns"]) > known:
        raise EvidenceError("coverage interval not yet known")
    flow.Coverage(
        "public-btcusdt",
        p["start_ns"],
        p["end_ns"],
        known,
        p["status"],
        p["procedure"],
        source,
        p["basis"],
        p["clock"],
    )
    return (p["venue"], p["leg"], p["basis"], p["clock"], valid, p["end_ns"])


class _Grains:
    def __init__(self):
        self.keys = {}
        self.grains = {}
        self.revisions = {}
        self.actors = {}
        self.dexes = {}

    def add(self, record, source):
        try:
            grain = (source, record["kind"], _validate(record, source))
        except (KeyError, TypeError, AttributeError, OverflowError) as exc:
            raise EvidenceError("malformed normalized source record") from exc
        payload = record["payload"]
        actors = self.actors.setdefault(source, set())
        dexes = self.dexes.setdefault(source, set())
        if "member_id" in payload:
            actors.add(payload["member_id"])
        if record["kind"] == "roster":
            dexes.update(payload["dexes"])
        elif record["kind"] in ("account", "mark"):
            dexes.add(payload["dex"])
        if len(actors) > cohort.MAX_MEMBERS or len(dexes) > cohort.MAX_DEXS:
            raise ResourceLimit("protocol population budget exceeded")
        key = (source, record["kind"], record["key"])
        if key in self.keys and self.keys[key] != grain:
            raise EvidenceError("record key aliases different grains")
        if grain in self.grains and self.grains[grain] != key:
            raise EvidenceError("one grain cannot have multiple key aliases")
        if grain in self.revisions and record["known_ns"] <= self.revisions[grain]:
            raise EvidenceError("duplicate, conflicting or nonmonotonic revision")
        if grain in self.revisions and record["kind"] in ("account", "forced", "print"):
            raise EvidenceError("immutable source receipt cannot be revised in place")
        self.keys[key] = grain
        self.grains[grain] = key
        self.revisions[grain] = record["known_ns"]


def encode_packet(
    packet_id: str,
    records: Iterable[dict],
    *,
    source: str,
    evidence_class: str,
    rights_reference: str,
    expires_ns: int,
) -> tuple[pa.Buffer, dict]:
    """Pure bounded codec -> (Arrow Buffer, immutable-publication metadata).

    No permission or filesystem side effect. Controlled output is software QA,
    not an import authority. Real imports must use store_packet, not this codec.
    """
    _token(packet_id)
    _token(rights_reference)
    _source(source, evidence_class)
    _ns(expires_ns)
    if source == "controlled" and rights_reference != "authored-controlled-fixture":
        raise PermissionDenied("controlled codec requires authored fixture provenance")
    rows: list[dict] = []
    decoded, kinds, digest, grains = 0, set(), hashlib.sha256(), _Grains()
    first, last, first_known, last_known = MAX_NS, 0, MAX_NS, 0
    for record in records:
        if len(rows) >= MAX_ROWS:
            raise ResourceLimit("packet row budget exceeded")
        grains.add(record, source)
        text = json.dumps(
            record["payload"],
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
        size = len(text.encode())
        decoded += size + 256
        if size > MAX_ROW_BYTES or decoded > MAX_DECODED_BYTES:
            raise ResourceLimit("packet decoded byte budget exceeded")
        if record["known_ns"] >= expires_ns or record["valid_ns"] == MAX_NS:
            raise EvidenceError("packet clocks exceed retention")
        row = {**record, "payload": text}
        rows.append(row)
        digest.update(
            (
                json.dumps(
                    row, sort_keys=True, separators=(",", ":"), ensure_ascii=True
                )
                + "\n"
            ).encode()
        )
        kinds.add(record["kind"])
        first = min(first, record["valid_ns"])
        last = max(last, record["valid_ns"])
        first_known = min(first_known, record["known_ns"])
        last_known = max(last_known, record["known_ns"])
    if not rows:
        raise EvidenceError("empty packet")
    sink = pa.BufferOutputStream()
    pq.write_table(
        pa.Table.from_pylist(rows, schema=ENVELOPE),
        sink,
        compression="zstd",
        row_group_size=64,
        use_dictionary=False,
        write_statistics=True,
    )
    buffer = sink.getvalue()
    if buffer.size > MAX_COMPRESSED_BYTES:
        raise ResourceLimit("packet compressed byte budget exceeded")
    meta = {
        "schema": SCHEMA_VERSION,
        "packet_id": packet_id,
        "source": source,
        "evidence_class": evidence_class,
        "rights_reference": rights_reference,
        "expires_ns": expires_ns,
        "exposure": "private-aggregate-only",
        "kinds": sorted(kinds),
        "rows": len(rows),
        "decoded_bytes": decoded,
        "start_ns": first,
        "end_ns": last + 1,
        "min_known_ns": first_known,
        "max_known_ns": last_known,
        "logical_sha256": digest.hexdigest(),
        "parquet_sha256": hashlib.sha256(buffer).hexdigest(),
    }
    return buffer, meta


def _private_root(root):
    info = root.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise PermissionDenied("evidence catalog must be operator-owned and mode 0700")


def _private_bytes(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise PermissionDenied("operator input must be owned, private and regular")
        if info.st_size > limit:
            raise ResourceLimit("operator input byte budget exceeded")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            data = handle.read(limit + 1)
        if len(data) > limit:
            raise ResourceLimit("operator input byte budget exceeded")
        after = os.fstat(fd)
        if (info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
        ):
            raise EvidenceError("operator input changed while reading")
        return data
    finally:
        os.close(fd)


def _put_bytes(writer, content, meta):
    root = writer._catalog.root
    size = len(content)
    admit_space(root, size * 2 + 1024 * 1024, size)
    fd, name = tempfile.mkstemp(prefix=".evidence-", dir=root)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        writer._check()
        admit_space(root, size + 1024 * 1024, size)
        return writer.put(Path(name), meta)
    finally:
        Path(name).unlink(missing_ok=True)


def _protocol_roster(scope):
    roster = scope.get("protocol_roster")
    if roster is None:
        return {"hlp-parent": {"member_id": "hlp-parent", "dexes": [""]}}
    if not isinstance(roster, list) or not 1 <= len(roster) <= cohort.MAX_MEMBERS:
        raise PermissionDenied("invalid approved protocol population")
    actors, hashes, dexes = {}, set(), set()
    instruments: dict[tuple[str, str], tuple[tuple[str, ...], str]] = {}
    for descriptor in roster:
        _fields(
            descriptor,
            (
                "member_id",
                "dexes",
                "role",
                "role_evidence_sha256",
                "request_scope_sha256",
                "mode",
                "universe",
                "instrument_version",
            ),
        )
        actor = descriptor["member_id"]
        _actor(actor, "hyperliquid_hlp")
        if actor in actors or descriptor["role"] not in (
            "public_protocol_parent",
            "public_protocol_vault",
        ):
            raise PermissionDenied("duplicate or non-public protocol role")
        if descriptor["mode"] not in ("standard", "unified", "portfolio"):
            raise PermissionDenied("unreviewed protocol account mode")
        _token(descriptor["instrument_version"])
        for field in ("role_evidence_sha256", "request_scope_sha256"):
            if not isinstance(descriptor[field], str) or not _DIGEST.fullmatch(
                descriptor[field]
            ):
                raise PermissionDenied(
                    "audited protocol role and request-scope digests required"
                )
        if descriptor["request_scope_sha256"] in hashes:
            raise PermissionDenied("protocol aliases cannot duplicate a request scope")
        hashes.add(descriptor["request_scope_sha256"])
        allowed = descriptor["dexes"]
        if (
            not isinstance(allowed, list)
            or not 1 <= len(allowed) <= cohort.MAX_DEXS
            or any(not isinstance(dex, str) for dex in allowed)
            or len(set(allowed)) != len(allowed)
        ):
            raise PermissionDenied("invalid approved DEX population")
        for dex in allowed:
            _token(dex, empty=True)
        dexes.update(allowed)
        universe = descriptor["universe"]
        if not isinstance(universe, dict) or not 1 <= len(universe) <= 256:
            raise PermissionDenied(
                "bounded independently reviewed instrument table required"
            )
        contracts = set()
        for coin, units in universe.items():
            _token(coin)
            if not isinstance(units, list) or len(units) != 3:
                raise PermissionDenied(
                    "reviewed contract/base/native-quote triple required"
                )
            for unit in units:
                _token(unit)
            if units[0] in contracts:
                raise PermissionDenied("instrument aliases duplicate a contract")
            contracts.add(units[0])
            for dex in allowed:
                identity, definition = (
                    (dex, coin),
                    (tuple(units), descriptor["instrument_version"]),
                )
                if identity in instruments and instruments[identity] != definition:
                    raise PermissionDenied("conflicting reviewed instrument metadata")
                instruments[identity] = definition
        actors[actor] = descriptor
    if len(dexes) > cohort.MAX_DEXS:
        raise PermissionDenied("approved cohort exceeds total DEX bound")
    return actors


def _scope(scope, root):
    _fields(
        scope,
        (
            "id",
            "source",
            "evidence_class",
            "rights_reference",
            "population",
            "kinds",
            "start_ns",
            "end_ns",
            "expires_ns",
            "review_expires_ns",
            "destination_root",
            "purpose",
            "exposure",
            "status",
            "dossier_sha256",
            "max_rows",
            "max_bytes",
            "coverage_procedures",
        ),
        ("protocol_roster",),
    )
    for field in ("id", "rights_reference", "population"):
        _token(scope[field])
    _source(scope["source"], scope["evidence_class"])
    if (
        scope["source"] == "controlled"
        or scope["status"] != "approved"
        or scope["purpose"]
        not in ("private_local_research", "private_public_protocol_cohort")
        or scope["exposure"] != "private-aggregate-only"
    ):
        raise PermissionDenied("no approved external private research rights")
    if scope["destination_root"] != str(root):
        raise PermissionDenied("rights destination differs from catalog")
    for field in ("start_ns", "end_ns", "expires_ns", "review_expires_ns"):
        _ns(scope[field])
    if scope["start_ns"] >= scope["end_ns"]:
        raise EvidenceError("empty authorized interval")
    if time.time_ns() >= min(scope["expires_ns"], scope["review_expires_ns"]):
        raise PermissionExpired("evidence rights or review have expired")
    if (
        not isinstance(scope["kinds"], list)
        or not scope["kinds"]
        or any(not isinstance(kind, str) for kind in scope["kinds"])
        or len(set(scope["kinds"])) != len(scope["kinds"])
        or not set(scope["kinds"]) <= SOURCES[scope["source"]]
    ):
        raise PermissionDenied("unapproved source product scope")
    expanded = scope["purpose"] == "private_public_protocol_cohort"
    if expanded and (
        scope["source"] != "hyperliquid_hlp" or "protocol_roster" not in scope
    ):
        raise PermissionDenied(
            "cohort purpose requires independently reviewed protocol roster"
        )
    expected = (
        "public-protocol-cohort"
        if expanded
        else "hlp-parent"
        if scope["source"] in ("hyperliquid_hlp", "hyperliquid_forced")
        else "BTCUSDT"
    )
    if scope["source"] != "authorized-scenario" and scope["population"] != expected:
        raise PermissionDenied("unreviewed population")
    if "protocol_roster" in scope and scope["source"] != "hyperliquid_hlp":
        raise PermissionDenied(
            "protocol authority cannot be transferred to another source"
        )
    if scope["source"] == "hyperliquid_hlp":
        actors = _protocol_roster(scope)
        if not expanded and (
            set(actors) != {"hlp-parent"} or actors["hlp-parent"]["dexes"] != [""]
        ):
            raise PermissionDenied(
                "default protocol scope remains the literal parent/default DEX"
            )
        if {"account", "mark"}.intersection(
            scope["kinds"]
        ) and "protocol_roster" not in scope:
            raise PermissionDenied(
                "account and mark products require reviewed mode/instrument metadata"
            )
    if not isinstance(scope["dossier_sha256"], str) or not _DIGEST.fullmatch(
        scope["dossier_sha256"]
    ):
        raise PermissionDenied("external rights dossier digest required")
    for field, maximum in (("max_rows", MAX_ROWS), ("max_bytes", MAX_DECODED_BYTES)):
        if type(scope[field]) is not int or not 1 <= scope[field] <= maximum:
            raise ResourceLimit("invalid authorized resource ceiling")
    if (
        not isinstance(scope["coverage_procedures"], list)
        or len(scope["coverage_procedures"]) > 16
    ):
        raise EvidenceError("invalid coverage procedure allowlist")
    for procedure in scope["coverage_procedures"]:
        _token(procedure)


def authorize(catalog, config_path):
    """Install separately reviewed operator configuration; never packet assertions."""
    _private_root(catalog.root)
    config = _loads(_private_bytes(Path(config_path), 64 * 1024))
    if not isinstance(config, dict) or not isinstance(config.get("dossier"), str):
        raise PermissionDenied("separate external rights dossier required")
    dossier_path = Path(config["dossier"])
    if not dossier_path.is_absolute():
        dossier_path = Path(config_path).absolute().parent / dossier_path
    dossier = _private_bytes(dossier_path, 1024 * 1024)
    if not dossier or hashlib.sha256(dossier).hexdigest() != config.get(
        "dossier_sha256"
    ):
        raise PermissionDenied("external rights dossier does not match reviewed digest")
    scope = {k: v for k, v in config.items() if k != "dossier"}
    if "protocol_roster" in scope:
        if (
            not isinstance(scope["protocol_roster"], list)
            or len(scope["protocol_roster"]) > cohort.MAX_MEMBERS
        ):
            raise PermissionDenied("invalid reviewed protocol roster")
        reviewed = []
        for item in scope["protocol_roster"]:
            if not isinstance(item, dict) or not isinstance(
                item.get("role_evidence"), str
            ):
                raise PermissionDenied("separate protocol role dossier required")
            role_path = Path(item["role_evidence"])
            if not role_path.is_absolute():
                role_path = Path(config_path).absolute().parent / role_path
            raw = _private_bytes(role_path, 64 * 1024)
            if hashlib.sha256(raw).hexdigest() != item.get("role_evidence_sha256"):
                raise PermissionDenied("protocol role dossier digest mismatch")
            descriptor = {k: v for k, v in item.items() if k != "role_evidence"}
            content_fields = {
                k: v for k, v in descriptor.items() if k != "role_evidence_sha256"
            }
            document = _loads(raw)
            _fields(document, content_fields, ("evidence_reference",))
            if "evidence_reference" in document:
                _token(document["evidence_reference"])
            if {k: document[k] for k in content_fields} != content_fields:
                raise PermissionDenied(
                    "protocol mode/units/scope differ from reviewed role dossier"
                )
            reviewed.append(descriptor)
        scope["protocol_roster"] = reviewed
    _scope(scope, catalog.root)
    content = _json(scope).encode()
    with catalog.writer("authorize-evidence") as writer:
        current = writer.current
        facts = dict(current.facts) if current else {}
        key = "evidence-rights:" + scope["id"]
        if key in facts:
            raise PermissionDenied(
                "grant IDs are immutable; new review requires a new ID"
            )
        facts[key] = _put_bytes(
            writer, content, {"schema": RIGHTS_VERSION, "scope": scope}
        )
        return writer.publish(facts, dict(current.context) if current else {})


def _grant(catalog, bundle, reference, source, check):
    matches = []
    for key, fact in bundle.facts.items():
        if (
            key.startswith("evidence-rights:")
            and fact.meta.get("schema") == RIGHTS_VERSION
        ):
            scope = fact.meta.get("scope", {})
            if not isinstance(scope, dict):
                raise EvidenceError("invalid immutable rights scope")
            if (
                scope.get("rights_reference") == reference
                and scope.get("source") == source
            ):
                matches.append((key, fact, scope))
    if len(matches) != 1:
        raise PermissionDenied(
            "exactly one separately installed source grant is required"
        )
    key, fact, scope = matches[0]
    _scope(scope, catalog.root)
    if key != "evidence-rights:" + scope["id"] or fact.size > 64 * 1024:
        raise EvidenceError("invalid evidence grant identity")
    path = _verified_path(catalog, fact, check)
    if _loads(path.read_bytes()) != scope:
        raise EvidenceError("grant metadata differs from immutable authority")
    return key, fact, scope


def _admit_meta(meta, scope):
    if (
        meta["source"] != scope["source"]
        or meta["evidence_class"] != scope["evidence_class"]
        or not set(meta["kinds"]) <= set(scope["kinds"])
        or meta["start_ns"] < scope["start_ns"]
        or meta["end_ns"] > scope["end_ns"]
        or meta["expires_ns"] > min(scope["expires_ns"], scope["review_expires_ns"])
        or meta["rows"] > scope["max_rows"]
        or meta["decoded_bytes"] > scope["max_bytes"]
    ):
        raise PermissionDenied("packet exceeds its independent source grant")


def _admit_record(record, scope, *, actors=None):
    p = record["payload"]
    if scope["source"] == "hyperliquid_hlp":
        if actors is None:
            actors = _protocol_roster(scope)
        if record["kind"] in ("roster", "membership", "account"):
            descriptor = actors.get(p["member_id"])
            if descriptor is None:
                raise PermissionDenied("protocol alias is not independently approved")
            if record["kind"] == "roster" and set(p["dexes"]) != set(
                descriptor["dexes"]
            ):
                raise PermissionDenied("packet roster differs from approved DEX scope")
            if record["kind"] == "account":
                if p["dex"] not in descriptor["dexes"] or p["mode"] != descriptor.get(
                    "mode"
                ):
                    raise PermissionDenied(
                        "account DEX/mode exceeds reviewed protocol scope"
                    )
                if p["status"] == "ok":
                    if (
                        p.get("request_scope_sha256")
                        != descriptor["request_scope_sha256"]
                    ):
                        raise PermissionDenied(
                            "account request scope differs from independent approval"
                        )
                    expected_universe = {
                        coin: units[:2]
                        for coin, units in descriptor["universe"].items()
                    }
                    if p.get("universe") != expected_universe:
                        raise PermissionDenied(
                            "account instrument units differ from reviewed metadata"
                        )
                    _native_account(p, descriptor)
        elif record["kind"] == "mark":
            approved = any(
                p["dex"] in item["dexes"]
                and item.get("universe", {}).get(p["coin"])
                == [p["contract_id"], p["base_unit"], p["quote_unit"]]
                and item.get("instrument_version") == p["version"]
                for item in actors.values()
            )
            if not approved:
                raise PermissionDenied(
                    "mark units/version lack independent protocol metadata"
                )
    if record["kind"] == "scenario" and p["population"] != scope["population"]:
        raise PermissionDenied("scenario population differs from reviewed scope")
    if (
        record["kind"] == "flow_coverage"
        and p["status"] == "full"
        and p["procedure"] not in scope["coverage_procedures"]
    ):
        raise PermissionDenied(
            "full coverage requires independently reviewed procedure"
        )
    if record["kind"] == "forced" and p["venue"] == "hyperliquid":
        if (
            p["scope"]["accounts"] != ["hlp-parent"]
            or p["scope"]["start_ns"] < scope["start_ns"]
            or p["scope"]["end_ns"] > scope["end_ns"]
        ):
            raise PermissionDenied(
                "native protocol fills exceed granted population/window"
            )
    times = []
    if record["kind"] == "account" and p["source_ns"] is not None:
        times.append(p["source_ns"])
    elif record["kind"] == "flow_coverage":
        times.append(p["end_ns"] - 1)
    elif record["kind"] in ("print", "forced") and p["venue"] == "bybit":
        times.extend(_ns(item["T"]) * 1_000_000 for item in p["message"]["data"])
    if any(not scope["start_ns"] <= timestamp < scope["end_ns"] for timestamp in times):
        raise PermissionDenied("native batch or source clock exceeds granted interval")


def store_packet(
    writer: Writer,
    packet_id: str,
    records: Iterable[dict],
    *,
    source: str,
    evidence_class: str,
    rights_reference: str,
    expires_ns: int,
) -> Fact:
    """Validate and store one production packet; caller merges/publishes its Fact."""
    writer._check()
    _source(source, evidence_class)
    if source == "controlled":
        raise PermissionDenied("external importer cannot publish controlled evidence")
    catalog = writer._catalog
    _private_root(catalog.root)
    current = writer.current
    if current is None or current.context.get("test_only"):
        raise PermissionDenied(
            "production packet requires a production rights publication"
        )
    rights_key, rights, scope = _grant(
        catalog, current, rights_reference, source, writer._check
    )
    actors = _protocol_roster(scope) if source == "hyperliquid_hlp" else None
    buffer, meta = encode_packet(
        packet_id,
        records,
        source=source,
        evidence_class=evidence_class,
        rights_reference=rights_reference,
        expires_ns=expires_ns,
    )
    _admit_meta(meta, scope)
    if meta["max_known_ns"] > time.time_ns():
        raise EvidenceError("production packet claims future availability")
    if time.time_ns() >= expires_ns:
        raise PermissionExpired("packet retention has expired")
    meta.update(rights_key=rights_key, rights_sha256=rights.sha256)
    new_rows = list(_buffer_records(buffer))
    for record in new_rows:
        _admit_record(record, scope, actors=actors)
    prior = current.facts.get("evidence:" + packet_id)
    if prior is not None:
        old = _meta(prior, "evidence:" + packet_id)
        if (
            old.get("source") != source
            or old.get("rights_sha256") != rights.sha256
            or expires_ns > old.get("expires_ns", 0)
        ):
            raise PermissionDenied(
                "packet replacement cannot change authority or revive expiry"
            )
        if time.time_ns() >= old["expires_ns"]:
            raise PermissionExpired("expired packet cannot be revived")
        if (
            old.get("parquet_sha256") == meta["parquet_sha256"]
            and old.get("expires_ns") == expires_ns
        ):
            _verified_path(catalog, prior, writer._check)
            return prior
        old_rows = list(_scan(catalog, prior, writer._check, _ScanBudget()))
        if len(new_rows) <= len(old_rows) or new_rows[: len(old_rows)] != old_rows:
            raise EvidenceError(
                "packet revisions must retain their immutable prior prefix"
            )
        if any(
            row["known_ns"] <= old["max_known_ns"] for row in new_rows[len(old_rows) :]
        ):
            raise EvidenceError("packet additions must advance knowledge monotonically")
    # Cross-packet aliases cannot create a second copy of the same source grain.
    grains, budget = _Grains(), _ScanBudget()
    for key, fact in current.facts.items():
        if (
            key.startswith("evidence:")
            and key != "evidence:" + packet_id
            and fact.meta.get("source") == source
        ):
            for _ in _scan(catalog, fact, writer._check, budget, grains=grains):
                pass
    for record in new_rows:
        grains.add(record, source)
    writer._check()
    _scope(scope, catalog.root)
    return _put_bytes(writer, buffer, meta)


def _verified_path(catalog, fact, check, *, deadline=None):
    check()
    remaining = getattr(check, "remaining_seconds", None)
    timeout = min(8.0, remaining()) if callable(remaining) else 8.0
    if deadline is not None:
        timeout = min(timeout, deadline - time.monotonic())
    if timeout <= 0:
        raise ResourceLimit("evidence verification deadline exceeded")

    def cancel():
        check()
        return False

    return catalog.path(fact, timeout=timeout, cancel=cancel)


class _ScanBudget:
    def __init__(self):
        self.compressed = 0
        self.decoded = 0
        self.rows = 0
        self.packets = 0
        self.deadline = time.monotonic() + 8

    def check(self, check):
        check()
        if time.monotonic() >= self.deadline:
            raise ResourceLimit("evidence scan deadline exceeded")


def _buffer_records(buffer):
    for batch in pq.ParquetFile(pa.BufferReader(buffer)).iter_batches(batch_size=64):
        for row in batch.to_pylist():
            row["payload"] = _loads(row["payload"])
            yield row


def _scan(catalog, fact, check, budget, *, grains=None):
    budget.check(check)
    budget.compressed += fact.size
    budget.packets += 1
    if budget.compressed > MAX_COMPRESSED_BYTES or budget.packets > MAX_PACKETS:
        raise ResourceLimit("evidence compressed scan budget exceeded")
    path = _verified_path(catalog, fact, check, deadline=budget.deadline)
    with pq.ParquetFile(
        path,
        memory_map=False,
        pre_buffer=False,
        thrift_string_size_limit=MAX_ROW_BYTES,
        thrift_container_size_limit=MAX_ROWS,
    ) as parquet:
        if not parquet.schema_arrow.equals(ENVELOPE, check_metadata=False):
            raise EvidenceError("typed evidence envelope schema mismatch")
        physical = parquet.metadata
        rows = physical.num_rows
        decoded = sum(
            physical.row_group(i).total_byte_size
            for i in range(physical.num_row_groups)
        )
        budget.rows += rows
        budget.decoded += decoded
        if (
            rows > MAX_ROWS
            or rows != fact.meta.get("rows")
            or budget.rows > MAX_SCAN_ROWS
            or budget.decoded > MAX_DECODED_BYTES
        ):
            raise ResourceLimit("evidence decoded scan budget exceeded")
        total, logical, actual_decoded = 0, hashlib.sha256(), 0
        if grains is None:
            grains = _Grains()
        first, last, first_known, last_known, kinds = MAX_NS, 0, MAX_NS, 0, set()
        for batch in parquet.iter_batches(batch_size=64, use_threads=False):
            budget.check(check)
            if batch.nbytes > MAX_DECODED_BYTES:
                raise ResourceLimit("evidence decoded batch budget exceeded")
            for row in batch.to_pylist():
                budget.check(check)
                if (
                    not isinstance(row["payload"], str)
                    or len(row["payload"].encode()) > MAX_ROW_BYTES
                ):
                    raise ResourceLimit("evidence row byte budget exceeded")
                actual_decoded += len(row["payload"].encode()) + 256
                logical.update(
                    (
                        json.dumps(
                            row,
                            sort_keys=True,
                            separators=(",", ":"),
                            ensure_ascii=True,
                        )
                        + "\n"
                    ).encode()
                )
                row["payload"] = _loads(row["payload"])
                grains.add(row, fact.meta["source"])
                total += 1
                first = min(first, row["valid_ns"])
                last = max(last, row["valid_ns"])
                first_known = min(first_known, row["known_ns"])
                last_known = max(last_known, row["known_ns"])
                kinds.add(row["kind"])
                yield row
        if (
            total != rows
            or logical.hexdigest() != fact.meta.get("logical_sha256")
            or actual_decoded != fact.meta.get("decoded_bytes")
        ):
            raise EvidenceError("evidence logical metadata mismatch")
        if (first, last + 1, first_known, last_known, sorted(kinds)) != (
            fact.meta.get("start_ns"),
            fact.meta.get("end_ns"),
            fact.meta.get("min_known_ns"),
            fact.meta.get("max_known_ns"),
            fact.meta.get("kinds"),
        ):
            raise EvidenceError("evidence time window or kind inventory mismatch")


def _meta(fact, key):
    meta = fact.meta
    required = (
        "schema",
        "packet_id",
        "source",
        "evidence_class",
        "rights_reference",
        "expires_ns",
        "exposure",
        "kinds",
        "rows",
        "decoded_bytes",
        "start_ns",
        "end_ns",
        "min_known_ns",
        "max_known_ns",
        "logical_sha256",
        "parquet_sha256",
    )
    _fields(meta, required, ("rights_key", "rights_sha256"))
    _source(meta["source"], meta["evidence_class"])
    _token(meta["packet_id"])
    _token(meta["rights_reference"])
    if (
        meta["schema"] != SCHEMA_VERSION
        or meta["exposure"] != "private-aggregate-only"
        or key != "evidence:" + meta["packet_id"]
        or meta["parquet_sha256"] != fact.sha256
    ):
        raise EvidenceError("evidence fact identity/provenance mismatch")
    for field in ("start_ns", "end_ns", "min_known_ns", "max_known_ns", "expires_ns"):
        _ns(meta[field])
    if (
        meta["start_ns"] >= meta["end_ns"]
        or meta["min_known_ns"] > meta["max_known_ns"]
        or meta["max_known_ns"] >= meta["expires_ns"]
    ):
        raise EvidenceError("invalid evidence metadata clocks")
    if (
        not isinstance(meta["kinds"], list)
        or not meta["kinds"]
        or any(not isinstance(kind, str) for kind in meta["kinds"])
        or len(set(meta["kinds"])) != len(meta["kinds"])
        or not set(meta["kinds"]) <= SOURCES[meta["source"]]
    ):
        raise EvidenceError("invalid evidence kind inventory")
    for field, maximum in (("rows", MAX_ROWS), ("decoded_bytes", MAX_DECODED_BYTES)):
        if type(meta[field]) is not int or not 1 <= meta[field] <= maximum:
            raise ResourceLimit("evidence metadata budget exceeded")
    if time.time_ns() >= meta["expires_ns"]:
        raise PermissionExpired("packet retention expired at actual read time")
    return meta


def read_records(
    catalog: Catalog,
    bundle: Bundle,
    request,
    check: Callable[[], None],
    *,
    kinds: tuple[str, ...],
) -> Iterator[dict]:
    """Yield private validated inputs; project only domain aggregates, never these rows.

    Membership history and panel predecessors are deliberately not start-window
    filtered. Late account corrections retain their causal predecessor for panel().
    All selected bytes are verified before scanning, under the caller's live pin.
    """
    if not isinstance(kinds, tuple) or not kinds or not set(kinds) <= set(KINDS):
        raise EvidenceError("unsupported requested evidence kinds")
    for field in ("known_ns", "valid_ns", "start_ns"):
        _ns(getattr(request, field))
    budget, grains, accepted = _ScanBudget(), _Grains(), []
    expiry = MAX_NS
    controlled = (
        bundle.context.get("test_only") is True
        and bundle.context.get("evidence_class") == "controlled"
    )
    for key, fact in sorted(bundle.facts.items()):
        budget.check(check)
        if not key.startswith("evidence:"):
            continue
        inventory = fact.meta.get("kinds")
        if not isinstance(inventory, list) or any(
            not isinstance(kind, str) for kind in inventory
        ):
            raise EvidenceError("invalid evidence kind inventory")
        if not set(kinds).intersection(inventory):
            continue
        _private_root(catalog.root)
        if controlled and any(
            item.meta.get("evidence_class") != "controlled"
            for item in bundle.facts.values()
        ):
            raise PermissionDenied("test evidence must be segregated from market facts")
        meta = _meta(fact, key)
        if meta["source"] == "controlled":
            if (
                not controlled
                or meta["rights_reference"] != "authored-controlled-fixture"
            ):
                raise PermissionDenied("controlled packets are not production evidence")
            scope = None
        else:
            rights_key, rights, scope = _grant(
                catalog, bundle, meta["rights_reference"], meta["source"], check
            )
            actors = (
                _protocol_roster(scope) if meta["source"] == "hyperliquid_hlp" else None
            )
            if (
                meta.get("rights_key") != rights_key
                or meta.get("rights_sha256") != rights.sha256
            ):
                raise PermissionDenied("packet lacks its immutable import authority")
            _admit_meta(meta, scope)
        if (
            not set(kinds).intersection(meta["kinds"])
            or meta["min_known_ns"] > request.known_ns
        ):
            continue
        expiry = min(expiry, meta["expires_ns"])
        if scope is not None:
            expiry = min(expiry, scope["expires_ns"], scope["review_expires_ns"])
        # Complete validation before yielding prevents a corrupt suffix from being
        # hidden by a projector that stops after its first interesting row.
        for record in _scan(catalog, fact, check, budget, grains=grains):
            if scope is not None:
                _admit_record(record, scope, actors=actors)
            if record["kind"] not in kinds or record["known_ns"] > request.known_ns:
                continue
            p, kind = record["payload"], record["kind"]
            if kind == "account":
                eligible = p["sent_ns"] <= request.valid_ns or (
                    p["revision_of"] is not None
                    and p["source_ns"] is not None
                    and p["source_ns"] <= request.valid_ns
                )
            elif kind in ("forced", "print", "flow_coverage"):
                eligible = record["valid_ns"] < request.valid_ns
            else:
                eligible = record["valid_ns"] <= request.valid_ns
            if eligible:
                record.update(
                    source=meta["source"],
                    evidence_class=meta["evidence_class"],
                    fact_sha256=fact.sha256,
                )
                accepted.append(record)
    for record in accepted:
        budget.check(check)
        if time.time_ns() >= expiry:
            raise PermissionExpired("evidence rights expired during read")
        yield record


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Private source-specific offline evidence administration; no network or wallet lookup"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    permission = subparsers.add_parser(
        "authorize", help="install separately reviewed private rights configuration"
    )
    permission.add_argument("--root", required=True, type=Path)
    permission.add_argument("--config", required=True, type=Path)
    ingest = subparsers.add_parser(
        "import", help="import bounded normalized source JSON under an installed grant"
    )
    ingest.add_argument("--root", required=True, type=Path)
    ingest.add_argument("--packet", required=True, type=Path)
    ingest.add_argument("--grant", required=True)
    args = parser.parse_args(argv)
    catalog = Catalog(args.root)
    try:
        if args.command == "authorize":
            result = authorize(catalog, args.config)
        else:
            _private_root(catalog.root)
            packet = _loads(_private_bytes(args.packet, MAX_DECODED_BYTES))
            _fields(packet, ("packet_id", "records", "expires_ns"))
            if not isinstance(packet["records"], list):
                raise EvidenceError("packet records must be an array")
            _token(args.grant)
            with catalog.writer("import-evidence") as writer:
                current = writer.current
                if current is None:
                    raise PermissionDenied("operator grant is not installed")
                right = current.facts.get("evidence-rights:" + args.grant)
                if right is None:
                    raise PermissionDenied("operator grant is not installed")
                scope = right.meta.get("scope", {})
                fact = store_packet(
                    writer,
                    packet["packet_id"],
                    packet["records"],
                    source=scope.get("source"),
                    evidence_class=scope.get("evidence_class"),
                    rights_reference=scope.get("rights_reference"),
                    expires_ns=packet["expires_ns"],
                )
                facts = dict(current.facts)
                facts["evidence:" + packet["packet_id"]] = fact
                result = writer.publish(facts, dict(current.context))
        print(
            json.dumps(
                {
                    "status": "published",
                    "bundle": result.id,
                    "published_ns": str(result.known_ns),
                }
            )
        )
        return 0
    except (ValueError, OSError, PermissionError, pa.ArrowException) as exc:
        # Do not print raw JSON, filesystem paths, operator references or wallets.
        print(json.dumps({"status": "unavailable", "reason": type(exc).__name__}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
