"""Controlled local archives and hostile child lifecycles; no provider/network I/O."""

import asyncio
from contextlib import contextmanager
from dataclasses import FrozenInstanceError
import hashlib
import io
import json
import sys
import subprocess
import time
import zipfile
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.market_intelligence.view_model import (
    MAX_RESPONSE_BYTES,
    InvalidQuery,
    ViewLimit,
    ViewRequest,
    encode_view,
    lane,
    parse_query,
    row,
)
from src.workstation.api import create_app
from src.workstation.intelligence_api import IntelligenceReader, create_router

BASE = "generation=1&basis=aggregate&resolution=minute"
URL = "/api/v1/intelligence/view?" + BASE
START = 1735689600000000000
END = START + 60_000_000_000


def app_for(root=None):
    app = FastAPI()
    router, reader = create_router(root)
    app.include_router(router)
    return app, reader


def query(**values):
    return parse_query(
        [
            ("generation", "1"),
            ("basis", "aggregate"),
            ("resolution", "minute"),
            *((key, str(value)) for key, value in values.items()),
        ]
    )


def archive_bundle(tmp_path, *, quantity="1.00000000", catalog=None):
    from src.market_intelligence.archive import ArchiveSpec, convert
    from src.market_intelligence.catalog import Catalog

    catalog = catalog or Catalog(tmp_path / "catalog")
    if not catalog.root.exists():
        catalog.initialize()
    catalog.root.chmod(0o700)
    spec = ArchiveSpec("spot", "aggTrades", "2025-01-01")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as packed:
        packed.writestr(
            spec.basename[:-4] + ".csv",
            f"7,100.00000000,{quantity},42,42,1735689600000000,False,True\n",
        )
    checksum = (
        f"{hashlib.sha256(archive.getvalue()).hexdigest()}  {spec.basename}\n".encode()
    )
    archive.seek(0)
    destination = io.BytesIO()
    metadata = convert(spec, archive, checksum, destination)
    metadata["evidence_class"] = "controlled"
    staged = tmp_path / "closed.parquet"
    staged.write_bytes(destination.getvalue())
    with catalog.writer("controlled API regression fixture") as writer:
        fact = writer.put(staged, metadata)
        bundle = writer.publish(
            {"archive:spot:aggTrades:2025-01-01": fact},
            {
                "default_start_ns": START,
                "default_valid_ns": END,
                "evidence_class": "controlled",
            },
        )
    return catalog, bundle


def snapshot(root):
    return {
        str(path.relative_to(root)): (path.stat().st_mtime_ns, path.read_bytes())
        for path in root.rglob("*")
        if path.is_file()
    }


def test_disabled_native_app_never_opens_catalog_or_changes_runtime(
    tmp_path, monkeypatch
):
    from src.market_intelligence.catalog import Catalog

    monkeypatch.delenv("LOB_INTELLIGENCE_ROOT", raising=False)

    def forbidden(*args, **kwargs):
        raise AssertionError("disabled read must not open a catalog or launch work")

    monkeypatch.setattr(Catalog, "__init__", forbidden)
    monkeypatch.setattr(IntelligenceReader, "_spawn", forbidden)
    native_owner = object()
    # No lifespan: this read cannot require or start native transport/state.
    app = create_app(native_owner, frontend_dist=tmp_path / "missing-ui")
    client = TestClient(app, base_url="http://127.0.0.1")
    before = snapshot(tmp_path)
    response = client.get(URL)
    assert response.json()["reason"] == "not_configured"
    assert app.state.runtime is native_owner
    assert snapshot(tmp_path) == before


