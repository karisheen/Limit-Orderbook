"""Display admission and persistence boundaries through the production API/CLI.

Every market input is authored; the socket guard admits numeric loopback only.
"""

import asyncio
from contextlib import contextmanager
from html.parser import HTMLParser
import ipaddress
from pathlib import Path
import signal
import socket
import sqlite3
import sys

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.workstation import cli
from src.workstation.adapter_catalog import AdapterCatalog, metadata_status
from src.workstation.adapters.base import TransportRequest
from src.workstation.api import RecordingStart, RecordingStop, create_app
from src.workstation.display_profile import DISPLAY_VENUES, DisplayProfile
from src.workstation.instruments import InstrumentCatalog, MetadataSnapshot
from src.workstation.runtime import RuntimeFailure, TerminalRuntime
from src.workstation.transport import PublicTransportError
from tools.display_fixture import AuthoredMarkets


PRIMARY = "kraken:spot-v2:spot:BTC/USD"
COINBASE_PRIMARY = "coinbase:advanced-trade:spot:BTC-USD"
PUBLIC_DISPLAY_ARGS = (
    "--authorized-venue",
    "coinbase",
    "--authorized-venue",
    "kraken",
    "--confirm-personal-display",
)


@pytest.fixture(autouse=True)
def isolated_network(monkeypatch):
    """Fail even if a collector catches an attempted external connection."""
    attempts = []
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_getaddrinfo = socket.getaddrinfo

    def allowed(host):
        if isinstance(host, bytes):
            host = host.decode("ascii")
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    def check(host):
        if not allowed(host):
            attempts.append(host)
            raise AssertionError("display isolation attempted non-loopback network")

    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            check(address[0])
        return original_connect(sock, address)

    def connect_ex(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            check(address[0])
        return original_connect_ex(sock, address)

    def getaddrinfo(host, *args, **kwargs):
        if host is not None:
            check(host)
        return original_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    for name in ("WEB_CONCURRENCY", "UVICORN_WORKERS"):
        monkeypatch.setenv(name, "1")
    monkeypatch.delenv("LOB_INTELLIGENCE_ROOT", raising=False)
    yield
    assert attempts == []


@pytest.fixture
def no_provider_discovery(monkeypatch):
    calls = []

    async def forbidden(self, *args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("authored display must not discover provider metadata")

    for name in ("discover", "discover_reference", "discover_venue"):
        monkeypatch.setattr(AdapterCatalog, name, forbidden)
    yield calls
    assert calls == []


def profile(fixture=None, *, primary=PRIMARY):
    return DisplayProfile(
        DISPLAY_VENUES,
        primary,
        duration_seconds=60,
        fixture=fixture if fixture is not None else AuthoredMarkets(),
    )


@contextmanager
def display_client(*, fixture=None, frontend_dist=None):
    display = profile(fixture)
    runtime = TerminalRuntime(display=display)
    app = create_app(runtime, frontend_dist=frontend_dist)
    with TestClient(
        app, base_url="http://127.0.0.1", raise_server_exceptions=False
    ) as client:
        yield client, runtime, display
    assert runtime.closed
    assert runtime.sessions == {}
    assert display.registry.snapshot() == ()
    assert display.transport.status()["state"] == "closed"
    assert display.transport.status()["connections"] == 0


def create_session(client, mode="live"):
    payload = {"mode": mode}
    if mode == "live":
        payload.update(source_id="live", instrument_id=PRIMARY)
    response = client.post("/api/v1/sessions", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def identity(frame):
    return {name: frame[name] for name in ("session_id", "generation")}


def no_store(response):
    assert "no-store" in response.headers.get("cache-control", "").lower()


class HtmlMarker(HTMLParser):
    def __init__(self):
        super().__init__()
        self.html = []

    def handle_starttag(self, tag, attrs):
        if tag == "html":
            self.html.append(dict(attrs))


@pytest.mark.parametrize(
    "venues,primary",
    [
        ((), PRIMARY),
        (("kraken", "kraken"), PRIMARY),
        (("okx",), "okx:v5-spot:spot:BTC-USDT"),
        (("coinbase",), PRIMARY),
        (("kraken",), "kraken:wrong-family:spot:BTC/USD"),
        (("kraken",), "kraken:spot-v2:perpetual:BTC/USD"),
    ],
)
def test_profile_rejects_conflicting_authority_before_start(venues, primary):
    with pytest.raises(ValueError):
        DisplayProfile(venues, primary, fixture=AuthoredMarkets())


@pytest.mark.parametrize("option", ("enable_live", "registry", "state_dir"))
def test_runtime_rejects_second_authority_and_writable_state(option, tmp_path):
    async def scenario():
        display = profile()
        options = {
            "enable_live": True,
            "registry": display.registry,
            "state_dir": tmp_path / "forbidden-state",
        }
        try:
            with pytest.raises(ValueError):
                TerminalRuntime(display=display, **{option: options[option]})
            assert not (tmp_path / "forbidden-state").exists()
        finally:
            await display.close()

    asyncio.run(scenario())


def test_authored_catalog_is_display_only_without_ambient_discovery(
    no_provider_discovery,
):
    with display_client() as (client, runtime, display):
        assert runtime.registry is display.registry
        assert runtime.owns_registry is False
        assert runtime.max_sessions <= 4
        response = client.get("/api/v1/sources")
        assert response.status_code == 200
        no_store(response)
        catalog = response.json()
        assert catalog["preferred_source_id"] == "live"
        assert all(source["display_only"] for source in catalog["sources"])
        live = next(source for source in catalog["sources"] if source["id"] == "live")
        assert live["display_primary"] == PRIMARY
        assert live["synthetic"] is True
        assert "synthetic" in live["label"].lower()
        assert live["recording"] is False
        for path in ("/api/v1/discovery", "/api/v1/instruments?source_id=live"):
            response = client.get(path)
            assert response.status_code == 200
            no_store(response)
        frame = create_session(client)
        assert frame["selection"]["instrument_id"] == PRIMARY
        assert frame["source"]["display_only"] is True
        assert frame["monitor"]["rows"]
        assert frame["budget"]["http_requests"] == 0
        assert (
            client.delete("/api/v1/sessions/" + frame["session_id"]).status_code == 200
        )
        assert display.monitor.snapshot(frame["session_id"])["rows"] == []
        assert display.registry.snapshot() == ()


DENIED = (
    ("GET", "/api/v1/history"),
    ("GET", "/api/v1/recordings"),
    ("POST", "/api/v1/recordings/start"),
    ("POST", "/api/v1/recordings/stop"),
    ("POST", "/api/v1/journal/query"),
    ("POST", "/api/v1/journal/put"),
    ("POST", "/api/v1/paper/query"),
    ("POST", "/api/v1/paper/configure"),
    ("POST", "/api/v1/paper/orders"),
    ("POST", "/api/v1/paper/cancel"),
    ("POST", "/api/v1/paper/runs"),
    ("POST", "/api/v1/paper/archive"),
    ("POST", "/api/v1/paper/resume"),
    ("POST", "/api/v1/research/query"),
    ("POST", "/api/v1/alerts/query"),
    ("POST", "/api/v1/alerts/rules/put"),
    ("POST", "/api/v1/alerts/rules/remove"),
    ("POST", "/api/v1/alerts/evidence"),
    ("GET", "/api/v1/intelligence/view"),
    ("POST", "/api/v1/discovery"),
    ("POST", "/api/v1/orders"),
    ("GET", "/api/v1/export"),
    ("GET", "/api/v1/unknown"),
    ("POST", "/api/v1/sessions/unknown/nested"),
    ("PUT", "/api/v1/sessions"),
)


def test_display_denies_nonpresentation_routes_before_parsing(no_provider_discovery):
    with display_client() as (client, runtime, display):
        frame = create_session(client)
        before = display.transport.status()["http_requests"]
        for method, path in DENIED:
            # Deliberately invalid JSON proves denial precedes request validation.
            response = client.request(
                method,
                path,
                content=b'{"private-input-sentinel":',
                headers={"content-type": "application/json"},
            )
            assert response.status_code == 403, (method, path, response.text)
            no_store(response)
            assert "private-input-sentinel" not in response.text
            assert len(response.content) <= 1024
        for path, payload in (
            ("/api/v1/recordings/start", {**identity(frame), "scope": "cohort"}),
            ("/api/v1/recordings/stop", {**identity(frame), "id": "a" * 32}),
        ):
            response = client.post(path, json=payload)
            assert response.status_code == 403
            no_store(response)
        assert set(runtime.sessions) == {frame["session_id"]}
        assert display.transport.status()["http_requests"] == before == 0


def test_html_catalog_and_error_boundaries_are_marked_and_no_store(
    tmp_path, monkeypatch, no_provider_discovery
):
    dist = tmp_path / "frontend"
    dist.mkdir()
    (dist / "index.html").write_text(
        '<!doctype html><html lang="en"><body><div id="root"></div></body></html>',
        encoding="utf-8",
    )
    with display_client(frontend_dist=dist) as (client, runtime, _display):
        for path in ("/", "/index.html"):
            response = client.get(path)
            assert response.status_code == 200
            no_store(response)
            parsed = HtmlMarker()
            parsed.feed(response.text)
            assert len(parsed.html) == 1
            assert parsed.html[0]["data-display-only"] == "true"
        catalog = client.get("/api/v1/sources")
        cached = client.get(
            "/api/v1/sources", headers={"if-none-match": catalog.headers["etag"]}
        )
        assert cached.status_code == 304
        no_store(cached)
        for response, status in (
            (client.get("/health/live"), 200),
            (client.get("/health/ready"), 503),
            (client.get("/api/v1/sessions/" + "f" * 32), 404),
            (
                client.post(
                    "/api/v1/sessions", json={"mode": "private-input-sentinel"}
                ),
                422,
            ),
            (client.post("/api/v1/sessions", content=b"x" * 65537), 413),
            (
                client.get(
                    "/api/v1/sources", headers={"origin": "https://untrusted.invalid"}
                ),
                403,
            ),
            (
                client.get("/api/v1/sources", headers={"sec-fetch-site": "cross-site"}),
                403,
            ),
        ):
            assert response.status_code == status, response.text
            no_store(response)
            assert "private-input-sentinel" not in response.text
            assert len(response.content) <= 4096
        bad_host = client.get("/api/v1/sources", headers={"host": "untrusted.invalid"})
        assert bad_host.status_code in (400, 403)
        no_store(bad_host)

        for error, status in (
            (ValueError("private-input-sentinel"), 422),
            (RuntimeFailure(503, "private-input-sentinel"), 503),
            (RuntimeError("private-input-sentinel"), 500),
        ):

            async def fail(*args, failure=error, **kwargs):
                raise failure

            monkeypatch.setattr(runtime, "create", fail)
            response = client.post("/api/v1/sessions", json={"mode": "live"})
            assert response.status_code == status
            no_store(response)
            assert "private-input-sentinel" not in response.text
            assert len(response.content) <= 1024


def test_stream_boundary_rejects_untrusted_clients_and_releases_closed_owner(
    no_provider_discovery,
):
    with display_client() as (client, runtime, display):
        frame = create_session(client)
        # Relative websocket URLs use TestClient's testserver, not its HTTP base.
        websocket_base = f"ws://{client.base_url.host}:{client.base_url.port or 80}"
        stream = websocket_base + "/api/v1/stream?session_id=" + frame["session_id"]
        for path, headers in (
            (websocket_base + "/api/v1/history", {}),
            (stream, {"origin": "https://untrusted.invalid"}),
            (stream, {"sec-fetch-site": "cross-site"}),
            (stream, {"host": "testserver"}),
        ):
            with pytest.raises(WebSocketDisconnect) as denied:
                with client.websocket_connect(path, headers=headers):
                    pytest.fail("untrusted display websocket was accepted")
            assert denied.value.code == 1008
        assert set(runtime.sessions) == {frame["session_id"]}
        with client.websocket_connect(stream) as websocket:
            received = websocket.receive_json()
            assert received["session_id"] == frame["session_id"]
            assert received["source"]["display_only"] is True
            assert received["selection"]["instrument_id"] == PRIMARY
        assert client.get("/api/v1/sessions/" + frame["session_id"]).status_code == 404
        assert frame["session_id"] not in runtime.sessions
        assert display.monitor.snapshot(frame["session_id"])["rows"] == []
        assert display.registry.snapshot() == ()


def test_display_never_constructs_storage_even_after_live_to_demo(
    tmp_path, monkeypatch, no_provider_discovery
):
    import src.workstation.intelligence_api as intelligence_module
    import src.workstation.research as research_module
    import src.workstation.runtime as runtime_module

    forbidden_calls = []
    databases = []
    original_connect = sqlite3.connect

    def forbidden(*args, **kwargs):
        forbidden_calls.append(True)
        raise AssertionError("display attempted persistent service construction")

    def memory_connection(database, *args, **kwargs):
        databases.append(str(database))
        assert str(database) == ":memory:"
        return original_connect(database, *args, **kwargs)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LOB_INTELLIGENCE_ROOT", str(tmp_path / "archive"))
    monkeypatch.setattr(runtime_module, "TemporaryDirectory", forbidden)
    monkeypatch.setattr(runtime_module, "CaptureService", forbidden)
    monkeypatch.setattr(research_module, "ResearchStore", forbidden)
    monkeypatch.setattr(intelligence_module, "create_router", forbidden)
    monkeypatch.setattr(sqlite3, "connect", memory_connection)
    with display_client() as (client, runtime, display):
        live = create_session(client)
        session = runtime.get(live["session_id"])
        for request, stop in (
            (RecordingStart(**identity(live), scope="cohort"), False),
            (RecordingStop(**identity(live), id="b" * 32), True),
        ):

            async def record_attempt():
                with pytest.raises(RuntimeFailure) as denied:
                    await runtime.recording_action(request, stop=stop)
                assert denied.value.status == 403

            client.portal.call(record_attempt)
        assert client.delete("/api/v1/sessions/" + session.id).status_code == 200
        assert display.monitor.snapshot(session.id)["rows"] == []
        demo = create_session(client, "demo")
        assert demo["source"]["display_only"] is True
        assert demo["source"]["synthetic"] is True
        assert demo["source"]["recording"] is False
        assert display.monitor.snapshot(demo["session_id"])["rows"] == []
        stepped = client.post(
            "/api/v1/replay", json={**identity(demo), "action": "step", "count": 1}
        )
        assert stepped.status_code == 200
        assert (
            client.post("/api/v1/journal/query", json=identity(demo)).status_code == 403
        )
        assert (
            client.post("/api/v1/recordings/start", json=identity(demo)).status_code
            == 403
        )
        assert list(tmp_path.iterdir()) == []
    assert forbidden_calls == []
    assert all(path == ":memory:" for path in databases)
    assert list(tmp_path.iterdir()) == []


class IncompleteMarkets(AuthoredMarkets):
    def __init__(self, *, unavailable):
        super().__init__()
        self.unavailable = unavailable

    def populate(self, catalog):
        super().populate(catalog)
        instruments = tuple(
            instrument
            for instrument in catalog.instruments.list()
            if (
                instrument.venue != "kraken"
                if self.unavailable
                else str(instrument.instrument_id) != PRIMARY
            )
        )
        catalog.instruments = InstrumentCatalog()
        catalog.instruments.apply_metadata(
            MetadataSnapshot("authored-isolation", 0, "authored-isolation", instruments)
        )
        if self.unavailable:
            catalog.statuses["kraken"] = metadata_status(
                "kraken", None, state="unavailable", detail="metadata_unavailable"
            )


@pytest.mark.parametrize("unavailable", (False, True))
def test_missing_requested_primary_is_never_replaced(
    unavailable, no_provider_discovery
):
    with display_client(fixture=IncompleteMarkets(unavailable=unavailable)) as (
        client,
        runtime,
        display,
    ):
        catalog = client.get("/api/v1/sources").json()
        live = next(source for source in catalog["sources"] if source["id"] == "live")
        assert live["display_primary"] == PRIMARY
        assert display.primary == PRIMARY
        with pytest.raises(ValueError):
            display.resolve((PRIMARY,))
        for payload in (
            {"mode": "live", "source_id": "live", "instrument_id": PRIMARY},
            {"mode": "live", "source_id": "live"},
        ):
            response = client.post("/api/v1/sessions", json=payload)
            assert response.status_code in (422, 503), response.text
            no_store(response)
        assert runtime.sessions == {}
        assert display.registry.snapshot() == ()
        assert display.transport.status()["attempts"] == 0
        if unavailable:
            assert display.registry.catalog.statuses["kraken"].state == "unavailable"


def test_partial_start_failure_joins_profile_and_runtime(no_provider_discovery):
    class FailingMarkets(AuthoredMarkets):
        def populate(self, catalog):
            raise ValueError("authored metadata initialization failed")

    async def scenario():
        display = profile(FailingMarkets())
        runtime = TerminalRuntime(display=display)
        app = create_app(runtime)
        try:
            with pytest.raises(ValueError):
                async with app.router.lifespan_context(app):
                    pytest.fail("failed display startup was published")
            assert runtime.closed
            assert display.transport.status()["state"] == "closed"
            assert display.transport.status()["connections"] == 0
            assert display.registry.snapshot() == ()
        finally:
            await runtime.close()
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--confirm-personal-display"],
        ["--authorized-venue", "kraken", "--primary", PRIMARY],
        ["--authorized-venue", "kraken", "--confirm-personal-display"],
        ["--primary", PRIMARY, "--confirm-personal-display"],
        [
            "--authorized-venue",
            "coinbase",
            "--primary",
            PRIMARY,
            "--confirm-personal-display",
        ],
        [
            "--authorized-venue",
            "kraken",
            "--authorized-venue",
            "kraken",
            "--primary",
            PRIMARY,
            "--confirm-personal-display",
        ],
        [
            "--authorized-venue",
            "okx",
            "--primary",
            PRIMARY,
            "--confirm-personal-display",
        ],
        ["--authored", "--authorized-venue", "kraken"],
        ["--authored", "--confirm-personal-display"],
        ["--authored", "--primary", PRIMARY],
        ["--authored", "--network"],
        ["--authored", "--state-dir", "forbidden-state"],
        ["--authored", "--capture", "forbidden-capture"],
        ["--authored", "--host", "0.0.0.0"],
    ]
    + [
        [*mode, "--duration-seconds", duration]
        for mode in (
            ("--authored",),
            (*PUBLIC_DISPLAY_ARGS, "--primary", COINBASE_PRIMARY),
        )
        for duration in ("-1", "0", "28801", "1.5", "nan", "inf")
    ],
)
def test_cli_requires_one_complete_explicit_authority(
    arguments, monkeypatch, tmp_path, capsys, no_provider_discovery
):
    import uvicorn

    launches = []

    async def forbidden_serve(self, *args, **kwargs):
        launches.append(True)
        raise AssertionError("invalid authorization reached server launch")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(uvicorn.Server, "serve", forbidden_serve)
    try:
        result = cli.main(["display", *arguments])
    except SystemExit as exc:
        result = exc.code
    assert result in (cli.FAILURE, 2)
    assert launches == []
    assert capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


async def consume_profile_deadline(display, duration, monkeypatch):
    """Reserve real HTTP starts without issuing requests or starting collectors."""
    now = [100.0]
    monkeypatch.setattr(display.transport, "_clock", lambda: now[0])
    kraken = TransportRequest("GET", "https://api.kraken.com/0/public/AssetPairs")
    coinbase = TransportRequest(
        "GET", "https://api.coinbase.com/api/v3/brokerage/market/products"
    )
    try:
        if not display.synthetic:
            with pytest.raises(PublicTransportError, match="blocked"):
                await display.transport.before_http(
                    TransportRequest(
                        "GET", "https://api.binance.us/api/v3/exchangeInfo"
                    )
                )
            assert display.transport.status()["http_requests"] == 0
        # Merely configuring or leaving the display idle spends no timer credit.
        now[0] += 50_000
        assert display.transport.remaining_time() == duration
        await display.transport.before_http(kraken)
        started = now[0]
        now[0] = started + duration - 0.5
        await display.transport.before_http(coinbase)
        assert display.transport.status()["http_requests"] == 2
        now[0] = started + duration
        with pytest.raises(PublicTransportError, match="expired"):
            await display.transport.before_http(kraken)
        assert display.transport.status()["http_requests"] == 2
        assert display.transport.status()["state"] == "expired"
    finally:
        await display.close()


@pytest.mark.parametrize(
    "arguments, venues, primary, synthetic",
    [
        (("--authored",), DISPLAY_VENUES, PRIMARY, True),
        (
            (*PUBLIC_DISPLAY_ARGS, "--primary", PRIMARY),
            ("coinbase", "kraken"),
            PRIMARY,
            False,
        ),
        (
            (*PUBLIC_DISPLAY_ARGS, "--primary", COINBASE_PRIMARY),
            ("coinbase", "kraken"),
            COINBASE_PRIMARY,
            False,
        ),
    ],
)
@pytest.mark.parametrize("duration", (None, 1, 900, 3600, 3601, 28800))
def test_cli_configures_exact_authority_and_consumable_duration(
    arguments, venues, primary, synthetic, duration, monkeypatch, no_provider_discovery
):
    argv = ["display", *arguments]
    if duration is not None:
        argv.extend(("--duration-seconds", str(duration)))
    display = cli._display_profile(cli.parser().parse_args(argv))
    assert display.venues == venues
    assert display.primary == primary
    assert display.synthetic is synthetic
    expected = (900 if synthetic else 3600) if duration is None else duration
    asyncio.run(consume_profile_deadline(display, expected, monkeypatch))


@pytest.mark.parametrize("synthetic", (False, True))
def test_direct_profile_defaults_are_consumable(
    synthetic, monkeypatch, no_provider_discovery
):
    display = DisplayProfile(
        ("coinbase", "kraken"),
        COINBASE_PRIMARY,
        fixture=AuthoredMarkets() if synthetic else None,
    )
    asyncio.run(
        consume_profile_deadline(display, 900 if synthetic else 3600, monkeypatch)
    )


@pytest.mark.parametrize(
    "duration", (-1, 0, 28801, 1.5, True, "3600", float("nan"), float("inf"))
)
def test_profile_rejects_invalid_duration_before_acquisition(
    duration, no_provider_discovery
):
    with pytest.raises(ValueError, match="invalid display duration"):
        DisplayProfile(
            ("coinbase", "kraken"), COINBASE_PRIMARY, duration_seconds=duration
        )


def test_authored_cli_reaches_real_display_service(tmp_path):
    # The authored launcher installs an irreversible process network fence.
    # Exercise the real server in its own process, never in pytest's interpreter.
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]

    async def scenario():
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-m",
            "src.workstation.cli",
            "display",
            "--authored",
            "--port",
            str(port),
            "--duration-seconds",
            "60",
            cwd=tmp_path,
            env={
                "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
                "PYTHONDONTWRITEBYTECODE": "1",
                "HOME": str(tmp_path),
                "WEB_CONCURRENCY": "1",
                "UVICORN_WORKERS": "1",
            },
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}",
                trust_env=False,
                timeout=2,
            ) as client:
                async with asyncio.timeout(15):
                    while True:
                        assert process.returncode is None, (
                            "display CLI exited before readiness"
                        )
                        try:
                            health = await client.get("/health/live")
                        except httpx.TransportError:
                            await asyncio.sleep(0.05)
                            continue
                        assert health.status_code == 200
                        no_store(health)
                        break
                response = await client.post(
                    "/api/v1/sessions",
                    json={
                        "mode": "live",
                        "source_id": "live",
                        "instrument_id": PRIMARY,
                    },
                )
                assert response.status_code == 201, response.text
                frame = response.json()
                assert frame["source"]["display_only"] is True
                assert frame["source"]["synthetic"] is True
                assert frame["selection"]["instrument_id"] == PRIMARY
                no_store(response)
                denied = await client.post(
                    "/api/v1/recordings/start", json=identity(frame)
                )
                assert denied.status_code == 403
                no_store(denied)
                closed = await client.delete("/api/v1/sessions/" + frame["session_id"])
                assert closed.status_code == 200
                assert (await client.get("/api/v1/sessions")).json()["sessions"] == []
        finally:
            if process.returncode is None:
                process.terminate()
            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(), timeout=5
                )
            except TimeoutError:
                process.kill()
                await process.communicate()
                raise
        # Uvicorn versions either consume SIGTERM after joined lifespan shutdown
        # or re-raise it; both are ordinary signal-driven service termination.
        assert process.returncode in (cli.COMPLETE, -signal.SIGTERM), stderr.decode(
            errors="replace"
        )
        assert b"POST /api/" not in stdout + stderr
        assert b"GET /health/" not in stdout + stderr
        assert list(tmp_path.iterdir()) == []

    asyncio.run(scenario())


def test_ordinary_offline_runtime_keeps_history_and_financial_queries(tmp_path):
    runtime = TerminalRuntime(state_dir=tmp_path / "ordinary-state")
    with TestClient(create_app(runtime), base_url="http://127.0.0.1") as client:
        frame = create_session(client, "demo")
        assert not frame["source"].get("display_only", False)
        assert frame["source"]["synthetic"] is True
        assert client.get("/api/v1/history", params=identity(frame)).status_code == 200
        assert (
            client.post("/api/v1/journal/query", json=identity(frame)).status_code
            == 200
        )
        assert (
            client.post("/api/v1/paper/query", json=identity(frame)).status_code == 200
        )
        assert client.get("/api/v1/recordings").status_code == 200
        assert client.get("/api/v1/unknown").status_code == 404
    assert (tmp_path / "ordinary-state" / "paper.sqlite3").is_file()
    assert (tmp_path / "ordinary-state" / "journal.sqlite3").is_file()
