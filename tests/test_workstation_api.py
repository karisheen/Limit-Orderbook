"""Offline consumer boundaries over real full-scenario analytics/replay paths."""

import asyncio
from dataclasses import replace
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from src.workstation.api import create_app
from src.workstation.demo import create_demo
from src.workstation.replay import ReplaySession
from src.workstation.runtime import LIVE_QUEUE_BYTES, TerminalRuntime


@pytest.fixture(scope="module")
def terminal():
    runtime = TerminalRuntime(max_sessions=2)
    with TestClient(create_app(runtime), base_url="http://127.0.0.1") as client:
        yield client


@pytest.fixture(autouse=True)
def clean_sessions(terminal):
    yield
    for session in terminal.get("/api/v1/sessions").json()["sessions"]:
        terminal.delete("/api/v1/sessions/" + session["id"])


def new_session(client):
    response = client.post("/api/v1/sessions", json={"mode": "demo"})
    assert response.status_code == 201, response.text
    return response.json()


def action(client, frame, action, **options):
    return client.post(
        "/api/v1/replay",
        json={
            "session_id": frame["session_id"],
            "generation": frame["generation"],
            "action": action,
            **options,
        },
    )


def test_full_demo_is_honest_exact_and_ready(terminal):
    assert terminal.get("/health/live").json() == {"live": True}
    assert terminal.get("/health/ready").status_code == 503
    frame = new_session(terminal)
    assert frame["source"]["synthetic"] is True
    assert frame["source"]["recording"] is False
    assert frame["book"] is not None
    assert isinstance(frame["book"]["bids"][0]["price"], str)
    assert isinstance(frame["book"]["asof"]["ingest_ordinal"], str)
    assert frame["analytics"]["instrument_id"] == frame["selection"]["instrument_id"]
    assert terminal.get("/health/ready").status_code == 200


def test_catalog_validators_are_scoped_exact_and_refresh_source_evidence(
    terminal, monkeypatch
):
    import threading

    import src.workstation.runtime as runtime_module

    frame = new_session(terminal)
    runtime = terminal.app.state.runtime
    source_id = frame["source"]["id"]
    scoped_url = "/api/v1/instruments?source_id=" + source_id
    narrow_id = "catalog-narrow-fixture"
    narrow_url = "/api/v1/instruments?source_id=" + narrow_id
    instrument = runtime.source_instruments[source_id][0]
    monkeypatch.setitem(
        runtime.sources, narrow_id, {**runtime.sources[source_id], "id": narrow_id}
    )
    monkeypatch.setitem(runtime.source_instruments, narrow_id, (instrument,))
    original_dto = runtime_module.dto
    conversions = []
    worker_threads = []

    def counted_dto(value):
        conversions.append(value)
        worker_threads.append(threading.current_thread().name)
        return original_dto(value)

    monkeypatch.setattr(runtime_module, "dto", counted_dto)
    root = terminal.get("/api/v1/instruments")
    scoped = terminal.get(scoped_url)
    narrow = terminal.get(narrow_url)
    assert root.status_code == scoped.status_code == narrow.status_code == 200
    assert len(conversions) == 3
    assert all(name.startswith("terminal-catalog") for name in worker_threads)
    assert root.headers["cache-control"] == "private, no-cache"
    assert root.headers["etag"].startswith('"')
    assert root.headers["etag"].endswith('"')
    assert root.json()["version"] == "1"
    assert len(narrow.json()["instruments"]) == 1
    assert narrow.headers["etag"] != root.headers["etag"]

    for path, cached in (
        ("/api/v1/instruments", root),
        (scoped_url, scoped),
        (narrow_url, narrow),
        ("/api/v1/instruments", root),
    ):
        response = terminal.get(path, headers={"If-None-Match": cached.headers["etag"]})
        assert response.status_code == 304
        assert response.content == b""
        assert response.headers["etag"] == cached.headers["etag"]
        assert response.headers["cache-control"] == "private, no-cache"
    # Revalidation must not serialize again when root/source requests alternate.
    assert len(conversions) == 3
    for validator in (
        "W/" + narrow.headers["etag"],
        '"other", ' + narrow.headers["etag"],
        "*",
    ):
        assert (
            terminal.get(narrow_url, headers={"If-None-Match": validator}).status_code
            == 304
        )
    different = terminal.get(
        narrow_url, headers={"If-None-Match": root.headers["etag"]}
    )
    assert different.status_code == 200
    assert different.content == narrow.content
    assert (
        terminal.get(
            "/api/v1/instruments?source_id=missing",
            headers={"If-None-Match": "*"},
        ).status_code
        == 404
    )

    monkeypatch.setitem(runtime.sources[source_id], "status", "unavailable")
    monkeypatch.setitem(
        runtime.sources[source_id], "reasons", ["catalog_source_changed"]
    )
    changed = terminal.get(
        scoped_url, headers={"If-None-Match": scoped.headers["etag"]}
    )
    assert changed.status_code == 200
    assert changed.headers["etag"] != scoped.headers["etag"]
    source = next(item for item in changed.json()["sources"] if item["id"] == source_id)
    assert source["status"] == "unavailable"
    assert source["reasons"] == ["catalog_source_changed"]
    assert (
        terminal.get(
            scoped_url, headers={"If-None-Match": changed.headers["etag"]}
        ).status_code
        == 304
    )

    current = terminal.get(narrow_url)
    changed_instrument = replace(
        instrument, metadata_version=instrument.metadata_version + "-catalog-change"
    )
    monkeypatch.setitem(runtime.source_instruments, narrow_id, (changed_instrument,))
    metadata = terminal.get(
        narrow_url, headers={"If-None-Match": current.headers["etag"]}
    )
    assert metadata.status_code == 200
    assert (
        metadata.json()["instruments"][0]["metadata_version"]
        == changed_instrument.metadata_version
    )
    assert metadata.headers["etag"] != current.headers["etag"]
    monkeypatch.setattr(runtime, "demo_id", narrow_id)
    preferred = terminal.get(
        narrow_url, headers={"If-None-Match": metadata.headers["etag"]}
    )
    assert preferred.status_code == 200
    assert preferred.json()["preferred_source_id"] == narrow_id
    assert preferred.headers["etag"] != metadata.headers["etag"]