def test_disabled_app_does_not_import_duckdb(tmp_path, monkeypatch):
    monkeypatch.delenv("LOB_INTELLIGENCE_ROOT", raising=False)
    script = (
        "import sys\n"
        "from fastapi.testclient import TestClient\n"
        "from src.workstation.api import create_app\n"
        "app=create_app(object())\n"
        f"response=TestClient(app,base_url='http://127.0.0.1').get({URL!r})\n"
        "assert response.json()['reason']=='not_configured'\n"
        "assert 'duckdb' not in sys.modules\n"
    )
    subprocess.run(
        [sys.executable, "-B", "-c", script],
        check=True,
        capture_output=True,
        timeout=5,
    )


def test_disabled_route_before_frontend_mount_and_no_files(tmp_path, monkeypatch):
    monkeypatch.delenv("LOB_INTELLIGENCE_ROOT", raising=False)
    dist = tmp_path / "ui"
    dist.mkdir()
    (dist / "index.html").write_text("not the API")
    app = create_app(object(), frontend_dist=dist)
    client = TestClient(app, base_url="http://127.0.0.1")
    before = snapshot(tmp_path)
    response = client.get(URL)
    assert response.status_code == 200
    assert response.json()["reason"] == "not_configured"
    assert len(response.json()["lanes"]) == 6
    assert response.headers["cache-control"] == "private, no-store"
    assert app.state.runtime is not None
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize(
    "suffix",
    [
        "",
        "generation=1",
        "generation=1&basis=aggregate",
        BASE + "&generation=2",
        BASE + "&limit=1&limit=2",
        BASE + "&sql=select+1",
        BASE + "&path=/private",
        BASE + "&wallet=0x1234",
        BASE + "&export=csv",
        BASE + "&url=https://example.invalid",
        BASE + "&known_ns=NaN",
        BASE + "&known_ns=Infinity",
        BASE + "&known_ns=1e9",
        BASE + "&valid_ns=-1",
        BASE + "&limit=241",
        BASE + "&limit=0",
        BASE + "&offset=1000001",
        BASE + "&bundle=../private",
        BASE + "&known_ns=",
        BASE + "&start_ns=2&valid_ns=1",
        BASE.replace("aggregate", "raw"),
        BASE.replace("minute", "1m"),
        BASE.replace("generation=1", "generation=1.0"),
        BASE.replace("generation=1", "generation=%D9%A1"),
        BASE + "&verify_all=false",
    ],
)
def test_closed_descriptor_rejects_missing_unknown_repeated_and_nonfinite(suffix):
    app, _ = app_for()
    response = TestClient(app).get("/api/v1/intelligence/view?" + suffix)
    assert response.status_code == 422


def test_query_request_freezing_and_pagination_caps():
    parsed = query(limit=240, offset=1_000_000)
    assert parsed.limit == 240 and parsed.offset == 1_000_000
    with pytest.raises(FrozenInstanceError):
        parsed.limit = 241
    request = ViewRequest(4, 3, 1, "aggregate", "minute")
    with pytest.raises(FrozenInstanceError):
        request.known_ns = 5
    with pytest.raises(InvalidQuery):
        query(known_ns=2**63)


def make_lane(rows, tiles=(), **options):
    return lane(
        "flow",
        "Flow",
        status="partial",
        source="Controlled test",
        unit="BTC",
        formula="B-S",
        coverage="controlled rows only",
        note="No market evidence",
        columns=["net"],
        rows=rows,
        tiles=tiles,
        **options,
    )


def test_dto_pagination_preserves_omissions_and_exact_plot_links():
    rows = [
        row(str(n), [str(n)], status="partial", source="Controlled test")
        for n in range(3)
    ]
    tiles = [
        dict(
            key=str(n),
            series="spot:BTC",
            x=n,
            y=n,
            magnitude=n,
            value=str(n),
            state="partial",
        )
        for n in range(3)
    ]
    result = make_lane(rows, tiles, offset=1, limit=1)
    assert result["total"] == 3 and result["omitted"] == 2
    assert [item["key"] for item in result["rows"]] == ["1"]
    assert [tile["key"] for tile in result["tiles"]] == ["1"]
    with pytest.raises(ViewLimit):
        row("null", [None], status="unavailable", source="Controlled test")
    with pytest.raises(ViewLimit):
        make_lane(rows, [dict(tiles[0], value="wrong")])
    with pytest.raises(ViewLimit):
        make_lane(rows, [tiles[0], tiles[0]])
    with pytest.raises(ViewLimit):
        make_lane(rows, [dict(tiles[0], x=float("nan"))])
    with pytest.raises(ViewLimit):
        encode_view({"large": ["x" * 1024] * 2048})


