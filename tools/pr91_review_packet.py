#!/usr/bin/env python3
"""Preview unadmitted private PR9/PR9.1 originals in a file:// walkthrough.

No acquisition, server, browser, image rewriting or asset copying. The output is
an owner-only review preview, never media selection, admission or release approval.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "docs" / "analytical-workstation-pr91"
SCENES = (
    "cohort-3d",
    "cohort-matrix",
    "risk-plan",
    "flow-synchronized",
    "native-landscape",
    "native-plan",
)
FENCES = (
    "bundle",
    "basis",
    "resolution",
    "start_ns",
    "valid_ns",
    "known_ns",
    "published_ns",
)
NATIVE_FIELDS = (
    "clockId",
    "sourceIdentity",
    "bucketNs",
    "columnId",
    "timeNs",
    "segmentId",
    "liquidityHash",
    "asof",
    "price",
    "priceStep",
    "quantityUnit",
    "bid",
    "ask",
    "side",
    "timeSlice",
    "priceSlice",
)
INPUT_EXAMPLE = {
    "schema": "pr91.private-comparison-input.v1",
    "private_review_only": True,
    "baseline": {
        "label": "PR9",
        "measurements": "/ABSOLUTE/PRIVATE/baseline/measurements.json",
        "build_sha256": "<baseline production build SHA-256>",
    },
    "refinement": {
        "label": "PR9.1",
        "measurements": "/ABSOLUTE/PRIVATE/refinement/measurements.json",
        "build_sha256": "<refinement production build SHA-256>",
    },
}
CHAPTERS = (
    (
        "desktop",
        "cohort-3d",
        "Positioning terrain",
        "Positioning / inventory at the native market cell",
        "Find the selected cohort × native market cell. Compare Gross inventory without treating a categorical axis as continuous time.",
        "Read the selected original row and its unit alongside the terrain. Long-only, Short-only and Mixed are inventory classifications, not people; height is not an exact amount.",
        "Gross is a positive magnitude. Net/Bias can be signed. Separate contracts, currencies and categories must not be interpolated or silently added. This stop frame demonstrates neither camera interaction nor numerical reconciliation.",
    ),
    (
        "desktop",
        "cohort-matrix",
        "Positioning matrix",
        "Positioning / the same evidence in plan",
        "Locate the same selected native cell in the matrix. Distinguish measured zero from missing, omitted or withheld evidence.",
        "Use the exact row key, source, contract, quote and unit in the bound receipt. The comparison checks population and selection, not a visual approximation of their values.",
        "A blank category is not a zero. Aggregate access does not imply joint cohort-by-contract permission. A screenshot cannot establish entitlement or completeness.",
    ),
    (
        "desktop",
        "risk-plan",
        "Price-aligned risk",
        "Risk / price role before shape",
        "Inspect the selected price/time row in its declared method and scenario alternative. Keep reported thresholds separate from conditional scenarios.",
        "Compare native price placement and the exact selected row, not an invented price path. The receipt retains the method, alternative, unit and publication fence.",
        "Scenario alternatives are not additive. Model amber/violet and reported-threshold blue are distinctions to inspect, not proof of a prediction or an observed liquidation. No numerical trace is inferred from pixels.",
    ),
    (
        "desktop",
        "native-landscape",
        "Native depth",
        "Native depth / one admitted resting-liquidity cell",
        "Locate the selected bid cell at its exact recorded time, native price and admitted slice. Compare the depth field without changing the source or replay cut.",
        "The receipt retains source identity, clock, bucket, column, segment, as-of evidence, price step, quantity unit and original bid/ask strings. Resting liquidity is not executed flow.",
        "Session-local source registry, generation, view and grid identifiers are retained separately rather than equated across sessions. Stable recording identity, manifest and cut must match. Gaps and instants cannot become interpolated surfaces.",
    ),
    (
        "desktop",
        "flow-synchronized",
        "Matched flow",
        "Cross-market flow / synchronized evidence, not a composite market",
        "Read the selected exact flow cursor and synchronized rows. Compare markets only at compatible clocks and increments, retaining each native unit and identity.",
        "Use the bound synchronized keys and exact source row to distinguish reported forced events, CVD and funding/OI context. Independent source series remain independent.",
        "A shared cursor does not make quantities additive or establish price causality. Missing coverage is not measured zero; this is controlled synthetic evidence, not a historical market observation.",
    ),
    (
        "mobile",
        "cohort-matrix",
        "Mobile",
        "Narrow desk / exact inspection without losing context",
        "At the matched narrow viewport, find the selected positioning matrix cell and its exact inspector. Compare the complete production frames before using native-pixel zoom.",
        "Both images retain their actual captured aspect ratio. The bound viewport and DPR expose the capture scale; desktop imagery is never cropped or relabeled as mobile.",
        "This is a real narrow-viewport stop frame, not a device photograph or touch-usability certification. Keyboard navigation here changes review chapters only, never production state.",
    ),
)


class Refused(ValueError):
    """A comparison cannot honestly be emitted."""


def require(condition: object, message: str) -> None:
    if not condition:
        raise Refused(message)


def digest(value: object, label: str) -> str:
    require(
        isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value),
        f"{label}: SHA-256 required",
    )
    return value


def canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode()


def same(left: object, right: object, label: str) -> None:
    require(canonical(left) == canonical(right), f"Unmatched {label}")


def mapping(value: object, label: str) -> dict:
    require(isinstance(value, dict), f"{label}: object required")
    return value


def fields(value: object, names: tuple[str, ...], label: str) -> dict:
    source = mapping(value, label)
    require(all(name in source for name in names), f"{label}: required fields absent")
    return {name: source[name] for name in names}


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON key")
        result[key] = value
    return result


def worktrees() -> tuple[Path, ...]:
    result = subprocess.run(
        ["git", "-C", str(ROOT), "worktree", "list", "--porcelain", "-z"],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=5,
    )
    paths = [
        Path(os.fsdecode(part[9:])).resolve()
        for part in result.stdout.split(b"\0")
        if part.startswith(b"worktree ")
    ]
    require(
        paths and ROOT in paths, "Cannot establish checkout/worktree privacy boundary"
    )
    return tuple(paths)


def outside(path: Path, trees: tuple[Path, ...]) -> None:
    require(
        not any(path == tree or tree in path.parents for tree in trees),
        "Private path is inside a worktree",
    )
    require(
        not any((parent / ".git").exists() for parent in (path, *path.parents)),
        "Private path is inside another Git checkout",
    )


def private_permissions(path: Path, directory: bool = False) -> None:
    info = path.stat()
    require(
        info.st_uid == os.getuid() and not info.st_mode & 0o077,
        "Private input/output must be owner-only",
    )
    require(
        stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode),
        "Unexpected private path type",
    )


def private_path(
    value: object, trees: tuple[Path, ...], *, absent: bool = False
) -> Path:
    require(
        isinstance(value, str) and value and "\x00" not in value,
        "Explicit absolute private path required",
    )
    path = Path(value)
    require(
        path.is_absolute() and path == path.resolve(strict=not absent),
        "Absolute canonical path without symlink traversal required",
    )
    outside(path, trees)
    private_permissions(path.parent, directory=True)
    if absent:
        require(
            not path.exists(),
            "Output must be absent; existing owner-local material is never overwritten",
        )
    else:
        private_permissions(path)
    return path


def load_json(path: Path) -> tuple[dict, str]:
    require(
        path.stat().st_size <= 32 * 1024 * 1024,
        "JSON input exceeds bounded review size",
    )
    data = path.read_bytes()
    parsed = json.loads(
        data,
        object_pairs_hook=unique_object,
        parse_constant=lambda _: (_ for _ in ()).throw(
            Refused("Nonfinite JSON number")
        ),
    )
    return mapping(parsed, "JSON input"), hashlib.sha256(data).hexdigest()


def image_frame(
    scene: dict,
    receipt_path: Path,
    viewport: dict,
    build: dict,
    trees: tuple[Path, ...],
) -> dict:
    filename = scene.get("file")
    require(
        isinstance(filename, str)
        and Path(filename).name == filename
        and filename.endswith(".png"),
        "Scene image must be one relative PNG filename",
    )
    image = private_path(str(receipt_path.parent / filename), trees)
    require(
        0 < image.stat().st_size <= 64 * 1024 * 1024,
        "Image exceeds bounded review size",
    )
    hasher = hashlib.sha256()
    with image.open("rb") as stream:
        header = stream.read(33)
        require(
            len(header) == 33
            and header[:8] == b"\x89PNG\r\n\x1a\n"
            and header[8:16] == b"\x00\x00\x00\rIHDR",
            "Original PNG header required",
        )
        width, height = struct.unpack(">II", header[16:24])
        hasher.update(header)
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    sha256 = hasher.hexdigest()
    same(sha256, digest(scene.get("sha256"), "scene image"), "image content hash")
    require(
        width == round(viewport["width"] * viewport["device_scale_factor"])
        and height == round(viewport["height"] * viewport["device_scale_factor"]),
        "Screenshot dimensions do not match viewport/DPR",
    )
    return {
        "path": str(image),
        "url": image.as_uri(),
        "sha256": sha256,
        "width": width,
        "height": height,
        "viewport": viewport,
        "build": build,
        "identity": scene["identity"],
        "semantic": scene["semantic"],
    }


def viewport_for(report: dict, run: dict, scene: dict) -> dict:
    declared = fields(
        report["method"][run["viewport"]],
        ("width", "height", "deviceScaleFactor"),
        "method viewport",
    )
    actual = fields(
        scene["semantic"].get("viewport"), ("width", "height", "dpr"), "scene viewport"
    )
    for value in (*declared.values(), *actual.values()):
        require(
            type(value) in (int, float) and math.isfinite(value) and value > 0,
            "Positive finite viewport/DPR required",
        )
    same(
        [declared["width"], declared["height"], declared["deviceScaleFactor"]],
        [actual["width"], actual["height"], actual["dpr"]],
        "declared/observed viewport",
    )
    return {
        "width": actual["width"],
        "height": actual["height"],
        "device_scale_factor": actual["dpr"],
    }


def applied_fence(receipt: dict) -> dict:
    applied = fields(
        receipt.get("applied"), (*FENCES, "generation"), "applied intelligence fence"
    )
    require(
        all(
            applied[name] is not None
            for name in ("bundle", "basis", "resolution", "published_ns", "generation")
        ),
        "Incomplete applied fence",
    )
    query = mapping(receipt.get("query"), "intelligence query")
    require(
        set(query)
        == {
            "generation",
            "basis",
            "resolution",
            "limit",
            "offset",
            "bundle",
            "start_ns",
            "valid_ns",
            "known_ns",
        },
        "Explicit pinned query schema required",
    )
    require(
        all(
            isinstance(query[key], str) and re.fullmatch(r"[0-9]+", query[key])
            for key in ("start_ns", "valid_ns", "known_ns")
        )
        and int(query["start_ns"]) < int(query["valid_ns"]),
        "Finite pinned time window required",
    )
    same(
        query.get("generation"), applied["generation"], "intelligence query generation"
    )
    for name in FENCES:
        if name in query:
            same(query[name], applied[name], f"requested/applied {name}")
    digest(receipt.get("sha256"), "intelligence response")
    lanes = receipt.get("lanes")
    require(
        isinstance(lanes, list) and lanes, "Intelligence population receipt required"
    )
    lane_ids = []
    for lane in lanes:
        population = fields(
            lane,
            (
                "id",
                "status",
                "unit",
                "source",
                "total",
                "omitted",
                "rows",
                "tiles",
                "keys",
                "method",
            ),
            "lane population",
        )
        lane_ids.append(population["id"])
        require(
            isinstance(population["keys"], list)
            and population["rows"] == len(population["keys"]),
            "Population row count/key mismatch",
        )
        require(
            len(set(population["keys"])) == len(population["keys"]),
            "Duplicate population row key",
        )
    require(len(set(lane_ids)) == len(lane_ids), "Duplicate lane identity")
    return {
        "applied": {name: applied[name] for name in FENCES},
        "query": {key: value for key, value in query.items() if key != "generation"},
        "lanes": lanes,
    }


def comparable_scene(report: dict, run: dict, scene: dict, fence: dict) -> dict:
    name = scene["name"]
    identity = mapping(scene.get("identity"), "scene identity")
    semantic = mapping(scene.get("semantic"), "scene semantic receipt")
    viewport = viewport_for(report, run, scene)
    owner = fields(
        run.get("native", {}).get("owner"),
        ("sourceId", "instrumentId", "deliveryIndex", "generation", "selection"),
        "native owner/cut",
    )
    require(
        all(owner[key] is not None for key in owner), "Native owner/cut is incomplete"
    )
    same(owner["sourceId"], report["source"]["id"], "native source owner")
    selection = dict(owner["selection"])
    result = {
        "viewport": viewport,
        "intelligence": fence,
        "native_owner": {
            key: value
            for key, value in owner.items()
            if key not in ("generation", "sourceId")
        },
        "native_recording": report["nativeReceipt"],
    }
    result["native_owner"]["selection"] = selection
    projections = semantic.get("projection")
    require(isinstance(projections, list), "Projection selection receipt required")
    projection = [
        {"mode": item.get("mode"), "selected": item.get("selected")}
        for item in projections
    ]
    result["projection"] = projection
    if name.startswith("native-"):
        selected = fields(identity, NATIVE_FIELDS, "native cell identity")
        require(
            all(
                selected[key] is not None
                for key in NATIVE_FIELDS
                if key not in ("bid", "ask")
            ),
            "Native selected grain is incomplete",
        )
        require(
            selected["bid"] is not None or selected["ask"] is not None,
            "Native selected cell has no measured value",
        )
        same(identity, run["native"].get("grid"), "native selected grid")
        same(identity.get("generation"), owner["generation"], "native generation fence")
        same(
            identity.get("sourceIdentity"),
            report["nativeReceipt"]["sourceIdentity"],
            "native grid recording identity",
        )
        native = fields(
            semantic.get("native"),
            (
                "viewId",
                "generation",
                "clockId",
                "sourceIdentity",
                "column",
                "price",
                "side",
                "timeSlice",
                "priceSlice",
            ),
            "visible native selection",
        )
        for field in (
            "viewId",
            "generation",
            "clockId",
            "sourceIdentity",
            "price",
            "side",
            "timeSlice",
            "priceSlice",
        ):
            same(native[field], identity.get(field), f"native visible {field}")
        same(native["column"], selected["columnId"], "native selected column")
        require(len(projection) == 1, "One visible native projection required")
        same(
            projection[0]["mode"],
            "perspective" if name == "native-landscape" else "plan",
            "native projection mode",
        )
        # Projection keys may contain the session's view identity. The native
        # semantic receipt above binds the exact stable column/price instead.
        result["projection"] = [{"mode": projection[0]["mode"]}]
        result["selected"] = selected
    else:
        selected = fields(
            identity, ("lane", "key", "row", "unit"), "selected intelligence row"
        )
        require(
            isinstance(selected["key"], str) and selected["key"],
            "Exact selected row key required",
        )
        same(
            mapping(selected["row"], "original selected row").get("key"),
            selected["key"],
            "original row identity",
        )
        same(semantic.get("selectedExact"), selected["key"], "visible exact selection")
        lanes = [lane for lane in fence["lanes"] if lane["id"] == selected["lane"]]
        require(
            len(lanes) == 1 and selected["key"] in lanes[0]["keys"],
            "Selected row absent from declared population",
        )
        same(selected["unit"], lanes[0]["unit"], "selected row unit")
        if "applied" in identity:
            same(
                fields(identity["applied"], FENCES, "scene applied fence"),
                fence["applied"],
                "scene publication fence",
            )
        result["selected"] = {
            key: value for key, value in identity.items() if key != "applied"
        }
        if name in ("cohort-3d", "cohort-matrix", "risk-plan"):
            require(
                len(projection) == 1, "One visible intelligence projection required"
            )
            same(projection[0]["selected"], selected["key"], "projection exact row")
            same(
                projection[0]["mode"],
                "perspective" if name == "cohort-3d" else "plan",
                "projection mode",
            )
        if name.startswith("cohort-"):
            same(semantic.get("metric"), identity.get("metric"), "positioning metric")
            require(
                identity.get("metric") == "Gross",
                "Declared Gross positioning scene required",
            )
        elif name == "risk-plan":
            require(
                identity.get("alternative") is not None, "Risk alternative required"
            )
            same(
                semantic.get("riskAlternative"),
                identity["alternative"],
                "risk alternative",
            )
        else:
            same(semantic.get("flowCursor"), selected["key"], "flow exact cursor")
            keys = identity.get("synchronizedKeys")
            require(
                isinstance(keys, list) and keys and len(set(keys)) == len(keys),
                "Unique synchronized flow population required",
            )
            require(
                all(key in lanes[0]["keys"] for key in keys),
                "Flow synchronized key absent from population",
            )
    return result


def production_build(run: dict, expected: str) -> dict:
    assets = run.get("buildAssets")
    require(
        isinstance(assets, list) and assets,
        "Actually served production assets required",
    )
    for asset in assets:
        item = fields(asset, ("kind", "path", "sha256", "bytes"), "served build asset")
        require(
            item["kind"] in ("document", "script", "stylesheet"),
            "Unexpected build asset kind",
        )
        require(
            isinstance(item["path"], str)
            and item["path"].startswith("/")
            and not item["path"].startswith("//"),
            "Local served asset path required",
        )
        require(
            type(item["bytes"]) is int and item["bytes"] > 0,
            "Served asset byte count required",
        )
        digest(item["sha256"], "served asset")
    require(
        {"document", "script"} <= {item["kind"] for item in assets},
        "Served HTML and JavaScript required",
    )
    # The collector fingerprints JSON.stringify of its already sorted assets.
    # Preserve key and list order; do not substitute Python's canonical sorting.
    fingerprint = hashlib.sha256(
        json.dumps(
            assets, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()
    same(
        fingerprint,
        digest(run.get("buildFingerprint"), "served build fingerprint"),
        "served build asset fingerprint",
    )
    same(fingerprint, expected, "owner-bound production build")
    return {"sha256": fingerprint, "assets": assets}


def capture_admission(run: dict, source: dict, fence: dict) -> None:
    admission = fields(
        run.get("admission"),
        (
            "loopback",
            "sourceId",
            "synthetic",
            "recording",
            "evidence",
            "emptyRegistryBeforeBind",
            "cut",
            "appliedQuery",
        ),
        "capture admission",
    )
    origin = urlsplit(admission["loopback"])
    require(
        origin.scheme == "http"
        and origin.hostname in ("127.0.0.1", "::1")
        and origin.port
        and not origin.username
        and not origin.password
        and origin.path in ("", "/")
        and not origin.query
        and not origin.fragment,
        "Numeric-loopback capture origin required",
    )
    require(
        admission["synthetic"] is True
        and admission["recording"]
        and admission["evidence"] == "controlled"
        and admission["emptyRegistryBeforeBind"] is True,
        "Controlled local-only capture admission required",
    )
    same(admission["sourceId"], source["id"], "admitted capture source")
    same(
        admission["cut"], run["native"]["owner"]["deliveryIndex"], "admitted native cut"
    )
    same(admission["appliedQuery"], fence["query"], "admitted applied query")
    for name, value in (
        ("limit", "60"),
        ("offset", "0"),
        ("basis", "observed"),
        ("resolution", "minute"),
    ):
        same(fence["query"].get(name), value, f"matched query {name}")
    require(
        all(fence["applied"][name] is not None for name in FENCES),
        "Pinned finite comparison fence required",
    )
    same(
        fence["applied"]["known_ns"],
        fence["applied"]["published_ns"],
        "pinned publication instant",
    )


def density_supplement(
    report: dict,
    run: dict,
    scene: dict,
    fence: dict,
    receipt_path: Path,
    build: dict,
    trees: tuple[Path, ...],
) -> dict:
    require(
        run["viewport"] == "desktop"
        and scene.get("name") == "dense-risk"
        and scene.get("comparable") is False,
        "Density supplement must be explicitly unpaired desktop evidence",
    )
    same(run.get("supplemental"), scene, "supplemental scene binding")
    receipt = fields(
        run.get("supplementalReceipt"),
        ("sha256", "query", "rows", "tiles", "status"),
        "density receipt",
    )
    digest(receipt["sha256"], "density response")
    matched_rows = next(
        lane["rows"] for lane in fence["lanes"] if lane["id"] == "zones"
    )
    require(
        type(receipt["rows"]) is int and matched_rows < receipt["rows"] <= 240,
        "Supplemental returned row count must exceed matched page",
    )
    require(
        isinstance(receipt["status"], str) and receipt["status"],
        "Density lane status required",
    )
    query = mapping(receipt["query"], "density query")
    require(
        set(query) == set(fence["query"]),
        "Density query fields differ from declared scope",
    )
    for key, value in fence["query"].items():
        if key not in ("start_ns", "valid_ns", "limit"):
            same(query[key], value, f"density query {key}")
    same(query.get("limit"), "240", "unpaired density page limit")
    require(
        all(
            isinstance(query.get(key), str) and re.fullmatch(r"[0-9]+", query[key])
            for key in ("start_ns", "valid_ns")
        )
        and int(query["start_ns"]) < int(query["valid_ns"]),
        "Finite unpaired density time window required",
    )
    identity = fields(
        scene.get("identity"),
        (
            "lane",
            "key",
            "row",
            "unit",
            "alternative",
            "tiles",
            "total",
            "omitted",
            "query",
        ),
        "density identity",
    )
    same(identity["lane"], "zones", "density lane")
    same(identity["query"], query, "density scene query")
    same(identity["tiles"], receipt["tiles"], "density tile count")
    same(
        mapping(identity["row"], "density original row").get("key"),
        identity["key"],
        "density selected original row",
    )
    semantic = mapping(scene.get("semantic"), "density semantic receipt")
    same(semantic.get("selectedExact"), identity["key"], "density visible selected row")
    same(
        semantic.get("riskAlternative"),
        identity["alternative"],
        "density visible alternative",
    )
    projections = semantic.get("projection")
    require(
        isinstance(projections, list) and len(projections) == 1,
        "One density projection required",
    )
    same(
        projections[0].get("selected"),
        identity["key"],
        "density projected selected row",
    )
    same(projections[0].get("mode"), "plan", "density plan mode")
    frame = image_frame(
        scene, receipt_path, viewport_for(report, run, scene), build, trees
    )
    return {
        "label": "PR9.1 only · UNPAIRED · page limit 240",
        "frame": frame,
        "receipt": receipt,
        "reason": "Different time window and page density: excluded from all PR9 / PR9.1 matched panels.",
    }


def native_preseek_proof(run: dict, native_receipt: dict) -> dict:
    native = mapping(run.get("native"), "native observer receipt")
    proof = fields(
        native.get("preSeekIdentity"),
        ("sourceIdentity", "clockId", "instrumentId", "generation"),
        "pre-seek native identity",
    )
    require(
        all(value is not None and value != "" for value in proof.values()),
        "Complete pre-seek native identity required",
    )
    require(
        all(
            isinstance(proof[key], str)
            for key in ("sourceIdentity", "clockId", "instrumentId")
        )
        and type(proof["generation"]) in (str, int)
        and (not isinstance(proof["generation"], int) or proof["generation"] >= 0),
        "Pre-seek identity strings and original generation required",
    )
    owner = mapping(native.get("owner"), "post-seek native owner")
    grid = mapping(native.get("grid"), "post-seek selected native grid")
    same(
        proof["sourceIdentity"],
        native_receipt["sourceIdentity"],
        "pre-seek trusted recording identity",
    )
    same(
        proof["sourceIdentity"],
        grid.get("sourceIdentity"),
        "pre/post-seek recording identity",
    )
    same(proof["instrumentId"], owner.get("instrumentId"), "pre/post-seek instrument")
    same(
        proof["instrumentId"],
        mapping(owner.get("selection"), "post-seek selection").get("instrument_id"),
        "pre-seek selected instrument",
    )
    same(
        proof["instrumentId"],
        grid.get("instrumentId"),
        "pre-seek selected grid instrument",
    )
    same(proof["clockId"], grid.get("clockId"), "pre/post-seek clock")
    same(
        proof["clockId"],
        mapping(grid.get("asof"), "selected grid as-of").get("clock_id"),
        "pre-seek selected as-of clock",
    )
    same(
        grid.get("generation"),
        owner.get("generation"),
        "post-seek owner/grid generation",
    )
    # Seeking may replace the generation. Preserve the original pre-seek proof;
    # equality with the post-seek generation is neither required nor implied.
    return {
        "pre_seek": native["preSeekIdentity"],
        "post_seek_owner": owner,
        "selected_grid": grid,
        "trusted_recording": native_receipt,
    }


def collect_binding(binding: object, label: str, trees: tuple[Path, ...]) -> dict:
    binding = mapping(binding, "build binding")
    require(
        set(binding) == {"label", "measurements", "build_sha256"}
        and binding["label"] == label,
        "Explicit PR9 / PR9.1 build binding required",
    )
    path = private_path(binding["measurements"], trees)
    report, sha256 = load_json(path)
    require(
        report.get("schema") == "pr91-matched-production.v1"
        and report.get("status") == "passed",
        "Collector must have completed successfully",
    )
    require(
        report.get("failures") == [], "Collector failures prohibit a matched packet"
    )
    require(
        report.get("localOnlyCaptureAuthorized") is True,
        "Explicit local-only capture authorization receipt required",
    )
    require(
        report.get("method", {}).get("film") is False,
        "Use complete no-film collector runs, not optional film runs",
    )
    digest(report.get("collectorSha256"), "collector identity")
    digest(report.get("catalogSha256"), "catalog identity")
    require(
        isinstance(report.get("browser"), str) and report["browser"],
        "Browser identity required",
    )
    source = mapping(report.get("source"), "native source identity")
    require(
        source.get("synthetic") is True
        and source.get("recording")
        and source.get("mode") != "live"
        and source.get("id"),
        "Controlled recorded native source required",
    )
    native_receipt = fields(
        report.get("nativeReceipt"),
        ("sha256", "sourceIdentity", "manifestSha256", "session", "deliveryIndex"),
        "trusted native recording receipt",
    )
    digest(native_receipt["sha256"], "native population receipt")
    digest(native_receipt["manifestSha256"], "native recording manifest")
    require(
        isinstance(native_receipt["session"], str) and native_receipt["session"],
        "Native recording session required",
    )
    same(
        native_receipt["sourceIdentity"],
        f"recording:{native_receipt['session']}:{native_receipt['manifestSha256']}",
        "stable native recording identity",
    )
    same(
        source.get("label"),
        native_receipt["session"],
        "registered native recording label",
    )
    expected_build = digest(binding["build_sha256"], "owner-bound build")
    runs = report.get("runs")
    require(
        isinstance(runs, list)
        and len(runs) == 2
        and {run.get("viewport") for run in runs} == {"desktop", "mobile"},
        "Complete desktop and mobile collector runs required",
    )
    cleanup = report.get("cleanup")
    require(
        isinstance(cleanup, list)
        and len(cleanup) == 2
        and all(item.get("closed") is True for item in cleanup)
        and {item.get("viewport") for item in cleanup} == {"desktop", "mobile"},
        "Successful owned-session cleanup required",
    )
    result = {
        "path": str(path),
        "sha256": sha256,
        "build_sha256": expected_build,
        "report": report,
        "scenes": {},
        "supplemental": None,
        "native_proofs": {},
        "flow_details": {},
    }
    for run in runs:
        require(
            run.get("status") == "passed" and run.get("failures") == [],
            "A viewport run is incomplete or failed",
        )
        build = production_build(run, expected_build)
        proof = native_preseek_proof(run, native_receipt)
        result["native_proofs"][run["viewport"]] = proof
        receipts = run.get("receipts")
        require(
            isinstance(receipts, list) and len(receipts) == 3,
            "Controlled bootstrap, positioning/risk and flow receipts required",
        )
        fences = [applied_fence(receipt) for receipt in receipts[1:]]
        capture_admission(run, source, fences[0])
        for admission_key, receipt_key in (
            ("nativeReceiptSha256", "sha256"),
            ("sourceIdentity", "sourceIdentity"),
            ("manifestSha256", "manifestSha256"),
            ("cut", "deliveryIndex"),
        ):
            same(
                run["admission"].get(admission_key),
                native_receipt[receipt_key],
                "native receipt admission binding",
            )
        for fence in fences:
            for name, value in (
                ("limit", "60"),
                ("offset", "0"),
                ("basis", "observed"),
                ("resolution", "minute"),
            ):
                same(fence["query"].get(name), value, f"matched query {name}")
            require(
                all(fence["applied"][name] is not None for name in FENCES),
                "Pinned finite per-scene fence required",
            )
            same(
                fence["applied"]["known_ns"],
                fence["applied"]["published_ns"],
                "per-scene publication instant",
            )
            for field in ("bundle", "known_ns", "published_ns"):
                same(
                    fence["applied"][field],
                    fences[0]["applied"][field],
                    f"shared publication {field}",
                )
        scenes = run.get("scenes")
        require(isinstance(scenes, list), "Production scene list required")
        matched = [scene for scene in scenes if scene.get("name") in SCENES]
        extras = [scene for scene in scenes if scene.get("name") not in SCENES]
        require(
            len(matched) == len(SCENES)
            and {scene.get("name") for scene in matched} == set(SCENES),
            "Absent or duplicate production stop frame",
        )
        require(
            not extras
            or label == "PR9.1"
            and run["viewport"] == "desktop"
            and len(extras) == 1,
            "Unexpected unpaired scene; baseline never supplies refinement evidence",
        )
        for scene in matched:
            require(
                scene.get("comparable") is not False,
                "Unpaired scene cannot enter matched panels",
            )
            receipt_index = (
                2
                if scene["name"] == "flow-synchronized"
                or scene["name"].startswith("native-")
                else 1
            )
            fence = fences[receipt_index - 1]
            comparable = comparable_scene(report, run, scene, fence)
            frame = image_frame(scene, path, comparable["viewport"], build, trees)
            frame["capture_receipt"] = {
                "intelligence": receipts[receipt_index],
                "native_owner": run["native"]["owner"],
                "native_preseek_proof": proof,
                "admission": run["admission"],
                "native_receipt": native_receipt,
                "source_registry": source,
                "catalog_sha256": report["catalogSha256"],
            }
            result["scenes"][(run["viewport"], scene["name"])] = {
                "comparable": comparable,
                "frame": frame,
            }
        if "flowDetail" in run:
            detail = mapping(run["flowDetail"], "flow ledger capture")
            require(
                detail.get("name") == "flow-ledger"
                and detail.get("comparable") is not False,
                "Matched flow ledger capture required",
            )
            same(
                detail.get("file"),
                f"{run['viewport']}-flow-ledger.png",
                "flow ledger image filename",
            )
            chart = result["scenes"][(run["viewport"], "flow-synchronized")]
            same(
                detail.get("identity"),
                chart["frame"]["identity"],
                "flow chart/ledger exact identity",
            )
            comparable = comparable_scene(report, run, detail, fences[1])
            same(
                comparable,
                chart["comparable"],
                "flow chart/ledger selected interval state",
            )
            frame = image_frame(detail, path, comparable["viewport"], build, trees)
            require(
                frame["path"] != chart["frame"]["path"]
                and frame["sha256"] != chart["frame"]["sha256"],
                "Flow ledger must be a separate original capture",
            )
            frame["capture_receipt"] = chart["frame"]["capture_receipt"]
            result["flow_details"][run["viewport"]] = {
                "comparable": comparable,
                "frame": frame,
            }
        if extras:
            result["supplemental"] = density_supplement(
                report, run, extras[0], fences[0], path, build, trees
            )
    return result


def safe_json(value: object) -> str:
    return (
        json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )


def produce(comparison: str, output: str, private_review: bool) -> Path:
    require(
        private_review,
        "Pass --private-review to restrict output to an owner-only preview of unadmitted private originals",
    )
    trees = worktrees()
    input_path = private_path(comparison, trees)
    destination = private_path(output, trees, absent=True)
    require(
        destination.name == "owner-local",
        "Output must be an absent directory named owner-local",
    )
    request, input_sha256 = load_json(input_path)
    require(
        set(request) == {"schema", "private_review_only", "baseline", "refinement"}
        and request["schema"] == "pr91.private-comparison-input.v1"
        and request["private_review_only"] is True,
        "Explicit private-review-only destination scope and schema required",
    )
    baseline = collect_binding(request["baseline"], "PR9", trees)
    refinement = collect_binding(request["refinement"], "PR9.1", trees)
    require(
        baseline["path"] != refinement["path"],
        "Baseline and refinement receipts must be distinct",
    )
    before, after = baseline["report"], refinement["report"]
    require(
        baseline["build_sha256"] != refinement["build_sha256"],
        "Same production build cannot be labeled PR9 and PR9.1",
    )
    for field in ("collectorSha256", "browser", "nativeReceipt", "method"):
        same(before[field], after[field], f"collector/population/method {field}")
    same(
        {key: value for key, value in before["source"].items() if key != "id"},
        {key: value for key, value in after["source"].items() if key != "id"},
        "stable registered source attributes",
    )
    baseline_hashes = {item["frame"]["sha256"] for item in baseline["scenes"].values()}
    same(
        sorted(baseline["flow_details"]),
        sorted(refinement["flow_details"]),
        "paired flow ledger availability",
    )
    baseline_hashes.update(
        item["frame"]["sha256"] for item in baseline["flow_details"].values()
    )
    flow_details = {}
    for viewport, left in baseline["flow_details"].items():
        right = refinement["flow_details"][viewport]
        same(left["comparable"], right["comparable"], f"{viewport} flow ledger state")
        require(
            right["frame"]["sha256"] not in baseline_hashes
            and left["frame"]["path"] != right["frame"]["path"],
            "Baseline image reused as a refinement flow ledger",
        )
        flow_details[viewport] = {
            "title": f"{viewport.capitalize()} / exact flow interval ledger",
            "description": "Separate original stop frames at the identical flow cursor, selected row and interval fence as their chart pair; not a different selected row.",
            "comparable": left["comparable"],
            "before": left["frame"],
            "after": right["frame"],
        }
    validated = []
    for key, left in baseline["scenes"].items():
        right = refinement["scenes"][key]
        same(left["comparable"], right["comparable"], f"{key[0]} / {key[1]} state")
        require(
            right["frame"]["sha256"] not in baseline_hashes,
            "Baseline image reused as a refinement; comparison refused",
        )
        require(
            left["frame"]["path"] != right["frame"]["path"],
            "Both versions point to the same image",
        )
        validated.append(
            {
                "viewport": key[0],
                "name": key[1],
                "comparable": left["comparable"],
                "before": left["frame"],
                "after": right["frame"],
            }
        )
    scenes = []
    for viewport, name, label, title, task, reading, limitation in CHAPTERS:
        left, right = (
            baseline["scenes"][(viewport, name)],
            refinement["scenes"][(viewport, name)],
        )
        scenes.append(
            {
                "id": f"{viewport}-{name}",
                "label": label,
                "title": title,
                "task": task,
                "reading": reading,
                "limitation": limitation,
                "comparable": left["comparable"],
                "before": left["frame"],
                "after": right["frame"],
            }
        )
        if name == "flow-synchronized":
            attachments = []
            if "desktop" in flow_details:
                attachments.append(flow_details["desktop"])
            if "mobile" in flow_details:
                mobile_before = baseline["scenes"][("mobile", "flow-synchronized")]
                mobile_after = refinement["scenes"][("mobile", "flow-synchronized")]
                attachments.append(
                    {
                        "title": "Mobile / matched flow charts",
                        "description": "Independent narrow-viewport pair; compared only with its matching mobile state, not with desktop geometry.",
                        "comparable": mobile_before["comparable"],
                        "before": mobile_before["frame"],
                        "after": mobile_after["frame"],
                    }
                )
                attachments.append(flow_details["mobile"])
            scenes[-1]["attachments"] = attachments
    manifest = {
        "schema": "pr91.review-packet.v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "private_review_only": True,
        "media_status": "unadmitted-private-originals",
        "collector_status": {"PR9": "passed", "PR9.1": "passed"},
        "comparison_receipt": str(input_path),
        "comparison_receipt_sha256": input_sha256,
        "inputs": {
            "PR9": {"path": baseline["path"], "sha256": baseline["sha256"]},
            "PR9.1": {"path": refinement["path"], "sha256": refinement["sha256"]},
        },
        "collector_sha256": before["collectorSha256"],
        "catalog_sha256": {
            "PR9": before["catalogSha256"],
            "PR9.1": after["catalogSha256"],
        },
        "browser": before["browser"],
        "method": before["method"],
        "scenes": scenes,
        "validated_scenes": validated,
        "flow_details": flow_details,
        "native_proofs": {
            "PR9": baseline["native_proofs"],
            "PR9.1": refinement["native_proofs"],
        },
        "supplemental": refinement["supplemental"],
        "limitations": [
            "Hashes verified at generation, not continuously by the local HTML viewer.",
            "Owner-supplied PR9/PR9.1 build attribution; collector matching is not independent analytical or visual approval.",
            "Session-local source registry/generation/view/grid identifiers and whole-registry catalog digests are retained separately; stable recording identity/manifest/cut and per-scene populations must match.",
            "This preview is not owner media selection, image/packet admission, visual approval or publication signoff. Any outgoing artifact requires the separate PR8 owner-selection and per-image review/OCR procedure.",
            "No OCR, image reconstruction, external acquisition or publication admission.",
        ],
    }
    template = (TEMPLATES / "walkthrough.html").read_text(encoding="utf-8")
    css = (TEMPLATES / "walkthrough.css").read_text(encoding="utf-8")
    style_start, style_end = "<!-- PACKET_STYLE_START -->", "<!-- PACKET_STYLE_END -->"
    data_marker = '<script id="packet-data" type="application/json">null</script>'
    require(
        template.count(style_start)
        == template.count(style_end)
        == template.count(data_marker)
        == 1,
        "Walkthrough template markers are invalid",
    )
    require("</style" not in css.lower(), "Invalid stylesheet content")
    start, end = template.index(style_start), template.index(style_end) + len(style_end)
    html = template[:start] + "<style>\n" + css + "</style>" + template[end:]
    html = html.replace(
        data_marker,
        '<script id="packet-data" type="application/json">'
        + safe_json(manifest)
        + "</script>",
    )
    # Validate everything before creating output. Existing baseline vaults and
    # permissions are never modified; no originals are copied into the packet.
    os.umask(0o077)
    destination.mkdir(mode=0o700)
    manifest_bytes = (
        json.dumps(manifest, ensure_ascii=True, indent=2, allow_nan=False).encode()
        + b"\n"
    )
    with (destination / "manifest.json").open("xb") as stream:
        stream.write(manifest_bytes)
    with (destination / "index.html").open("x", encoding="utf-8") as stream:
        stream.write(html)
    return destination / "index.html"


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Private comparison input schema (owner-only JSON, absolute paths):\n"
        + json.dumps(INPUT_EXAMPLE, indent=2),
    )
    parser.add_argument(
        "--comparison",
        required=True,
        help="absolute private comparison binding JSON outside every worktree",
    )
    parser.add_argument(
        "--output",
        required=True,
        help="absent absolute private directory named owner-local outside every worktree",
    )
    parser.add_argument(
        "--private-review",
        action="store_true",
        help="restrict destination to owner-only preview of unadmitted private originals; not owner signoff",
    )
    args = parser.parse_args()
    try:
        entry = produce(args.comparison, args.output, args.private_review)
    except Refused as error:
        # Validation messages contain only fixed field names, never raw values.
        print(
            f"Private preview refused: {error}. No preview generated; no media or release approval.",
            file=sys.stderr,
        )
        return 1
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        subprocess.SubprocessError,
    ):
        # Do not print raw exceptions that may disclose private paths or values.
        print(
            "Private preview refused: malformed/inaccessible inputs or unavailable privacy boundary. Check the declared schema and private collector receipts; no media or release approval.",
            file=sys.stderr,
        )
        return 1
    print(f"Owner-only preview of unadmitted originals: {entry.as_uri()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
