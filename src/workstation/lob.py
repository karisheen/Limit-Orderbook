"""User-local controller for the existing display CLI. No market endpoints here."""

import argparse
from contextlib import closing
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
from typing import Sequence

from .lob_config import DEFAULT_CONFIG_PATH, Config, display_url, open_browser


ROOT = Path(__file__).absolute().parents[2]
DIST = ROOT / "frontend" / "dist"
MODES = ("live", "replay")
_PROGRAM = "tapephase" if os.environ.get("LOB_PROGRAM") == "tapephase" else "lob"


def _arguments(argv: Sequence[str] | None):
    parser = argparse.ArgumentParser(
        prog=_PROGRAM,
        usage="%(prog)s [live | replay | status | stop [MODE] | restart [MODE] | watch NAME | new] [--no-open]",
        description="Tapephase Terminal · personal market display",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"""  {_PROGRAM}                 Open your configured workspace (default: live)
  {_PROGRAM} live            Open the authorized display; reuse its original deadline
  {_PROGRAM} replay          Open the offline Reservoir historical study
  {_PROGRAM} status          Show service, sockets, current quotes, book, tape and time left
  {_PROGRAM} watch NAME      Replace quotes in the one connected live tab, explicitly
  {_PROGRAM} restart [MODE]  Restart a running display without renewing its authority
  {_PROGRAM} stop [MODE]     Gracefully close one or both managed services
  {_PROGRAM} new             Explicitly start a new live session after expiry

tapephase and lob are interchangeable. Both use the same settings and services.
MODE is live or replay. No login agent, automatic restore or provider retry.
Settings: ~/.config/lob/config.toml (private, owner-only)
  workspace, port, replay_port, browser, venues, primary, duration_seconds,
  confirm_personal_display and [watchlists]. See docs/QUICKSTART.md.
Live requires current personal display rights for every named venue.
""",
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=(*MODES, "status", "stop", "restart", "watch", "new"),
        help=argparse.SUPPRESS,
    )
    parser.add_argument("target", nargs="?", help=argparse.SUPPRESS)
    browser = parser.add_mutually_exclusive_group()
    browser.add_argument(
        "--no-open", action="store_true", help="print the URL without opening a browser"
    )
    browser.add_argument(
        "--open",
        action="store_true",
        help="open another tab even if a live owner is attached",
    )
    args = parser.parse_args(argv)
    if args.command == "watch" and not args.target:
        parser.error(f"use {_PROGRAM} watch NAME (a list in [watchlists])")
    if (
        args.target
        and args.command != "watch"
        and (args.command not in ("stop", "restart") or args.target not in MODES)
    ):
        parser.error("only stop and restart take an optional live or replay target")
    return args


def _control(
    mode: str, action: str = "status", ids: tuple[str, ...] = (), *, timeout: int = 10
) -> dict | None:
    """A private socket, not a port or PID, proves which process we control."""
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(timeout)
        try:
            client.connect(mode + ".sock")
        except (FileNotFoundError, ConnectionRefusedError):
            return None
        client.sendall(json.dumps([action, ids]).encode() + b"\n")
        with client.makefile("rb") as stream:
            line = stream.readline(16384)
        if not line.endswith(b"\n"):
            raise ConnectionError(
                "display closed the control channel before confirmation"
            )
        result = json.loads(line)
        if "error" in result:
            raise ValueError(result["error"])
        if action == "status":
            result["url"] = display_url(mode, result["port"])
        return result


def _stop(mode: str) -> None:
    result = _control(mode, "stop", timeout=45)
    if result is None:
        print(f"{mode.capitalize()} · already stopped")
    elif result.get("stopped") is True:
        print(f"{mode.capitalize()} · stopped")
    else:
        raise ValueError(
            f"Shutdown not confirmed. Check {_PROGRAM} status before continuing."
        )