def test_full_day_computation_is_paged_before_the_returned_tile_cap():
    records = (
        row(str(n), [str(n)], status="partial", source="Controlled test")
        for n in range(8640)
    )
    tiles = (
        dict(
            key=str(n),
            series="spot:BTC",
            x=n % 1000,
            y=500,
            magnitude=1,
            value=str(n),
            state="partial",
        )
        for n in range(8640)
    )
    result = make_lane(records, tiles, offset=8600, limit=60)
    assert result["total"] == 8640 and result["omitted"] == 8600
    assert result["rows"][0]["values"] == ["8600"]
    assert result["tiles"][-1]["value"] == "8639"
    assert len(result["rows"]) == len(result["tiles"]) == 40


def test_nonexistent_catalog_is_typed_unavailable_without_initialization(tmp_path):
    root = tmp_path / "absent"
    app, _ = app_for(root)
    response = TestClient(app).get(URL)
    assert response.json()["reason"] == "catalog_unavailable"
    assert not root.exists()


def test_actual_archive_route_is_readonly_exact_and_revision_owned(tmp_path):
    catalog, first = archive_bundle(tmp_path)
    _, second = archive_bundle(tmp_path, quantity="2.00000000", catalog=catalog)
    app, _ = app_for(catalog.root)
    before = snapshot(catalog.root)
    client = TestClient(app)
    old = client.get(URL + f"&bundle={first.id}&known_ns={first.known_ns}").json()
    new = client.get(URL.replace("generation=1", "generation=2")).json()
    assert old["status"] == new["status"] == "ready"
    assert (old["bundle"], new["bundle"]) == (first.id, second.id)
    assert (old["generation"], new["generation"]) == ("1", "2")
    assert old["evidence"] == new["evidence"] == "controlled"
    assert {item["id"] for item in old["lanes"]} == {
        "datasets",
        "flow",
        "cohort",
        "forced",
        "thresholds",
        "zones",
    }
    flow_old = next(item for item in old["lanes"] if item["id"] == "flow")
    flow_new = next(item for item in new["lanes"] if item["id"] == "flow")
    index = flow_old["columns"].index("signed_BTC")
    assert any(item["values"][index] == "1" for item in flow_old["rows"])
    assert any(item["values"][index] == "2" for item in flow_new["rows"])
    future = client.get(URL + f"&bundle={second.id}&known_ns={first.known_ns}").json()
    assert future["status"] == "unavailable"
    assert snapshot(catalog.root) == before


