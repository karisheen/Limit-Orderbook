"""Offline parsing and explicitly authorized, bounded HLP request planning.

No HTTP client, background scheduler, arbitrary account selector, or vault
follower traversal lives here. The only network target is a fixed public Info
route; the caller's rights/resource boundary must independently approve I/O.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re
from typing import Literal, Mapping

from .cohort import Mark, Observation, Position, PUBLIC_PROTOCOL_ROSTER

INFO_URL = "https://api.hyperliquid.xyz/info"
MAX_INFLIGHT = 4
MAX_RESPONSE_BYTES = 65536
MAX_CONTEXT_BYTES = 256 * 1024


@dataclass(frozen=True)
class CaptureAuthorization:
    """Operator-issued, prospective scope; does not itself constitute source rights."""

    purpose: str
    valid_from_ns: int
    expires_ns: int
    max_requests: int
    max_bytes: int
    max_weight_per_minute: int = 360
    max_inflight: int = MAX_INFLIGHT


@dataclass(frozen=True)
class CaptureBudget:
    """Immutable progress receipt, supplied again for each request plan."""

    requests: int = 0
    bytes_received: int = 0
    weight_this_minute: int = 0
    minute: int = -1
    last_request_ns: int = -1
    last_context_ns: int = -1


def plan_request(
    member_id: str,
    dex: str,
    authorization: CaptureAuthorization | None,
    budget: CaptureBudget,
    now_ns: int,
) -> tuple[str, dict, CaptureBudget]:
    """Return a request specification, not a live request. No history/backfill."""
    if (member_id, dex) not in {
        (member.member_id, scope)
        for member in PUBLIC_PROTOCOL_ROSTER
        for scope in member.dexes
    }:
        raise PermissionError("not a reviewed public protocol account/DEX")
    if authorization is None or authorization.purpose != "hlp_protocol_inventory":
        raise PermissionError("explicit protocol capture authorization required")
    if not authorization.valid_from_ns <= now_ns < authorization.expires_ns:
        raise PermissionError("authorization not active")
    minute = now_ns // 60_000_000_000
    weight = budget.weight_this_minute if budget.minute == minute else 0
    if (
        authorization.max_requests <= budget.requests
        or authorization.max_bytes - budget.bytes_received < MAX_RESPONSE_BYTES
        or min(authorization.max_weight_per_minute, 360) < weight + 2
        or (
            budget.last_request_ns >= 0
            and now_ns - budget.last_request_ns < 60_000_000_000
        )
        or authorization.max_inflight < 1
        or authorization.max_inflight > MAX_INFLIGHT
    ):
        raise PermissionError("capture budget exhausted")
    return (
        INFO_URL,
        {"type": "clearinghouseState", "user": member_id, "dex": dex},
        CaptureBudget(
            budget.requests + 1,
            budget.bytes_received,
            weight + 2,
            minute,
            now_ns,
            budget.last_context_ns,
        ),
    )


def account_received(
    budget: CaptureBudget, response_bytes: int, authorization: CaptureAuthorization
) -> CaptureBudget:
    return _received(budget, response_bytes, authorization, MAX_RESPONSE_BYTES)


def context_received(
    budget: CaptureBudget, response_bytes: int, authorization: CaptureAuthorization
) -> CaptureBudget:
    return _received(budget, response_bytes, authorization, MAX_CONTEXT_BYTES)


def _received(
    budget: CaptureBudget,
    response_bytes: int,
    authorization: CaptureAuthorization,
    limit: int,
) -> CaptureBudget:
    if (
        response_bytes < 0
        or response_bytes > limit
        or response_bytes + budget.bytes_received > authorization.max_bytes
    ):
        raise ValueError("oversized response or byte budget exhausted")
    return CaptureBudget(
        budget.requests,
        budget.bytes_received + response_bytes,
        budget.weight_this_minute,
        budget.minute,
        budget.last_request_ns,
        budget.last_context_ns,
    )


def plan_context_request(
    dex: str,
    authorization: CaptureAuthorization | None,
    budget: CaptureBudget,
    now_ns: int,
) -> tuple[str, dict, CaptureBudget]:
    """Bounded metadata/mark request for the reviewed default perp DEX only."""
    if (
        dex != ""
        or authorization is None
        or authorization.purpose != "hlp_protocol_inventory"
    ):
        raise PermissionError("unreviewed context scope")
    if not authorization.valid_from_ns <= now_ns < authorization.expires_ns:
        raise PermissionError("authorization not active")
    minute = now_ns // 60_000_000_000
    weight = budget.weight_this_minute if budget.minute == minute else 0
    if (
        budget.requests >= authorization.max_requests
        or authorization.max_bytes - budget.bytes_received < MAX_CONTEXT_BYTES
        or weight + 20 > min(authorization.max_weight_per_minute, 360)
        or (
            budget.last_context_ns >= 0
            and now_ns - budget.last_context_ns < 60_000_000_000
        )
        or authorization.max_inflight < 1
        or authorization.max_inflight > MAX_INFLIGHT
    ):
        raise PermissionError("capture budget exhausted")
    return (
        INFO_URL,
        {"type": "metaAndAssetCtxs", "dex": dex},
        CaptureBudget(
            budget.requests + 1,
            budget.bytes_received,
            weight + 20,
            minute,
            budget.last_request_ns,
            now_ns,
        ),
    )


def _number(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("source decimal must be text")
    try:
        decimal = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("malformed source decimal") from exc
    if not decimal.is_finite():
        raise ValueError("nonfinite source decimal")
    return value


def _document(raw: bytes, limit: int = MAX_RESPONSE_BYTES) -> object:
    if not isinstance(raw, bytes) or len(raw) > limit:
        raise ValueError("response exceeds bounded importer")

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate native JSON field")
            result[key] = value
        return result

    def nonfinite(_):
        raise ValueError("nonfinite native JSON")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=nonfinite)


def _decode_clearinghouse(
    raw: bytes,
    *,
    member_id: str,
    dex: str,
    universe: Mapping[str, tuple[str, str]],
    sent_ns: int,
    received_ns: int,
    receipt_seq: int,
    mode: str,
    revision_of: str | None = None,
) -> Observation:
    """Import one complete scoped response; universe maps native coin to (contract epoch, base unit).

    Literal HLP parent emptiness confirms that parent/default-DEX scope only.
    Unknown symbols/modes fail closed rather than appear as flat positions.
    Importing is offline and requires an already qualified scope/receipt.
    """
    if not isinstance(raw, bytes) or len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("response exceeds bounded importer")
    if (
        any(type(value) is not int for value in (sent_ns, received_ns, receipt_seq))
        or sent_ns < 0
        or received_ns < sent_ns
        or receipt_seq < 0
    ):
        raise ValueError("invalid local receipt")
    status: Literal["ok", "malformed", "unknown_symbol", "unsupported_mode"] = "ok"
    positions: list[Position] = []
    source_ns: int | None = None
    try:
        document = _document(raw)
    except (ValueError, UnicodeDecodeError):
        document = None
    if mode not in {"standard", "unified", "portfolio"}:
        status = "unsupported_mode"
    if (
        not isinstance(document, dict)
        or not {
            "assetPositions",
            "time",
            "marginSummary",
            "crossMarginSummary",
            "crossMaintenanceMarginUsed",
            "withdrawable",
        }
        <= document.keys()
        or not isinstance(document.get("assetPositions"), list)
    ):
        status = "malformed"
    else:
        time = document.get("time")
        if type(time) is not int or not 0 <= time <= (2**63 - 1) // 1_000_000:
            status = "malformed"
        else:
            source_ns = time * 1_000_000
        seen: set[str] = set()
        for row in document["assetPositions"]:
            if not isinstance(row, dict) or not isinstance(row.get("position"), dict):
                status = "malformed"
                break
            position = row["position"]
            coin = position.get("coin")
            if not isinstance(coin, str) or coin not in universe:
                status = "unknown_symbol"
                break
            if coin in seen:
                status = "malformed"
                break
            seen.add(coin)
            try:
                size = _number(position.get("szi"))
                liquidation = position.get("liquidationPx")
                if liquidation is not None:
                    liquidation = _number(liquidation)
            except ValueError:
                status = "malformed"
                break
            contract_id, base_unit = universe[coin]
            if not contract_id or not base_unit:
                status = "unknown_symbol"
                break
            positions.append(Position(coin, contract_id, size, base_unit, liquidation))
    if status != "ok":
        positions.clear()
    return Observation(
        member_id,
        dex,
        source_ns,
        sent_ns,
        received_ns,
        receipt_seq,
        status,
        tuple(positions),
        "hyperliquid:info:clearinghouseState",
        sha256(raw).hexdigest(),
        mode,
        revision_of,
    )


def import_clearinghouse(
    raw: bytes,
    *,
    member_id: str,
    dex: str,
    universe: Mapping[str, tuple[str, str]],
    sent_ns: int,
    received_ns: int,
    receipt_seq: int,
    mode: str,
    authorized: bool,
    revision_of: str | None = None,
) -> Observation:
    """Legacy fixed-parent offline adapter; never a network scope expansion."""
    if not authorized or (member_id, dex) not in {
        (m.member_id, d) for m in PUBLIC_PROTOCOL_ROSTER for d in m.dexes
    }:
        raise PermissionError("unreviewed account/DEX or absent source authorization")
    return _decode_clearinghouse(
        raw,
        member_id=member_id,
        dex=dex,
        universe=universe,
        sent_ns=sent_ns,
        received_ns=received_ns,
        receipt_seq=receipt_seq,
        mode=mode,
        revision_of=revision_of,
    )


def decode_scoped_clearinghouse(
    raw: bytes,
    *,
    member_id: str,
    dex: str,
    approved_scope: Mapping,
    universe: Mapping[str, tuple[str, str]],
    sent_ns: int,
    received_ns: int,
    receipt_seq: int,
    mode: str,
    revision_of: str | None = None,
) -> Observation:
    """Pure offline decoder for an independently verified public protocol scope.

    The approved descriptor is resolved from installed authority, never copied
    from a data packet. Its instrument table uses contract/base/native-quote
    triples; the account payload uses exactly the corresponding pairs. Returned
    identity remains an opaque alias and source SHA covers the exact input bytes.
    """
    token = r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}"
    if (
        not isinstance(member_id, str)
        or re.fullmatch(token, member_id) is None
        or re.search(r"0x[0-9a-fA-F]{40}", member_id)
    ):
        raise PermissionError("opaque public protocol alias required")
    if (
        not isinstance(approved_scope, Mapping)
        or approved_scope.get("member_id") != member_id
        or approved_scope.get("role")
        not in {"public_protocol_vault", "public_protocol_parent"}
        or dex not in approved_scope.get("dexes", ())
        or approved_scope.get("mode") != mode
        or mode not in {"standard", "unified", "portfolio"}
    ):
        raise PermissionError("unapproved protocol identity, DEX, role or mode")
    dexes = approved_scope.get("dexes")
    if (
        not isinstance(dexes, (list, tuple))
        or not 1 <= len(dexes) <= 2
        or len(set(dexes)) != len(dexes)
        or any(
            not isinstance(item, str) or (item and re.fullmatch(token, item) is None)
            for item in dexes
        )
    ):
        raise PermissionError("unapproved protocol identity, DEX, role or mode")
    for field in ("role_evidence_sha256", "request_scope_sha256"):
        value = approved_scope.get(field)
        if not isinstance(value, str) or re.fullmatch("[0-9a-f]{64}", value) is None:
            raise PermissionError("independent role and request scope proof required")
    version = approved_scope.get("instrument_version")
    if not isinstance(version, str) or re.fullmatch(token, version) is None:
        raise PermissionError("independent instrument version required")
    table = approved_scope.get("universe")
    if not isinstance(table, Mapping) or not 1 <= len(table) <= 256:
        raise PermissionError("independent bounded instrument table required")
    expected = {}
    for coin, units in table.items():
        if (
            not isinstance(coin, str)
            or re.fullmatch(token, coin) is None
            or not isinstance(units, (list, tuple))
            or len(units) != 3
            or any(
                not isinstance(unit, str) or re.fullmatch(token, unit) is None
                for unit in units
            )
        ):
            raise PermissionError("invalid approved native instrument units")
        expected[coin] = tuple(units[:2])
    if (
        not isinstance(universe, Mapping)
        or {coin: tuple(units) for coin, units in universe.items()} != expected
    ):
        raise PermissionError("packet cannot define or change native units")
    return _decode_clearinghouse(
        raw,
        member_id=member_id,
        dex=dex,
        universe=expected,
        sent_ns=sent_ns,
        received_ns=received_ns,
        receipt_seq=receipt_seq,
        mode=mode,
        revision_of=revision_of,
    )


def import_asset_context(
    raw: bytes,
    *,
    dex: str,
    universe: Mapping[str, tuple[str, str, str]],
    received_ns: int,
    source: str = "hyperliquid:info:metaAndAssetCtxs",
    version: str,
) -> tuple[Mark, ...]:
    """Map metadata-aligned contexts; caller supplies vetted (contract, base, quote).

    The Info asset-context payload has no venue snapshot time: source_ns here is
    explicitly local receive time, never misrepresented as an exchange clock.
    """
    if received_ns < 0:
        raise ValueError("invalid local context receipt")
    document = _document(raw, 256 * 1024)
    if (
        not isinstance(document, list)
        or len(document) != 2
        or not isinstance(document[0], dict)
        or not isinstance(document[0].get("universe"), list)
        or not isinstance(document[1], list)
        or len(document[0]["universe"]) != len(document[1])
    ):
        raise ValueError("invalid aligned asset universe")
    result = []
    seen: set[str] = set()
    for meta, ctx in zip(document[0]["universe"], document[1], strict=True):
        if not isinstance(meta, dict) or not isinstance(ctx, dict):
            raise ValueError("invalid context row")
        coin = meta.get("name")
        if not isinstance(coin, str) or coin in seen:
            raise ValueError("duplicate/unnamed asset")
        seen.add(coin)
        if coin not in universe:
            continue  # Unknown context is never guessed into an account position.
        contract_id, base_unit, quote_unit = universe[coin]
        price = _number(ctx.get("markPx"))
        if Decimal(price) <= 0 or not contract_id or not base_unit or not quote_unit:
            raise ValueError("invalid contract mapping/mark")
        result.append(
            Mark(
                dex,
                coin,
                contract_id,
                base_unit,
                quote_unit,
                price,
                received_ns,
                received_ns,
                source,
                version,
                "local_receipt",
            )
        )
    if set(universe) - seen:
        raise ValueError("required contract absent from universe")
    return tuple(result)