def test_clients_seek_and_selection_are_independent_without_future_history(terminal):
    first, second = new_session(terminal), new_session(terminal)
    initial_second = second["replay"]["cursor"]
    stepped = action(terminal, first, "step", count=40).json()
    assert int(stepped["replay"]["cursor"]["delivery_index"]) > int(
        first["replay"]["cursor"]["delivery_index"]
    )
    assert (
        terminal.get("/api/v1/sessions/" + second["session_id"]).json()["replay"][
            "cursor"
        ]
        == initial_second
    )
    reset = action(terminal, stepped, "reset").json()
    assert reset["book"] is None
    assert reset["analytics"] is None
    assert reset["replay"]["cursor"]["delivery_index"] == "0"
    history = terminal.get(
        "/api/v1/history",
        params={
            "session_id": first["session_id"],
            "generation": reset["generation"],
            "end_delivery": 999999,
        },
    ).json()
    assert history["events"] == []
    assert action(terminal, first, "step").status_code == 409
    catalog = terminal.get("/api/v1/instruments").json()["instruments"]
    eth = next(
        item
        for item in catalog
        if item["venue"] == "coinbase" and item["base"]["ticker"] == "ETH"
    )
    selected = terminal.post(
        "/api/v1/subscriptions",
        json={
            "session_id": second["session_id"],
            "generation": second["generation"],
            "instrument_id": eth["instrument_id"],
        },
    ).json()
    assert selected["book"]["instrument_id"] == eth["instrument_id"]
    assert (
        terminal.get("/api/v1/sessions/" + first["session_id"]).json()["selection"]
        == first["selection"]
    )


def test_costs_use_real_depth_and_explicit_fee_provenance(terminal):
    frame = new_session(terminal)
    request = {
        "session_id": frame["session_id"],
        "generation": frame["generation"],
        "side": "buy",
        "quote_budget": "500",
    }
    gross = terminal.post("/api/v1/costs", json=request)
    assert gross.status_code == 200, gross.text
    estimate = gross.json()["estimate"]
    assert Decimal(estimate["filled_base_quantity"]) > 0
    assert estimate["fee_amount"] is None
    assert estimate["effective_price"] is None
    net = terminal.post(
        "/api/v1/costs",
        json={
            **request,
            "fee_bps": "10",
            "fee_provenance": "explicit user assumption",
            "fee_date": "2026-11-01",
        },
    )
    assert net.status_code == 200, net.text
    assert Decimal(net.json()["estimate"]["fee_amount"]) > 0
    assert Decimal(net.json()["estimate"]["effective_price"]) > Decimal(
        net.json()["estimate"]["vwap"]
    )
    assert net.json()["matrix"]
    assert (
        terminal.post(
            "/api/v1/costs", json={**request, "base_quantity": "1"}
        ).status_code
        == 422
    )
    assert (
        terminal.post("/api/v1/costs", json={**request, "fee_bps": "0"}).status_code
        == 422
    )