@pytest.mark.parametrize(
    ("sources", "expected"),
    [
        (("authorized-scenario",), "hypothetical"),
        (("binance_sensor",), "market"),
        (("binance_sensor", "authorized-scenario"), "mixed"),
    ],
)
def test_operator_authorized_packets_render_data_class_not_rights(
    tmp_path, monkeypatch, sources, expected
):
    from src.market_intelligence import evidence
    from src.market_intelligence.catalog import Catalog
    from src.market_intelligence.view import render_view

    # Authored records and simulated capacity/funds only: exercise production
    # authority/import, without granting provider rights or performing network I/O.
    monkeypatch.setattr(
        "src.market_intelligence.policy.shutil.disk_usage",
        lambda _: SimpleNamespace(total=10**12, free=9 * 10**11),
    )
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    catalog = Catalog(root)
    catalog.initialize()
    dossier = tmp_path / "test-rights.txt"
    dossier.write_bytes(b"Simulated test authority; no provider access or real funds.")
    dossier.chmod(0o600)
    expiry = time.time_ns() + 10**12
    sensor_cutoff = END - 1_000_000_000
    for source in sources:
        hypothetical = source == "authorized-scenario"
        cutoff = START if hypothetical else sensor_cutoff
        kind = "scenario" if hypothetical else "print"
        evidence_class = "hypothetical" if hypothetical else "market"
        reference = "test-" + source
        scope = {
            "id": source,
            "source": source,
            "evidence_class": evidence_class,
            "rights_reference": reference,
            "population": "BTCUSDT",
            "kinds": [kind],
            "start_ns": START,
            "end_ns": END,
            "expires_ns": expiry,
            "review_expires_ns": expiry,
            "destination_root": str(root),
            "purpose": "private_local_research",
            "exposure": "private-aggregate-only",
            "status": "approved",
            "dossier": str(dossier),
            "dossier_sha256": hashlib.sha256(dossier.read_bytes()).hexdigest(),
            "max_rows": 10,
            "max_bytes": 1024 * 1024,
            "coverage_procedures": [],
        }
        config = tmp_path / (source + ".json")
        config.write_text(json.dumps(scope), encoding="utf-8")
        config.chmod(0o600)
        evidence.authorize(catalog, config)
        if hypothetical:
            payload = {
                "scenario_id": "test-inventory",
                "population": "BTCUSDT",
                "instrument": {
                    "venue": "binance",
                    "symbol": "BTCUSDT",
                    "base": "BTC",
                    "quote": "USDT",
                },
                "input_vintage": "authored-test",
                "cutoff_ns": cutoff,
                "known_ns": cutoff,
                "oi_base": "1",
                "lots": [
                    {
                        "lot_id": "test-" + side,
                        "side": side,
                        "created_ns": START,
                        "size_base": "1",
                        "entry": "100",
                        "collateral_quote": "10",
                        "closing_reserve_rate": "0",
                        "margin_mode": "isolated",
                    }
                    for side in ("long", "short")
                ],
                "assumptions": ["Simulated collateral; no real funds or position"],
                "mark": {
                    "price": "100",
                    "event_ns": cutoff,
                    "known_ns": cutoff,
                    "source": "authorized-scenario",
                },
                "schedule": {
                    "version": "test-linear",
                    "known_ns": START,
                    "valid_from_ns": START,
                    "valid_until_ns": None,
                    "tiers": [
                        {"lower": "0", "upper": None, "rate": "0.005", "deduction": "0"}
                    ],
                    "provenance": "authored-test",
                },
                "grid": {
                    "price_origin": "0",
                    "price_width": "5",
                    "price_count": 40,
                    "time_origin_ns": START,
                    "time_step_ns": END - START,
                },
            }
        else:
            payload = {
                "venue": "binance",
                "leg": "spot",
                "representation": "aggTrades",
                "clock": "authored-test-clock",
                "received_ns": cutoff,
                "evidence": "arrival_only",
                "message": {
                    "e": "aggTrade",
                    "s": "BTCUSDT",
                    "a": 1,
                    "f": 1,
                    "l": 1,
                    "T": START // 1_000_000,
                    "p": "100",
                    "q": "1",
                    "m": False,
                },
            }
        with catalog.writer("production-format test import") as writer:
            fact = evidence.store_packet(
                writer,
                source,
                [
                    {
                        "kind": kind,
                        "valid_ns": cutoff if hypothetical else START,
                        "known_ns": cutoff,
                        "key": "test-" + kind,
                        "payload": payload,
                    }
                ],
                source=source,
                evidence_class=evidence_class,
                rights_reference=reference,
                expires_ns=expiry,
            )
            bundle = writer.publish(
                {**writer.current.facts, "evidence:" + source: fact},
                {"default_start_ns": START, "default_valid_ns": END},
            )
    value = json.loads(
        render_view(
            root,
            parse_query(
                [
                    ("generation", "1"),
                    ("basis", "observed"),
                    ("resolution", "minute"),
                ]
            ),
            deadline=time.monotonic() + 10,
        )
    )
    assert value["status"] == "ready"
    assert value["bundle"] == bundle.id
    assert value["evidence"] == expected
    lanes = {item["id"]: item for item in value["lanes"]}
    if "authorized-scenario" in sources:
        zones = lanes["zones"]
        assert zones["status"] == "ready"
        bins = [
            dict(zip(zones["columns"], item["values"]))
            for item in zones["rows"]
            if item["values"][zones["columns"].index("Price low")] is not None
        ]
        assert {
            (
                item["Side"],
                item["Price low"],
                item["Price high"],
                item["Base size"],
                item["Schedule"],
                item["Mark"],
            )
            for item in bins
        } == {
            ("long", "90", "95", "1", "test-linear", "100"),
            ("short", "105", "110", "1", "test-linear", "100"),
        }
    if "binance_sensor" in sources:
        assert lanes["flow"]["rows"]
        assert lanes["flow"]["status"] != "unavailable"


