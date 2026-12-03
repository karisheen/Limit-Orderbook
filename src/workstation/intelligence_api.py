"""Read-only intelligence transport, isolated from native session ownership."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys
import time
from typing import cast

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from src.market_intelligence.view_model import (
    InvalidQuery,
    MAX_RESPONSE_BYTES,
    ViewLimit,
    encode_view,
    parse_query,
    unavailable,
)

from .ownership import join_owned

_HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
_REQUEST_SECONDS = 10.0
_WORK_SECONDS = 9.75
_MAX_READERS = 2


def _failure(query, reason) -> bytes:
    return encode_view(unavailable(query, reason))


async def _read_bounded(stream) -> bytes:
    output = bytearray()
    while True:
        block = await stream.read(min(65536, MAX_RESPONSE_BYTES + 1 - len(output)))
        if not block:
            return bytes(output)
        output.extend(block)
        if len(output) > MAX_RESPONSE_BYTES:
            raise ViewLimit("worker output exceeds response budget")


class IntelligenceReader:
    """No queue: an admission belongs to its child until that child is reaped.

    Request cancellation signals the owner, never cancels it. SIGKILL terminates
    SQL and all file work together; the OS then releases its retention pin. Even
    a disconnected caller cannot make a still-running child slot available.
    """

    def __init__(self, root: Path | None):
        self.root = root
        self._jobs: dict[asyncio.Task[bytes], asyncio.Event] = {}
        self._closed = False

    def start(self, query, deadline):
        if self._closed or len(self._jobs) >= _MAX_READERS:
            return None
        stop = asyncio.Event()
        task = asyncio.create_task(self._run(query, deadline, stop))
        self._jobs[task] = stop
        return task, stop

    async def _spawn(self, query, deadline):
        descriptor = json.dumps(
            [
                (key, str(value))
                for key, value in asdict(query).items()
                if value is not None
            ],
            separators=(",", ":"),
        )
        environment = os.environ.copy()
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        # Explicit project location, never a requester-supplied command/cwd/path.
        project = Path(__file__).resolve().parents[2]
        return await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-m",
            "src.market_intelligence.view",
            str(self.root),
            descriptor,
            str(deadline),
            cwd=project,
            env=environment,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=65536,
        )

    async def _run(self, query, deadline, stop) -> bytes:
        process = None
        reading = stopping = None
        try:
            process = await self._spawn(query, deadline)
            reading = asyncio.create_task(_read_bounded(process.stdout))
            stopping = asyncio.create_task(stop.wait())
            done, _ = await asyncio.wait(
                (reading, stopping),
                timeout=max(0, deadline - time.monotonic()),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if stopping in done:
                return _failure(query, "cancelled")
            if reading not in done:
                return _failure(query, "deadline_exceeded")
            payload = reading.result()
            # EOF is not proof of process exit: a child may close stdout early.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return _failure(query, "deadline_exceeded")
            exited = asyncio.create_task(process.wait())
            try:
                done, _ = await asyncio.wait(
                    (exited, stopping),
                    timeout=remaining,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if stopping in done:
                    return _failure(query, "cancelled")
                if exited not in done:
                    return _failure(query, "deadline_exceeded")
                if exited.result() != 0 or not payload:
                    return _failure(query, "worker_failed")
                return payload
            finally:
                if not exited.done():
                    exited.cancel()
                await asyncio.gather(exited, return_exceptions=True)
        except ViewLimit:
            return _failure(query, "resource_limit")
        except OSError:
            return _failure(query, "worker_unavailable")
        finally:
            if process is not None:
                if process.returncode is None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
            tasks = [task for task in (reading, stopping) if task is not None]
            for task in tasks:
                if not task.done():
                    task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            if process is not None:
                # Drain only after killing the child. A paused stdout transport
                # can otherwise keep Process.wait() pending even after SIGKILL.
                # Discard in fixed chunks; oversized output is never retained.
                while await process.stdout.read(65536):
                    pass
                # No slot is freed while file work or its retention pin survives.
                await process.wait()
            self._jobs.pop(cast(asyncio.Task[bytes], asyncio.current_task()), None)

    async def close(self):
        self._closed = True
        for stop in tuple(self._jobs.values()):
            stop.set()
        if self._jobs:
            await join_owned(asyncio.gather(*tuple(self._jobs), return_exceptions=True))


async def _disconnect(request):
    while True:
        if (await request.receive())["type"] == "http.disconnect":
            return


def create_router(root: Path | None):
    """Constructing even an enabled router does not open a catalog or worker."""
    router = APIRouter()
    reader = IntelligenceReader(root)

    @router.get("/api/v1/intelligence/view")
    async def intelligence_view(request: Request):
        began = time.monotonic()
        # Bound input before Starlette allocates the decoded key/value list.
        if len(request.scope.get("query_string", b"")) > 2048:
            return JSONResponse(
                {"detail": "query too long"}, status_code=422, headers=_HEADERS
            )
        try:
            query = parse_query(request.query_params.multi_items())
        except InvalidQuery as exc:
            return JSONResponse({"detail": str(exc)}, status_code=422, headers=_HEADERS)
        if reader.root is None:
            return Response(
                _failure(query, "not_configured"),
                media_type="application/json",
                headers=_HEADERS,
            )
        owned = reader.start(query, began + _WORK_SECONDS)
        if owned is None:
            return Response(
                _failure(query, "busy"), media_type="application/json", headers=_HEADERS
            )
        job, stop = owned
        disconnected = asyncio.create_task(_disconnect(request))
        try:
            done, _ = await asyncio.wait(
                (job, disconnected),
                timeout=max(0, began + _REQUEST_SECONDS - time.monotonic()),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if disconnected in done:
                payload = _failure(query, "cancelled")
            elif job in done:
                payload = job.result()
            else:
                payload = _failure(query, "deadline_exceeded")
            return Response(payload, media_type="application/json", headers=_HEADERS)
        finally:
            stop.set()
            disconnected.cancel()
            await join_owned(asyncio.gather(disconnected, return_exceptions=True))

    return router, reader