def _frontend(mode: str) -> None:
    try:
        index = (DIST / "index.html").read_text(encoding="utf-8")
    except FileNotFoundError:
        index = ""
    assets = re.findall(r'(?:src|href)="/(assets/[^"/]+\.(?:js|css))"', index)
    if (
        not any(asset.endswith(".js") for asset in assets)
        or not all((DIST / asset).is_file() for asset in assets)
        or (mode == "replay" and not any((DIST / "assets").glob("ReservoirStudy-*.js")))
    ):
        raise ValueError(
            f'Frontend missing or incomplete. Run: npm --prefix "{ROOT / "frontend"}" run build'
        )


def _start(mode: str, port: int, args: list[str], operation: str) -> dict:
    path = Path(mode + ".sock")
    with socket.socket() as http, socket.socket(socket.AF_UNIX) as control:
        http.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            # Reserve the actual FD before even metadata can spend a permit.
            http.bind(("127.0.0.1", port))
        except OSError as exc:
            raise ValueError(
                f"Cannot use 127.0.0.1:{port}. Check for another terminal or change the port. No service was replaced."
            ) from exc
        if path.is_socket():
            path.unlink()  # Dead listener, established under the command lock.
        control.bind(str(path))
        control.listen(4)
        fds = (http.fileno(), control.fileno())
        process = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-s",
                "-E",
                "-m",
                "src.workstation.lob_service",
                *map(str, fds),
                operation,
                *args,
            ],
            cwd=ROOT,
            env={"HOME": str(Path.home()), "PATH": "/usr/bin:/bin"},
            pass_fds=fds,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    try:
        # The inherited listener queues this request until ASGI startup and bind.
        info = _control(mode, timeout=105)
        if info is None:
            raise ConnectionError("display failed during startup")
        return info
    except OSError as exc:
        if process.poll() is None:
            process.terminate()  # Only our direct, not-yet-ready child.
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired as err:
                raise ValueError(
                    f"Startup timed out; shutdown pending. Check {_PROGRAM} status."
                ) from err
        raise ValueError(
            f"Display startup failed. Check for an existing live collector, network availability and the locked Python environment. Try {_PROGRAM} replay offline."
        ) from exc


def _report(mode: str, info: dict | None) -> None:
    label = mode.capitalize()
    if info is None:
        print(f"{label} · stopped")
        return
    state = (
        "ready"
        if info["ready"]
        else ("unavailable" if info["state"] == "open" else info["state"])
    )
    print(f"{label} · {state}  {info['url']}")
    if mode == "replay":
        print("  Reservoir · historical study · offline · no provider connections")
        return
    minutes, seconds = divmod(info["remaining_seconds"], 60)
    print(
        f"  {minutes}m {seconds:02d}s left · {info['connections']} sockets · {info['owners']} live owners"
    )
    print("  Metadata  " + " · ".join(f"{v} {s}" for v, s in info["venues"].items()))
    if info["blocked"]:
        print("  Refused  " + ", ".join(info["blocked"]) + " · check access; no retry")
    if info["state"] == "expired":
        print(
            f"  Acquisition ended · {_PROGRAM} new starts a separate authorized session"
        )
    for row in info["sessions"]:
        print(
            f"  Quotes    {row['current']}/{row['watches']} current · Book {row['book']} · Trades {row['trades']}"
        )
    if not info["sessions"]:
        print("  No live tab · no market freshness established")