@pytest.mark.parametrize(
    ("evidence_class", "has_rights", "servable"),
    [
        ("historical_archive", True, True),
        ("historical_archive", False, False),
        ("hypothetical", True, False),
    ],
)
def test_archive_classification_does_not_replace_serving_rights(
    tmp_path, evidence_class, has_rights, servable
):
    from src.market_intelligence.view import render_view

    catalog, first = archive_bundle(tmp_path)
    original = next(iter(first.facts.values()))
    metadata = {**original.meta, "evidence_class": evidence_class}
    if has_rights:
        # Authored archive bytes with a current historical retention decision,
        # not provider access or authority for a different semantic data class.
        metadata.update(
            rights_reference="test-scoped-license",
            rights_expires_ns=time.time_ns() + 10**12,
        )
    with catalog.writer("archive classification and rights regression") as writer:
        fact = writer.put(tmp_path / "closed.parquet", metadata)
        writer.publish({"archive:spot:aggTrades:2025-01-01": fact}, dict(first.context))
    value = json.loads(
        render_view(catalog.root, query(), deadline=time.monotonic() + 10)
    )
    assert value["status"] == "ready"
    assert value["evidence"] == evidence_class
    lanes = {item["id"]: item for item in value["lanes"]}
    if servable:
        flow = lanes["flow"]
        signed = flow["columns"].index("signed_BTC")
        assert any(item["values"][signed] == "1" for item in flow["rows"])
        assert lanes["datasets"]["rows"]
        assert flow["source"].startswith("Authorized historical")
    else:
        for name in ("datasets", "flow"):
            assert lanes[name]["status"] == "unavailable"
            assert not lanes[name]["rows"]
            assert not lanes[name]["tiles"]


@pytest.mark.parametrize(
    ("key", "metadata"),
    [
        ("evidence-rights:unsafe-packet", {}),
        (
            "evidence-rights:unsafe-packet",
            {"schema": "market-intelligence.evidence.v1", "evidence_class": "unknown"},
        ),
        ("evidence-rights:unsafe-packet", {"evidence_class": ["market"]}),
        ("unrecognized-data", {"schema": "market-intelligence.evidence-rights.v1"}),
    ],
)
def test_unknown_data_cannot_hide_behind_rights_prefix_or_controlled_context(
    tmp_path, key, metadata
):
    from src.market_intelligence.view import render_view

    catalog, first = archive_bundle(tmp_path)
    with catalog.writer("unsafe packet classification regression") as writer:
        unknown = writer.put(tmp_path / "closed.parquet", metadata)
        writer.publish(
            {**first.facts, key: unknown},
            dict(first.context),
        )
    value = json.loads(
        render_view(catalog.root, query(), deadline=time.monotonic() + 10)
    )
    assert value["status"] == "ready"
    assert value["evidence"] == "unclassified"
    assert next(item for item in value["lanes"] if item["id"] == "flow")["rows"]


