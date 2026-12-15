"""Private control socket in the display process. Never a browser API."""

import asyncio
from contextlib import suppress
import json
import os
from pathlib import Path
import signal
import socket
import sys
import time

from . import cli
from .lob import DIST
from .lob_health import health, restore


_RECEIPT = Path("limits.json")
_ACTIVE = Path("live.active")


def _carry(transport, operation: str) -> None:
    """Only a joined shutdown may hand a budget to another process."""
    restart = operation == "restart"
    if _ACTIVE.exists():
        # No final counters after e.g. SIGKILL. Start the quiet period when we
        # first establish the listener is gone, not when its process started.
        if _ACTIVE.stat().st_size == 0:
            _ACTIVE.write_text(str(time.monotonic()))
        detected = float(_ACTIVE.read_text())
        now = time.monotonic()
        if operation != "new" or now - (detected if detected <= now else 0) < 901:
            raise ValueError(
                "Unclean live exit. Check provider access and wait 15 minutes from detection before lob new."
            )
    if not _RECEIPT.exists():
        if restart:
            raise ValueError("No retired session to restart. Check lob status.")
        return
    with _RECEIPT.open("rb") as source:
        record = json.loads(source.read(131072))
    if not isinstance(record, dict):
        raise ValueError("Invalid local limits receipt.")
    if record.get("state") in ("expired", "exhausted") and operation != "new":
        raise ValueError(
            "Previous session ended. Check access and limits before explicitly starting with lob new."
        )
    retired = record.get("retired_at")
    if isinstance(retired, (int, float)) and retired > time.monotonic():
        # Monotonic values cannot be compared across a reboot. Do not infer
        # credit from wall time or carry an active deadline between boots.
        quiet = max(
            901, max((until - retired for _, _, until in record["pacing"]), default=0)
        )
        if operation != "new" or time.monotonic() < quiet:
            raise ValueError(
                "Clock reset. Wait for the traffic and provider cooldowns after boot, then use lob new."
            )
        record.update(
            retired_at=time.monotonic(),
            deadline=None,
            traffic=[],
            pacing=[],
            state="closed",
        )
    transport.inherit(record, restart=restart)


def _retire(transport) -> None:
    receipt = transport.retirement()
    if receipt["deadline"] is not None:
        pending = _RECEIPT.with_suffix(".pending")
        pending.write_text(json.dumps(receipt, separators=(",", ":")))
        pending.replace(_RECEIPT)
    _ACTIVE.unlink()


async def _reply(writer: asyncio.StreamWriter, value: dict) -> None:
    with suppress(ConnectionError):
        writer.write(json.dumps(value).encode() + b"\n")
        await writer.drain()
    writer.close()
    with suppress(ConnectionError):
        await writer.wait_closed()


async def _run(
    http: socket.socket, control: socket.socket, operation: str, argv: list[str]
) -> None:
    args = cli.parser().parse_args(argv)
    mode = "replay" if args.authored else "live"
    path = Path(mode + ".sock")
    stopping: asyncio.StreamWriter | None = None
    authority = None
    listener = None
    failure = "Display startup failed. Check the environment and whether another collector is running."

    async def serve(server, runtime):
        nonlocal authority, failure
        display = runtime.display
        if not args.authored:
            try:
                _carry(display.transport, operation)
            except (ValueError, OSError) as exc:
                failure = (
                    str(exc)
                    if type(exc) is ValueError
                    else "Cannot load the private limits receipt. Check ~/.local/state/lob."
                )
                raise
            _ACTIVE.write_bytes(b"")
            authority = display.transport

        async def handle(reader, writer):
            nonlocal stopping
            result: dict
            try:
                async with asyncio.timeout(5):
                    op, ids = json.loads(await reader.readline())
                if server.should_exit:
                    result = {"error": "Display is stopping."}
                elif op == "stop":
                    # Acknowledge only after Uvicorn, runtime and profile drain.
                    stopping = writer
                    server.should_exit = True
                    return
                elif op == "status":
                    # The bundled study has no session or acquisition deadline.
                    result = (
                        {"ready": True, "state": "open", "blocked": []}
                        if args.authored
                        else await health(runtime)
                    )
                    result.update(port=args.port, argv=argv)
                elif (
                    op == "watch"
                    and not args.authored
                    and isinstance(ids, list)
                    and ids
                ):
                    result = {"watches": await restore(runtime, tuple(ids))}
                else:
                    result = {"error": "Unsupported display action."}
            except (TypeError, TimeoutError, json.JSONDecodeError):
                result = {"error": "Invalid control request."}
            except ValueError as exc:
                result = {"error": str(exc)}
            await _reply(writer, result)

        async def ready():
            nonlocal listener
            # Uvicorn's first tick follows lifespan startup and TCP listen.
            server.config.callback_notify = None
            listener = await asyncio.start_unix_server(
                handle, sock=control, limit=16384, cleanup_socket=False
            )

        server.config.callback_notify = ready
        await server.serve(sockets=[http])

    try:
        await cli._display(args, serve=serve, frontend_dist=DIST)
    finally:
        if authority is not None:
            _retire(authority)
        if listener is not None:
            path.unlink(missing_ok=True)
            listener.close()
            # wait_closed includes the requesting control connection itself.
            if stopping is not None:
                await _reply(stopping, {"stopped": True})
            await listener.wait_closed()
        else:
            # A failed lifespan never enters the server's first tick. Give the
            # waiting launcher a bounded, sanitized reason, not a server log.
            control.setblocking(False)
            with suppress(TimeoutError, ConnectionError):
                async with asyncio.timeout(2):
                    conn, _ = await asyncio.get_running_loop().sock_accept(control)
                    reader, writer = await asyncio.open_unix_connection(sock=conn)
                    await reader.readline()
                    path.unlink(missing_ok=True)
                    await _reply(writer, {"error": failure})


if __name__ == "__main__":
    os.umask(0o077)
    os.chdir(Path.home() / ".local/state/lob")
    # Uvicorn re-raises SIGTERM after its shutdown. Allow finally blocks to
    # finish writing the non-market receipt on that path too.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    with (
        socket.socket(fileno=int(sys.argv[1])) as web,
        socket.socket(fileno=int(sys.argv[2])) as private,
    ):
        asyncio.run(_run(web, private, sys.argv[3], sys.argv[4:]))
