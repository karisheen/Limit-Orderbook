"""Exercise the installed command, private process boundary and real authored server."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import signal
import shutil
import socket
import subprocess
import sys
import time

import httpx
import pytest

from src.workstation.display_profile import DisplayProfile
from src.workstation.lob_service import _carry, _retire
from src.workstation.transport import PublicTransportError
from tools.display_fixture import AuthoredMarkets
from websockets.sync.client import connect


ROOT = Path(__file__).resolve().parents[1]
PRIMARY = "hyperliquid:info:perpetual:BTC"


@pytest.fixture
def installed(tmp_path):
    """A private link and minimal static build in a checkout with spaces.

    CI's Python gate precedes the frontend build. Browser coverage runs separately
    against the actual production assets, not this process-lifecycle fixture.
    """
    checkout = tmp_path / "display checkout"
    tools = checkout / "tools"
    tools.mkdir(parents=True)
    shutil.copy2(ROOT / "tools/lob", tools / "lob")
    shutil.copy2(ROOT / "tools/tapephase", tools / "tapephase", follow_symlinks=False)
    for name in ("loopback", "display_fixture", "display_wire", "display_prices"):
        (tools / f"{name}.py").symlink_to(ROOT / f"tools/{name}.py")
    (checkout / ".venv").symlink_to(sys.prefix, target_is_directory=True)
    (checkout / "src").symlink_to(ROOT / "src", target_is_directory=True)
    dist = checkout / "frontend/dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        '<!doctype html><html><head><script type="module" src="/assets/ReservoirStudy-fixture.js"></script></head><body>Test display</body></html>'
    )
    (dist / "assets/ReservoirStudy-fixture.js").write_text(
        "export const fixture = true;"
    )
    command = tmp_path / ".local/bin/lob"
    command.parent.mkdir(parents=True)
    command.symlink_to(tools / "lob")
    command.with_name("tapephase").symlink_to(tools / "tapephase")
    config = tmp_path / ".config/lob/config.toml"
    config.parent.mkdir(parents=True, mode=0o700)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    config.write_text(f'workspace="replay"\nbrowser="none"\nreplay_port={port}\n')
    config.chmod(0o600)
    outside = tmp_path / "other work"
    outside.mkdir()
    (outside / "src.py").write_text("raise RuntimeError('untrusted cwd')")

    def run(*args, success=True, program="lob"):
        result = subprocess.run(
            [program, *args],
            env={
                "HOME": str(tmp_path),
                "PATH": str(command.parent) + ":/usr/bin:/bin",
                "PYTHONPATH": str(outside),
                "HTTPS_PROXY": "http://127.0.0.1:1",
            },
            cwd=outside,
            capture_output=True,
            text=True,
            timeout=40,
        )
        assert (result.returncode == 0) == success, result.stdout + result.stderr
        assert "Traceback" not in result.stderr
        return result.stdout + result.stderr

    try:
        yield run, port, config, dist
    finally:
        run("stop")


def test_replay_from_arbitrary_directory_reuses_and_retires_real_process(installed):
    run, port, config, _ = installed
    url = f"http://127.0.0.1:{port}"
    with ThreadPoolExecutor(max_workers=2) as pool:
        reports = list(pool.map(lambda name: run(program=name), ("lob", "tapephase")))
    assert sum("Starting replay" in report for report in reports) == 1
    assert all(url + "/?study=reservoir" in report for report in reports)
    with httpx.Client(base_url=url, trust_env=False, timeout=8) as client:
        page = client.get("/?study=reservoir")
        assert page.status_code == 200 and 'data-display-only="true"' in page.text
        assert client.get("/api/v1/sessions").json() == {"sessions": []}
        response = client.post("/api/v1/sessions", json={"mode": "live"})
        assert response.status_code == 201, response.text
        frame = response.json()
        assert frame["source"]["synthetic"] and frame["source"]["display_only"]
        assert client.post("/api/v1/recordings/start", json={}).status_code == 403
        assert "offline" in run("replay")
        sessions = client.get("/api/v1/sessions").json()["sessions"]
        assert [row["id"] for row in sessions] == [frame["session_id"]]
        assert "ready" in run("restart", program="tapephase")
        assert client.get("/api/v1/sessions").json() == {"sessions": []}
    config.write_text("invalid TOML")
    assert "ready" in run("status")  # Shutdown does not depend on mutable prefs.
    assert "Replay · stopped" in run("stop", "replay", program="tapephase")
    with pytest.raises(httpx.ConnectError):
        httpx.get(url, trust_env=False, timeout=2)
    assert "already stopped" in run("stop", "replay")


def test_launch_conflict_cannot_replace_control_or_stop_another_server(installed):
    run, port, _, _ = installed
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", port))
        occupied.listen(1)
        assert str(port) in run("replay", success=False)
        assert "Replay · stopped" in run("status")
        assert "already stopped" in run("stop", "replay")
        with (
            socket.create_connection(occupied.getsockname(), timeout=1) as client,
            occupied.accept()[0] as peer,
        ):
            client.sendall(b"still owned")
            client.shutdown(socket.SHUT_WR)
            peer.settimeout(1)
            assert peer.makefile("rb").read() == b"still owned"
    assert "ready" in run("replay")


def test_bad_setup_and_missing_consent_cannot_open_market_session(installed):
    run, _, _, dist = installed
    for program in ("lob", "tapephase"):
        assert f"{program} watch NAME" in run("--help", program=program)
        assert "confirmation" in run("live", program=program, success=False)
    assert "confirmation" in run("watch", "majors", success=False)
    assert "stopped" in run("restart", "replay", success=False)
    (dist / "assets/ReservoirStudy-fixture.js").unlink()
    assert "run build" in run("replay", success=False)
    assert "Replay · stopped" in run("status")
    (dist.parents[1] / ".venv").unlink()
    try:
        assert ".venv/bin/python" in run("replay", success=False)
    finally:
        (dist.parents[1] / ".venv").symlink_to(sys.prefix, target_is_directory=True)


def test_startup_failure_recovers_stale_private_socket(installed, tmp_path):
    run, _, _, _ = installed
    # Fail the actual offline fixture before the server is ready. No later
    # callback, browser or fallback service may turn this into success.
    module = tmp_path / "display checkout/tools/display_fixture.py"
    module.unlink()
    module.write_text("raise RuntimeError('private failure detail')")
    message = run("replay", success=False)
    assert "startup failed" in message and "private failure detail" not in message
    module.unlink()
    module.symlink_to(ROOT / "tools/display_fixture.py")
    assert "ready" in run("replay")


def test_process_termination_retires_the_connected_controller(installed, tmp_path):
    """Start the real managed worker with an injected, loopback-only venue."""
    run, port, config, _ = installed
    config.write_text(
        f'port={port}\nbrowser="none"\nvenues=["hyperliquid"]\n'
        "confirm_personal_display=true\nduration_seconds=120\n"
        '[watchlists]\nalts=["hyperliquid:info:perpetual:HYPE"]\n'
    )
    # Only the source is authored. Deny any nonlocal connection even if
    # something regresses in the fixture. No test switch in the launcher.
    worker = """