def test_server_configuration_is_captured_once_without_catalog_initialization(
    tmp_path, monkeypatch
):
    root = tmp_path / "configured-missing-catalog"
    monkeypatch.setenv("LOB_INTELLIGENCE_ROOT", str(root))
    app = create_app(object(), frontend_dist=tmp_path / "missing-ui")
    monkeypatch.delenv("LOB_INTELLIGENCE_ROOT")
    response = TestClient(app, base_url="http://127.0.0.1").get(URL)
    assert response.json()["reason"] == "catalog_unavailable"
    assert not root.exists()


def test_concurrent_revision_requests_do_not_share_generation_or_result_owner(tmp_path):
    catalog, first = archive_bundle(tmp_path)
    _, second = archive_bundle(tmp_path, quantity="2.00000000", catalog=catalog)

    async def scenario():
        app, reader = app_for(catalog.root)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://local",
        ) as client:
            old, current = await asyncio.gather(
                client.get(URL + f"&bundle={first.id}&known_ns={first.known_ns}"),
                client.get(
                    URL.replace("generation=1", "generation=99")
                    + f"&bundle={second.id}"
                ),
            )
            assert (old.json()["bundle"], old.json()["generation"]) == (first.id, "1")
            assert (current.json()["bundle"], current.json()["generation"]) == (
                second.id,
                "99",
            )
        await reader.close()

    asyncio.run(scenario())


def test_one_pin_covers_real_projectors_and_serialization(tmp_path, monkeypatch):
    from src.market_intelligence.catalog import Catalog
    from src.market_intelligence.view import render_view
    import src.market_intelligence.view as module

    catalog, bundle = archive_bundle(tmp_path)
    original_pin, original_encode = Catalog.pin, module.encode_view
    pins, active = [], []

    @contextmanager
    def pin(self, *args, **kwargs):
        pins.append(kwargs)
        with original_pin(self, *args, **kwargs) as pinned:
            active.append(pinned.id)
            try:
                yield pinned
            finally:
                active.pop()

    def encode(value, check=lambda: None):
        assert active == [bundle.id]
        return original_encode(value, check)

    monkeypatch.setattr(Catalog, "pin", pin)
    monkeypatch.setattr(module, "encode_view", encode)
    payload = render_view(catalog.root, query(), deadline=time.monotonic() + 10)
    assert json.loads(payload)["status"] == "ready"
    assert len(pins) == 1 and pins[0]["verify_all"] is False
    assert not active


def test_unauthorized_packet_does_not_withhold_authorized_archive_rows(tmp_path):
    from src.market_intelligence.evidence import encode_packet
    from src.market_intelligence.view import render_view

    catalog, first = archive_bundle(tmp_path)
    buffer, meta = encode_packet(
        "blocked-roster",
        [
            {
                "kind": "roster",
                "valid_ns": START,
                "known_ns": START,
                "key": "protocol-a",
                "payload": {"member_id": "protocol-a", "dexes": [""], "public": True},
            }
        ],
        source="controlled",
        evidence_class="controlled",
        rights_reference="authored-controlled-fixture",
        expires_ns=2**63 - 1,
    )
    staged = tmp_path / "blocked.parquet"
    staged.write_bytes(buffer.to_pybytes())
    with catalog.writer("deliberately unauthorized packet fixture") as writer:
        facts = dict(first.facts)
        facts["evidence:blocked-roster"] = writer.put(staged, meta)
        # No test_only authority: codec output alone must not confer read rights.
        writer.publish(facts, dict(first.context))
    value = json.loads(
        render_view(catalog.root, query(), deadline=time.monotonic() + 10)
    )
    lanes = {item["id"]: item for item in value["lanes"]}
    assert value["status"] == "ready"
    assert lanes["flow"]["rows"] and lanes["datasets"]["rows"]
    assert lanes["cohort"]["status"] == "unavailable" and not lanes["cohort"]["rows"]
    assert "authorization" in lanes["cohort"]["note"].lower()