def _run(args) -> None:
    command = args.command
    if command in ("status", "stop"):
        for mode in (args.target,) if args.target else MODES:
            if command == "status":
                _report(mode, _control(mode))
            else:
                _stop(mode)
        return
    config = Config.load(DEFAULT_CONFIG_PATH)
    if command == "watch":
        live_args = config.display_args("live")
        if args.target not in config.watchlists:
            raise ValueError(
                "Unknown list. Choose a name from [watchlists] in ~/.config/lob/config.toml."
            )
        owner = _control("live")
        if owner is None or owner["argv"] != live_args:
            raise ValueError(
                "Open a live workspace matching the configured venues and primary first."
            )
        result = _control("live", "watch", config.watchlists[args.target], timeout=30)
        if result is None:
            raise ValueError(f"Open a live workspace with {_PROGRAM} live first.")
        print(
            f"{args.target} · {result['watches']} watches confirmed · primary unchanged"
        )
        return
    if command == "restart" and not args.target:
        active = [m for m in MODES if _control(m) is not None]
        if len(active) != 1:
            raise ValueError(
                f"Start with {_PROGRAM} or {_PROGRAM} replay, or specify the running target: {_PROGRAM} restart live|replay."
            )
        mode = active[0]
    else:
        mode = args.target or (
            "live" if command == "new" else command or config.workspace
        )
    display_args = config.display_args(mode)
    port = config.port if mode == "live" else config.replay_port
    _frontend(mode)
    info = _control(mode)
    if command == "restart" and info is None:
        raise ValueError(f"{mode.capitalize()} is stopped. Use {_PROGRAM} {mode}.")
    if info is not None:
        if command == "new":
            if info["state"] != "expired":
                raise ValueError(
                    f"{_PROGRAM} new cannot replace an active or exhausted display. Check {_PROGRAM} status."
                )
        elif mode == "live" and info["state"] != "open":
            raise ValueError(
                f"Session ended. Check {_PROGRAM} status; after expiry use {_PROGRAM} new for a new authorized session."
            )
        elif info["argv"] != display_args:
            raise ValueError(
                f"Settings differ from the running service. Use {_PROGRAM} stop {mode} before changing its scope."
            )
        if command in ("restart", "new"):
            if command == "restart" and info["blocked"]:
                raise ValueError(
                    f"Provider refusal: restart cannot clear it. Check {_PROGRAM} status."
                )
            _stop(mode)
            info = None
    starting = info is None
    if info is None:
        detail = f" · {config.primary}" if mode == "live" else " · Reservoir"
        print(f"Starting {mode} display{detail}…", flush=True)
        info = _start(
            mode,
            port,
            display_args,
            command if command in ("restart", "new") else "start",
        )
    _report(mode, info)
    if not info["ready"]:
        if starting:
            _stop(mode)
        raise ValueError(
            "No ready workspace. Check the exact primary, venue access and deadline. No substitute selected."
        )
    # /health/ready also requires market evidence. No browser owns a feed yet.
    try:
        with closing(
            http.client.HTTPConnection("127.0.0.1", info["port"], timeout=5)
        ) as client:
            client.request("HEAD", "/")
            if client.getresponse().status != 200:
                raise ValueError(
                    f"Display document unavailable. Check the frontend build and {_PROGRAM} status."
                )
    except (OSError, http.client.HTTPException, ValueError):
        if starting:
            _stop(mode)
        raise
    if args.no_open or config.browser == "none":
        return
    if not args.open and mode == "live" and info["owners"]:
        print(f"  Existing live tab retained · {_PROGRAM} --open opens another")
        return
    try:
        open_browser(config.browser, info["url"])
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(
            f"Browser unavailable. Open {info['url']} or change browser in ~/.config/lob/config.toml."
        ) from exc


def main(argv: Sequence[str] | None = None) -> int:
    args = _arguments(argv)
    os.umask(0o077)
    state = Path.home() / ".local/state/lob"
    try:
        state.mkdir(parents=True, mode=0o700, exist_ok=True)
        attrs = state.lstat()
        if (
            not stat.S_ISDIR(attrs.st_mode)
            or attrs.st_uid != os.getuid()
            or attrs.st_mode & 0o077
        ):
            raise ValueError(f"Use a private, owner-only directory: {state}")
        # Short relative AF_UNIX paths also work with long macOS home directories.
        os.chdir(state)
        with open("command.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            _run(args)
        return 0
    except (ValueError, OSError, http.client.HTTPException) as exc:
        print(f"{_PROGRAM}: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(
            f"{_PROGRAM}: interrupted. Check {_PROGRAM} status before starting another display.",
            file=sys.stderr,
        )
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