def test_origin_capacity_bounds_and_released_capacity(terminal):
    assert (
        terminal.post(
            "/api/v1/sessions", json={}, headers={"origin": "https://evil.invalid"}
        ).status_code
        == 403
    )
    assert (
        terminal.get("/health/live", headers={"host": "evil.invalid"}).status_code
        == 400
    )
    assert terminal.post("/api/v1/sessions", content=b"x" * 65537).status_code == 413
    one, two = new_session(terminal), new_session(terminal)
    assert terminal.post("/api/v1/sessions", json={}).status_code == 503
    assert action(terminal, one, "step", count=1001).status_code == 422
    assert action(terminal, one, "speed", speed="NaN").status_code == 422
    assert (
        terminal.post(
            "/api/v1/sessions", json={"mode": "replay", "source_id": "/etc/passwd"}
        ).status_code
        == 404
    )
    terminal.delete("/api/v1/sessions/" + two["session_id"])
    assert new_session(terminal)["session_id"] != two["session_id"]


def test_websocket_ack_and_disconnect_release_session(terminal):
    frame = new_session(terminal)
    with terminal.websocket_connect(
        "ws://127.0.0.1/api/v1/stream?session_id=" + frame["session_id"]
    ) as socket:
        first = socket.receive_json()
        socket.send_json(
            {
                "type": "ack",
                "frame_id": first["frame_id"],
                "browser_receive_to_paint_ms": 1.25,
            }
        )
        second = socket.receive_json()
        assert int(second["frame_id"]) > int(first["frame_id"])
        assert second["telemetry"]["publish_to_ack_upper_bound_ms"] is not None
        assert second["telemetry"]["browser_receive_to_paint_ms"] == 1.25
    assert terminal.get("/api/v1/sessions/" + frame["session_id"]).status_code == 404


def test_memory_source_uses_same_raw_and_normalized_reducer_and_backward_seek(
    memory_source,
):
    source = memory_source
    raw, normalized = ReplaySession(source, mode="raw"), ReplaySession(source)
    try:
        raw.step(200)
        normalized.step(200)
        assert raw.book_hash == normalized.book_hash
        initial = normalized.state_hash
        normalized.step(50)
        normalized.seek_delivery(200)
        assert normalized.state_hash == initial
        assert normalized.cursor.delivery_index == 200
        assert not hasattr(source, "manifest")
        assert source.descriptor.recording is False
    finally:
        raw.close()
        normalized.close()


def test_managed_recording_readers_have_independent_thread_owners(tmp_path):
    async def capture():
        with await create_demo(tmp_path, duration_seconds=2) as result:
            return result.reader.path

    path = asyncio.run(capture())
    runtime = TerminalRuntime(captures=(path,))
    with TestClient(create_app(runtime), base_url="http://127.0.0.1") as client:
        # Catalog verification is off-loop and independent of demo first data.
        demo = new_session(client)
        client.delete("/api/v1/sessions/" + demo["session_id"])

        async def catalog_ready():
            await runtime.demo_task

        client.portal.call(catalog_ready)
        sources = client.get("/api/v1/instruments").json()["sources"]
        capture_source = next(
            source for source in sources if source["mode"] == "replay"
        )
        assert capture_source["status"] == "ready"
        assert capture_source["synthetic"] is True
        assert capture_source["recording"] is True
        one = client.post(
            "/api/v1/sessions",
            json={"mode": "replay", "source_id": capture_source["id"]},
        ).json()
        two = client.post(
            "/api/v1/sessions",
            json={"mode": "replay", "source_id": capture_source["id"]},
        ).json()
        scoped = client.get(
            "/api/v1/instruments", params={"source_id": capture_source["id"]}
        ).json()
        selected_metadata = next(
            item
            for item in scoped["instruments"]
            if item["instrument_id"] == one["selection"]["instrument_id"]
        )
        assert selected_metadata["metadata_version"] == one["book"]["metadata_version"]
        assert (
            client.get(
                "/api/v1/instruments", params={"source_id": "/arbitrary/path"}
            ).status_code
            == 404
        )
        assert action(client, one, "step", count=5).status_code == 200
        assert action(client, two, "reset").status_code == 200
        assert (
            client.get("/api/v1/sessions/" + one["session_id"]).json()["book"]
            is not None
        )