def test_selected_bytes_are_verified_without_hashing_unselected_history(tmp_path):
    from src.market_intelligence.view import render_view

    catalog, first = archive_bundle(tmp_path)
    staged = tmp_path / "unused-history"
    staged.write_bytes(b"unselected controlled history")
    with catalog.writer("unselected history fixture") as writer:
        old = writer.put(
            staged,
            {
                "leg": "spot",
                "product": "aggTrades",
                "period": "2024-12-31",
                "start_ns": START - 86400_000_000_000,
                "end_ns": START,
                "evidence_class": "controlled",
            },
        )
        writer.publish(
            {**first.facts, "archive:spot:aggTrades:2024-12-31": old},
            dict(first.context),
        )
    (catalog.root / "objects" / old.sha256).write_bytes(b"corrupt unselected history")
    value = json.loads(
        render_view(catalog.root, query(), deadline=time.monotonic() + 10)
    )
    assert next(item for item in value["lanes"] if item["id"] == "flow")["rows"]
    selected = next(iter(first.facts.values()))
    (catalog.root / "objects" / selected.sha256).write_bytes(b"corrupt selected bytes")
    refused = json.loads(
        render_view(catalog.root, query(), deadline=time.monotonic() + 10)
    )
    flow = next(item for item in refused["lanes"] if item["id"] == "flow")
    assert flow["status"] == "unavailable" and flow["note"] == "integrity_error"
    assert not flow["rows"]


def test_rights_expiring_during_serialization_withhold_only_affected_lanes(
    tmp_path, monkeypatch
):
    import src.market_intelligence.view as module

    catalog, first = archive_bundle(tmp_path)
    expiry = time.time_ns() + 60_000_000_000
    staged = tmp_path / "closed.parquet"
    original = next(iter(first.facts.values()))
    with catalog.writer("controlled response rights horizon") as writer:
        fact = writer.put(staged, {**original.meta, "rights_expires_ns": expiry})
        writer.publish({"archive:spot:aggTrades:2025-01-01": fact}, dict(first.context))
    now = expiry - 1
    original_encode = module.encode_view

    def encode(value, check=lambda: None):
        nonlocal now
        result = original_encode(value, check)
        now = expiry
        return result

    monkeypatch.setattr(module.time, "time_ns", lambda: now)
    monkeypatch.setattr(module, "encode_view", encode)
    value = json.loads(
        module.render_view(catalog.root, query(), deadline=time.monotonic() + 10)
    )
    lanes = {item["id"]: item for item in value["lanes"]}
    assert value["status"] == "ready"
    assert lanes["flow"]["note"] == lanes["datasets"]["note"] == "rights_expired"
    assert not lanes["flow"]["rows"]
    assert lanes["cohort"]["note"] != "rights_expired"


async def child(code, *arguments):
    return await asyncio.create_subprocess_exec(
        sys.executable,
        "-B",
        "-c",
        code,
        *map(str, arguments),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )


def test_cancelled_request_retains_admission_until_children_are_reaped(
    tmp_path, monkeypatch
):
    async def scenario():
        app, reader = app_for(tmp_path)
        release_spawn = asyncio.Event()
        started = asyncio.Event()
        processes = []
        entered = 0

        async def spawn(descriptor, deadline):
            nonlocal entered
            entered += 1
            if entered == 2:
                started.set()
            await release_spawn.wait()
            process = await child("import time; time.sleep(30)")
            processes.append(process)
            return process

        monkeypatch.setattr(reader, "_spawn", spawn)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://local"
        ) as client:
            requests = [asyncio.create_task(client.get(URL)) for _ in range(2)]
            await asyncio.wait_for(started.wait(), 2)
            for request in requests:
                request.cancel()
            await asyncio.gather(*requests, return_exceptions=True)
            rejected = await client.get(URL)
            assert rejected.json()["reason"] == "busy"
            assert len(reader._jobs) == 2
            release_spawn.set()
            await asyncio.wait_for(reader.close(), 3)
            assert all(process.returncode is not None for process in processes)
            assert not reader._jobs

    asyncio.run(scenario())