from tools.loopback import deny_network
deny_network()
import runpy
from src.workstation import cli
from src.workstation.display_profile import DisplayProfile
from tools.display_fixture import AuthoredMarkets
def authored(args):
    return DisplayProfile(tuple(args.authorized_venue), args.primary,
        duration_seconds=args.duration_seconds, fixture=AuthoredMarkets())
cli._display_profile = authored
runpy.run_module('src.workstation.lob_service', run_name='__main__')
"""
    state = tmp_path / ".local/state/lob"
    state.mkdir(parents=True, mode=0o700)
    with socket.socket() as http, socket.socket(socket.AF_UNIX) as control:
        http.bind(("127.0.0.1", port))
        # Keep the UNIX address short under macOS's 104-byte limit.
        with pytest.MonkeyPatch.context() as patch:
            patch.chdir(state)
            control.bind("live.sock")
        control.listen()
        fds = (http.fileno(), control.fileno())
        process = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-c",
                worker,
                *map(str, fds),
                "start",
                "display",
                "--authorized-venue",
                "hyperliquid",
                "--primary",
                PRIMARY,
                "--confirm-personal-display",
                "--duration-seconds",
                "120",
                "--port",
                str(port),
            ],
            env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
            cwd=tmp_path / "display checkout",
            pass_fds=fds,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
    try:
        assert "Live · ready" in run("status")
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=8
        ) as client:
            frame = client.post("/api/v1/sessions", json={"mode": "live"}).json()
            assert frame["source"]["synthetic"]
            address = (
                f"ws://127.0.0.1:{port}/api/v1/stream?session_id={frame['session_id']}"
            )
            with connect(address, proxy=None, max_size=8 * 1024 * 1024) as ws:
                first = json.loads(ws.recv(timeout=5))
                assert len(first["monitor"]["rows"]) == 3
                assert "1 watches confirmed" in run("watch", "alts")
                cutoff = time.monotonic() + 5
                while True:
                    result = json.loads(
                        ws.recv(timeout=max(0, cutoff - time.monotonic()))
                    )
                    if len(result["monitor"]["rows"]) == 1:
                        break
                assert (
                    result["monitor"]["rows"][0]["instrument_id"]
                    == "hyperliquid:info:perpetual:HYPE"
                )
                assert result["selection"]["instrument_id"] == PRIMARY
                report = run("status")
                assert "Book" in report and "Trades" in report
                assert PRIMARY not in report and frame["session_id"] not in report
                process.terminate()
        _, errors = process.communicate(timeout=15)
        assert process.returncode in (0, 130, -signal.SIGINT, -signal.SIGTERM), errors
        receipt = json.loads((state / "limits.json").read_text())
        assert receipt["state"] == "closed" and receipt["traffic"]
        assert not (state / "live.active").exists()
        assert "Live · stopped" in run("status")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def _transport():
    return DisplayProfile(
        ("hyperliquid",), PRIMARY, fixture=AuthoredMarkets()
    ).transport


@pytest.mark.asyncio
async def test_expiry_needs_distinct_authorization_and_cannot_clear_refusals(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    original = _transport()
    original._start()
    with pytest.raises(PublicTransportError):
        original._block("hyperliquid")
    original._terminate("expired")
    original._deadline = time.monotonic() - 1
    await original.close()
    Path("live.active").touch()
    _retire(original)
    for operation in ("start", "restart"):
        with pytest.raises(ValueError, match="lob new"):
            _carry(_transport(), operation)
    fresh = _transport()
    _carry(fresh, "new")
    with pytest.raises(PublicTransportError, match="blocked"):
        fresh.check("hyperliquid")
    assert fresh.status()["attempts"] == 0
    await fresh.close()


@pytest.mark.asyncio
async def test_clean_restart_preserves_the_original_deadline_and_no_market_data(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    transport = _transport()
    transport._start()
    transport._charge(500, subscription=True)
    transport._deadline -= 30
    await transport.close()
    Path("live.active").touch()
    _retire(transport)
    raw = Path("limits.json").read_text()
    assert PRIMARY not in raw and "price" not in raw and "instrument" not in raw
    restarted = _transport()
    _carry(restarted, "restart")
    assert restarted.remaining_time() <= 870
    assert restarted.status()["payload_bytes"] == 500
    assert restarted.status()["subscriptions"] == 1
    await restarted.close()
    assert json.loads(raw)["deadline"] == restarted.retirement()["deadline"]


def test_unclean_termination_cannot_grant_an_automatic_fresh_session(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    marker = Path("live.active")
    marker.touch()
    for operation in ("start", "restart", "new"):
        with pytest.raises(ValueError, match="Unclean"):
            _carry(_transport(), operation)
    assert float(marker.read_text()) <= time.monotonic()