def test_public_recorded_catalog_does_not_classify_negated_prose_as_synthetic(
    tmp_path, monkeypatch
):
    async def capture():
        with await create_demo(tmp_path, duration_seconds=1) as result:
            return result.reader.path

    path = asyncio.run(capture())
    runtime = TerminalRuntime(captures=(path,))
    descriptor = runtime._capture_descriptor

    def public_metadata(path):
        manifest, identity = descriptor(path)
        # Exercise classification of public-producer metadata independently from
        # fixture content. Do not open a session under this deliberately changed pin.
        return replace(
            manifest,
            config=(("capture_scope", "selected_public_book_and_trades"),),
            provenance="Actual public exchange bytes; no synthetic overlays.",
        ), identity

    monkeypatch.setattr(runtime, "_capture_descriptor", public_metadata)
    with TestClient(create_app(runtime), base_url="http://127.0.0.1") as client:

        async def catalog_ready():
            await runtime.demo_task

        client.portal.call(catalog_ready)
        source = next(
            source
            for source in client.get("/api/v1/instruments").json()["sources"]
            if source["mode"] == "replay"
        )
        assert source["synthetic"] is False
        assert source["recording"] is True


def test_controls_join_playback_and_reject_future_or_unknown_selection(terminal):
    frame = new_session(terminal)
    playing = action(terminal, frame, "play").json()
    assert playing["status"] == "playing"
    sped = action(terminal, playing, "speed", speed="2").json()
    assert sped["status"] == "playing"
    assert sped["replay"]["speed"] == "2"
    paused = action(terminal, sped, "pause").json()
    assert paused["status"] == "paused"
    assert (
        terminal.get("/api/v1/sessions/" + frame["session_id"]).json()["replay"][
            "cursor"
        ]
        == paused["replay"]["cursor"]
    )
    assert (
        action(terminal, paused, "seek", delivery_index="999999999").status_code == 422
    )
    assert (
        terminal.post(
            "/api/v1/subscriptions",
            json={
                "session_id": frame["session_id"],
                "generation": frame["generation"],
                "instrument_id": "not-an-instrument",
            },
        ).status_code
        == 422
    )
    unchanged = terminal.get("/api/v1/sessions/" + frame["session_id"]).json()
    assert unchanged["generation"] == paused["generation"]
    assert unchanged["selection"] == paused["selection"]
    history = terminal.get(
        "/api/v1/history",
        params={
            "session_id": frame["session_id"],
            "generation": frame["generation"],
            "end_delivery": 999999,
            "limit": 1,
        },
    ).json()
    assert len(history["events"]) == 1
    assert history["truncated"] is True
    assert int(history["events"][0]["ingest_ordinal"]) <= int(
        paused["replay"]["cursor"]["ordinal"]
    )


def test_unknown_fee_and_prefunding_are_distinct_exclusions(terminal):
    frame = new_session(terminal)
    request = {
        "session_id": frame["session_id"],
        "generation": frame["generation"],
        "side": "buy",
        "base_quantity": "0.01",
        "fee_bps": "0",
        "fee_date": "2026-11-01",
        "fee_provenance": "explicit zero-fee assumption",
        "inventory": [{"venue": "coinbase", "asset_id": "USD", "available": "0"}],
    }
    response = terminal.post("/api/v1/costs", json=request)
    assert response.status_code == 200, response.text
    assert response.json()["estimate"]["fee_amount"] == "0"
    pairs = response.json()["matrix"]
    constrained = [
        pair
        for pair in pairs
        if pair["buy_instrument_id"] == frame["selection"]["instrument_id"]
    ]
    assert all(not pair["eligible"] for pair in constrained)
    instruments = {
        item["instrument_id"]: item
        for item in terminal.get(
            "/api/v1/instruments", params={"source_id": frame["source"]["id"]}
        ).json()["instruments"]
    }
    spot_pairs = [
        pair
        for pair in constrained
        if instruments[pair["sell_instrument_id"]]["market_type"] == "spot"
    ]
    assert len(spot_pairs) == 3
    assert all(Decimal(pair["feasible_base_quantity"]) == 0 for pair in spot_pairs)
    assert all(pair["net"] is None for pair in constrained)