def test_disconnect_kills_pinned_child_before_admission_is_released(
    tmp_path, monkeypatch
):
    from src.market_intelligence.catalog import Catalog

    catalog, _ = archive_bundle(tmp_path)

    async def scenario():
        app, reader = app_for(catalog.root)
        pinned = asyncio.Event()
        delivered = asyncio.Event()
        process_holder = []

        async def spawn(descriptor, deadline):
            process = await child(
                "from pathlib import Path\nfrom src.market_intelligence.catalog import Catalog\n"
                "import sys,time\nwith Catalog(Path(sys.argv[1])).pin(verify_all=False):\n"
                " print('pinned', flush=True)\n time.sleep(30)\n",
                catalog.root,
            )
            process_holder.append(process)
            assert await asyncio.wait_for(process.stdout.readline(), 2) == b"pinned\n"
            pinned.set()
            return process

        monkeypatch.setattr(reader, "_spawn", spawn)
        received = False

        async def receive():
            nonlocal received
            if not received:
                received = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await pinned.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body":
                delivered.set()

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/v1/intelligence/view",
            "raw_path": b"/api/v1/intelligence/view",
            "query_string": BASE.encode(),
            "headers": [],
            "client": ("127.0.0.1", 1),
            "server": ("127.0.0.1", 80),
            "root_path": "",
        }
        await asyncio.wait_for(app(scope, receive, send), 3)
        await asyncio.wait_for(reader.close(), 3)
        assert delivered.is_set()
        assert process_holder[0].returncode is not None
        assert not reader._jobs
        # Nonblocking GC needs the exclusive retention lock; child work is gone.
        assert isinstance(Catalog(catalog.root).gc(), dict)

    asyncio.run(scenario())


def test_absolute_deadline_kills_silent_child_and_bounds_output(tmp_path, monkeypatch):
    async def scenario():
        reader = IntelligenceReader(tmp_path)
        processes = []

        async def slow(descriptor, deadline):
            process = await child("import time; time.sleep(30)")
            processes.append(process)
            return process

        monkeypatch.setattr(reader, "_spawn", slow)
        task, _ = reader.start(query(), time.monotonic() + 0.15)
        result = json.loads(await asyncio.wait_for(task, 2))
        assert result["reason"] == "deadline_exceeded"
        assert processes[-1].returncode is not None and not reader._jobs

        async def closed_stdout(descriptor, deadline):
            process = await child("import os,time; os.close(1); time.sleep(30)")
            processes.append(process)
            return process

        monkeypatch.setattr(reader, "_spawn", closed_stdout)
        task, _ = reader.start(query(), time.monotonic() + 0.15)
        result = json.loads(await asyncio.wait_for(task, 2))
        assert result["reason"] == "deadline_exceeded"
        assert processes[-1].returncode is not None and not reader._jobs

        async def noisy(descriptor, deadline):
            process = await child(
                "import sys,time; sys.stdout.buffer.write(b'x' * (3*1024*1024)); sys.stdout.flush(); time.sleep(30)"
            )
            processes.append(process)
            return process

        monkeypatch.setattr(reader, "_spawn", noisy)
        task, _ = reader.start(query(), time.monotonic() + 3)
        payload = await asyncio.wait_for(task, 3)
        assert json.loads(payload)["reason"] == "resource_limit"
        assert len(payload) <= MAX_RESPONSE_BYTES
        assert processes[-1].returncode is not None and not reader._jobs
        await reader.close()

    asyncio.run(scenario())