def test_overloaded_analytical_client_never_presents_silently_truncated_state(
    memory_source,
):
    from src.workstation.runtime import ClientSession, RuntimeFailure
    from src.workstation.subscriptions import SubscriptionRegistry

    async def scenario():
        registry = SubscriptionRegistry()
        runtime = TerminalRuntime(registry=registry)
        source = memory_source
        replay = ReplaySession(source)
        session = ClientSession(runtime, "live", "live")
        runtime.sessions[session.id] = session
        runtime.sources["live"] = {
            "id": "live",
            "mode": "live",
            "label": "test public callback boundary",
            "status": "ready",
            "synthetic": False,
            "recording": False,
            "duration_ns": None,
            "streams": 24,
            "reasons": [],
        }
        session.status = "live"
        session.live_stream_ids = frozenset(
            spec.stream_id for spec in source.descriptor.streams
        )
        session.live_keys = frozenset(spec.key for spec in source.descriptor.streams)
        # This fixture owns every source lane; none is an optional comparison.
        session.primary_keys = session.live_keys
        try:
            for _ in range(257):
                batch = replay.step()[0]
                session.offer(batch.events, replay.books())
            assert session.live_queue.qsize() <= 256
            assert session.live_bytes <= LIVE_QUEUE_BYTES
            assert session.telemetry["overflows"] == 1
            frame = await session.frame()
            assert frame["status"] == "unavailable"
            assert frame["book"] is None and frame["analytics"] is None
            assert frame["health"]["ready"] is False
            with pytest.raises(RuntimeFailure):
                session.check("1")
        finally:
            replay.close()
            await runtime.close()
            await registry.close()

    asyncio.run(scenario())


def test_readiness_is_nonpublishing_and_unaffected_by_busy_history_owner(terminal):
    frame = new_session(terminal)
    session = terminal.app.state.runtime.sessions[frame["session_id"]]
    before = (
        session.frame_sequence,
        dict(session.pending_acks),
        dict(session.telemetry),
        session.last_access,
    )
    terminal.portal.call(session.lock.acquire)
    try:
        for _ in range(70):
            assert terminal.get("/health/ready").status_code == 200
        assert (
            session.frame_sequence,
            dict(session.pending_acks),
            dict(session.telemetry),
            session.last_access,
        ) == before
    finally:

        async def release_owner():
            session.lock.release()

        terminal.portal.call(release_owner)


@pytest.mark.parametrize(
    "fees",
    [
        {"fee_bps": "0"},
        {"fee_provenance": "explicit assumption"},
        {"fee_date": "2026-11-01"},
        {"fee_bps": "0", "fee_provenance": "explicit assumption"},
        {"fee_bps": "0", "fee_date": "2026-11-01"},
        {"fee_provenance": "explicit assumption", "fee_date": "2026-11-01"},
    ],
)
def test_fee_assumption_group_rejects_every_partial_group(terminal, fees):
    frame = new_session(terminal)
    response = terminal.post(
        "/api/v1/costs",
        json={
            "session_id": frame["session_id"],
            "generation": frame["generation"],
            "side": "buy",
            "base_quantity": "0.01",
            **fees,
        },
    )
    assert response.status_code == 422


def test_failed_paper_resume_preserves_active_projection_and_generation(
    terminal, monkeypatch
):
    from src.workstation import paper

    # Real resource-bound fault, not a mocked replay/adoption exception.
    monkeypatch.setattr(paper, "MAX_DELAYED_BOOKS", 32)
    frame = new_session(terminal)
    identity = {"session_id": frame["session_id"], "generation": frame["generation"]}
    instrument = next(
        item
        for item in terminal.get("/api/v1/instruments").json()["instruments"]
        if item["instrument_id"] == frame["selection"]["instrument_id"]
    )
    configuration = {
        "balances": [
            {
                "venue": instrument["venue"],
                "asset_id": instrument["quote"]["asset_id"],
                "available": "100000",
                "provenance": "explicit regression funds",
            }
        ],
        "fees": [
            {
                "instrument_id": instrument["instrument_id"],
                "fee_bps": "5",
                "fee_provenance": "explicit regression assumption",
                "fee_date": "2026-11-01",
                "fee_asset_id": instrument["quote"]["asset_id"],
            }
        ],
        "feed_latency_ns": "86400000000000",
        "decision_latency_ns": "0",
        "order_latency_ns": "1",
    }
    delayed = terminal.post(
        "/api/v1/paper/configure", json={**identity, **configuration}
    )
    assert delayed.status_code == 200, delayed.text
    delayed_id = delayed.json()["snapshot"]["run"]["run_id"]
    submitted = terminal.post(
        "/api/v1/paper/orders",
        json={
            **identity,
            "instrument_id": instrument["instrument_id"],
            "side": "buy",
            "quantity": "0.01",
            "order_type": "market",
        },
    )
    assert submitted.status_code == 200, submitted.text
    archived = terminal.post(
        "/api/v1/paper/archive", json={**identity, "run_id": delayed_id}
    )
    assert archived.status_code == 200
    archive_before = archived.json()["snapshot"]
    assert archive_before["orders"][0]["status"] == "pending"
    active = terminal.post(
        "/api/v1/paper/configure",
        json={**identity, **configuration, "feed_latency_ns": "0"},
    )
    assert active.status_code == 200, active.text
    active_id = active.json()["snapshot"]["run"]["run_id"]
    stepped = action(terminal, frame, "step", count=500)
    assert stepped.status_code == 200, stepped.text
    session = terminal.app.state.runtime.sessions[frame["session_id"]]

    def fingerprint():
        return (
            session.replay.state_hash,
            session.replay.cursor,
            session.generation,
            session.status,
        )

    before = terminal.portal.call(session.work, fingerprint)
    failed = terminal.post(
        "/api/v1/paper/resume", json={**identity, "run_id": delayed_id}
    )
    assert failed.status_code == 422
    assert failed.json()["detail"] == "feed_latency_queue_limit"
    assert terminal.portal.call(session.work, fingerprint) == before
    current = terminal.post("/api/v1/paper/query", json=identity)
    assert current.status_code == 200
    assert current.json()["snapshot"]["run"]["run_id"] == active_id
    archived = terminal.post(
        "/api/v1/paper/archive", json={**identity, "run_id": delayed_id}
    )
    assert archived.status_code == 200
    assert archived.json()["snapshot"] == archive_before
    resumed = terminal.post(
        "/api/v1/paper/resume", json={**identity, "run_id": active_id}
    )
    assert resumed.status_code == 200, resumed.text
    assert int(resumed.json()["generation"]) == int(identity["generation"]) + 1
    assert resumed.json()["replay"]["cursor"] == stepped.json()["replay"]["cursor"]
    assert terminal.post("/api/v1/paper/query", json=identity).status_code == 409


def test_paper_exact_models_capability_and_reduce_only_input(terminal):
    frame = new_session(terminal)
    identity = {"session_id": frame["session_id"], "generation": frame["generation"]}
    instrument_id = frame["selection"]["instrument_id"]
    risk = {
        "instrument_id": instrument_id,
        "leverage": "3",
        "maintenance_margin_rate": "0.01234567890123456789",
        "liquidation_fee_rate": "0.0001234567890123456789",
        "provenance": "explicit modeled regression assumptions",
        "asof_wall_ns": "1",
    }
    funding = {
        "instrument_id": instrument_id,
        "mode": "events",
        "provenance": "explicit dated regression model",
        "asof_wall_ns": "1",
        "events": [
            {"wall_ns": "9007199254740993", "rate": "-0.0001234567890123456789"},
            {"wall_ns": "9007199254740994", "rate": "0.0001234567890123456789"},
        ],
    }
    response = terminal.post(
        "/api/v1/paper/configure",
        json={
            **identity,
            "balances": [],
            "fees": [],
            "risk_models": [risk],
            "funding_models": [funding],
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    config = payload["snapshot"]["run"]["config"]
    assert config["risk_models"] == [risk]
    assert config["funding_models"][0]["events"] == funding["events"]
    capability = payload["capability"]
    assert capability["instrument_id"] == instrument_id
    assert capability["supported"] is True
    assert capability["reasons"] == []
    assert capability["native_order_constraints"] is not None
    session = terminal.app.state.runtime.sessions[frame["session_id"]]
    pinned = terminal.portal.call(session.work, session._book_spec).instrument
    assert capability["metadata_version"] == pinned.metadata_version
    for invalid in ("true", 1, None):
        rejected = terminal.post(
            "/api/v1/paper/orders",
            json={**identity, "side": "buy", "quantity": "0.1", "reduce_only": invalid},
        )
        assert rejected.status_code == 422
    for name in ("funding_payments_limit", "liquidations_limit"):
        assert (
            terminal.post(
                "/api/v1/paper/query", json={**identity, name: 101}
            ).status_code
            == 422
        )
        assert payload["snapshot"]["presentation"][name] == 20


@pytest.mark.parametrize(
    "funding",
    [
        {"mode": "periodic", "rate": "0.001", "interval_ns": "0", "first_wall_ns": "2"},
        {"mode": "periodic", "rate": "0.001", "interval_ns": "1"},
        {"mode": "none", "rate": "0"},
        {
            "mode": "events",
            "events": [
                {"wall_ns": "2", "rate": "0.001"},
                {"wall_ns": "2", "rate": "-0.001"},
            ],
        },
        {"mode": "events", "events": [{"wall_ns": "2", "rate": 0.001}]},
        {"mode": "none", "provenance": "unknown"},
    ],
)
def test_paper_rejects_invalid_explicit_funding_without_creating_run(terminal, funding):
    frame = new_session(terminal)
    identity = {"session_id": frame["session_id"], "generation": frame["generation"]}
    before = terminal.post("/api/v1/paper/query", json=identity).json()["snapshot"]
    response = terminal.post(
        "/api/v1/paper/configure",
        json={
            **identity,
            "balances": [],
            "fees": [],
            "funding_models": [
                {
                    "instrument_id": frame["selection"]["instrument_id"],
                    "provenance": "explicit regression assumption",
                    "asof_wall_ns": "1",
                    **funding,
                }
            ],
        },
    )
    assert response.status_code == 422, response.text
    assert (
        terminal.post("/api/v1/paper/query", json=identity).json()["snapshot"] == before
    )


def test_paper_accounting_windows_bound_records_before_serialization(
    terminal, monkeypatch
):
    from dataclasses import replace
    from decimal import Decimal
    from src.workstation.api import PaperQuery
    from src.workstation.perpetual import PaperFundingPayment, PaperLiquidation
    from src.workstation import runtime as runtime_module

    frame = new_session(terminal)
    session = terminal.app.state.runtime.sessions[frame["session_id"]]
    snapshot = terminal.portal.call(
        session.work, lambda: session.paper.snapshot(session._now())
    )
    instrument = terminal.portal.call(session.work, session._book_spec).instrument
    payment = PaperFundingPayment(
        instrument.instrument_id,
        instrument.quote.asset_id,
        snapshot.at,
        Decimal("-0.001"),
        Decimal("1"),
        Decimal("100"),
        Decimal("-0.1"),
        "modeled",
    )
    liquidation = PaperLiquidation(
        instrument.instrument_id,
        instrument.quote.asset_id,
        snapshot.at,
        Decimal("1"),
        Decimal("0.5"),
        Decimal("0.5"),
        Decimal("0.01"),
        Decimal("0"),
        (),
    )
    snapshot = replace(
        snapshot, funding_payments=(payment,) * 150, liquidations=(liquidation,) * 120
    )
    original = runtime_module.dto
    serialized_lengths = []

    def bounded_dto(value):
        if (
            isinstance(value, tuple)
            and value
            and isinstance(value[0], (PaperFundingPayment, PaperLiquidation))
        ):
            serialized_lengths.append(len(value))
        return original(value)

    monkeypatch.setattr(runtime_module, "dto", bounded_dto)
    result = runtime_module._paper_presentation(
        snapshot,
        PaperQuery(
            session_id=frame["session_id"],
            generation=frame["generation"],
            funding_payments_limit=2,
            liquidations_limit=3,
        ),
    )
    assert serialized_lengths == [2, 3]
    assert len(result["funding_payments"]) == 2
    assert result["funding_payments"][0]["amount"] == "-0.1"
    assert len(result["liquidations"]) == 3
    assert result["presentation"]["funding_payments_total"] == 150
    assert result["presentation"]["funding_payments_omitted"] == 148
    assert result["presentation"]["liquidations_total"] == 120
    assert result["presentation"]["liquidations_omitted"] == 117
