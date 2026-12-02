#!/usr/bin/env python3
"""Disposable PR6 qualification server. Never a production launcher or venue feed.

python tools/pr6_controlled_feed.py --state-dir "$PRIVATE_ROOT/new-state" --port 8019
The real API and built React bundle are unchanged. Private command files are the
only test coordination surface; no test HTTP routes or telemetry substitutions.
"""

import argparse
import asyncio
from contextlib import suppress
from hashlib import sha256
import ipaddress
import json
import os
from pathlib import Path
import socket
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
LABEL = "Synthetic controlled live-schema · qualification only · no venues"


def deny_external_network():
    """Fail closed before imports/startup, including ticker/metadata bootstrap.

    This Python audit boundary is process-local, not an OS sandbox attestation.
    Only numeric loopback INET addresses and local socketpairs are allowed.
    """

    def loopback(host):
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    def audit(event, args):
        if event in {"socket.gethostbyname", "socket.gethostbyaddr"}:
            if not loopback(args[0]):
                raise PermissionError("qualification denies external DNS")
        elif event == "socket.getaddrinfo":
            if args[0] is not None and not loopback(args[0]):
                raise PermissionError("qualification denies nonnumeric/external DNS")
        elif event in {"socket.connect", "socket.bind", "socket.sendto"}:
            sock, address = args[0], args[-1]
            if sock.family in {socket.AF_INET, socket.AF_INET6}:
                if not isinstance(address, tuple) or not loopback(address[0]):
                    raise PermissionError("qualification denies non-loopback socket")
            elif event != "socket.bind":
                raise PermissionError("qualification denies external socket endpoints")
        elif event == "socket.getnameinfo":
            if not args[1] & socket.NI_NUMERICHOST:
                raise PermissionError("qualification denies reverse DNS")

    sys.addaudithook(audit)


def private_json(path, value):
    temporary = path.with_suffix(".partial")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")
    temporary.replace(path)


async def serve(args, state):
    import uvicorn
    from src.workstation.adapter_catalog import AdapterCatalog
    from src.workstation.adapters.hyperliquid import HyperliquidAdapter
    from src.workstation.api import create_app
    from src.workstation.demo import demo_source
    from src.workstation.ingestion import FeedSupervisor
    from src.workstation.instruments import MetadataSnapshot
    from src.workstation.recording import RecordingReader
    from src.workstation.runtime import TerminalRuntime, dto
    from src.workstation.subscriptions import SubscriptionRegistry

    class ControlledSupervisor(FeedSupervisor):
        """Test supervisor scheduling; native receive/decode/reduce/publish only."""

        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.commands = asyncio.Queue()
            self.sequence = 0

        def payload(self):
            self.sequence += 1
            stamp = 1700000000000 + self.sequence
            coin = self.instrument.native_symbol
            price = 60000 if coin == "BTC" else 3000
            if self.key.channel == "book":
                message = {
                    "channel": "l2Book",
                    "data": {
                        "coin": coin,
                        "time": stamp,
                        "levels": [
                            [{"px": str(price), "sz": str(self.sequence), "n": 1}],
                            [{"px": str(price + 1), "sz": "2", "n": 1}],
                        ],
                    },
                }
            elif self.key.channel == "trades":
                message = {
                    "channel": "trades",
                    "data": [
                        {
                            "coin": coin,
                            "side": "B",
                            "px": str(price + 1),
                            "sz": "0.1",
                            "time": stamp,
                            "hash": "synthetic-pr6-controlled",
                            "tid": self.sequence,
                        }
                    ],
                }
            elif self.key.channel == "reference":
                message = {"channel": "allMids", "data": {"mids": {coin: str(price)}}}
            else:
                raise ValueError("context intentionally has no completed sample")
            return json.dumps(message, separators=(",", ":")).encode()

        async def process_burst(self, count):
            # Queue multiple actual raw frames before draining: native highwater,
            # not a forged gauge. All batches stay far below raw queue capacity.
            for _ in range(count):
                self._receive(
                    self.payload(),
                    "ws",
                    "ws://127.0.0.1/qualification-input",
                    self.epoch,
                )
            raws = []
            while not self.queue.empty():
                raw = self.queue.get_nowait()
                self.queued_bytes -= len(raw.payload)
                await self._process(raw)
                raws.append(raw)
            return raws

        async def run(self):
            self._running = True
            self._start_epoch(False)
            try:
                if self.key.channel == "book":
                    await self.process_burst(1)
                while True:
                    count, future = await self.commands.get()
                    try:
                        result = await self.process_burst(count)
                    except BaseException as exc:
                        if not future.done():
                            future.set_exception(exc)
                        raise
                    if not future.done():
                        future.set_result(result)
            finally:
                await self._shutdown()

        async def emit(self, count):
            future = asyncio.get_running_loop().create_future()
            self.commands.put_nowait((count, future))
            return await asyncio.wait_for(future, 5)

    instruments = tuple(
        {
            str(spec.instrument.instrument_id): spec.instrument
            for spec in demo_source().streams
            if spec.instrument.venue == "hyperliquid"
            and spec.instrument.market_type == "perpetual"
            and spec.instrument.base.ticker in {"BTC", "ETH"}
        }.values()
    )
    if len(instruments) != 2:
        raise RuntimeError(
            "expected exact BTC/ETH native synthetic metadata population"
        )
    catalog = AdapterCatalog()
    catalog.adapters["hyperliquid"] = HyperliquidAdapter()
    catalog.instruments.apply_metadata(
        MetadataSnapshot("pr6-controlled", 1, "synthetic", instruments)
    )
    registry = SubscriptionRegistry(
        catalog,
        supervisor_factory=ControlledSupervisor,
        lock_path=state / "collector.lock",
    )

    class QualificationRuntime(TerminalRuntime):
        async def start(self):
            await super().start()
            # Descriptor provenance only. Never replace source processing facts.
            self.sources["live"].update(label=LABEL, synthetic=True)

        async def _close(self):
            try:
                await super()._close()
            finally:
                await registry.close()

    runtime = QualificationRuntime(registry=registry, state_dir=state / "native")
    control = state / "control"
    control.mkdir(mode=0o700)
    retained = {}
    population = {
        "schema": 1,
        "label": LABEL,
        "pid": os.getpid(),
        "origin": f"http://127.0.0.1:{args.port}",
        "state_dir": str(state),
        "control_dir": str(control),
        "instruments": dto(instruments),
        "backend_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "frontend_index_sha256": sha256(
            (ROOT / "frontend" / "dist" / "index.html").read_bytes()
        ).hexdigest(),
        "network": "Python socket audit: numeric loopback only; browser separately guarded",
        "scope": "Synthetic source-schema inputs, native measurements, no exchange health",
        "commands": ["sample", "populate", "loss", "readback"],
    }
    private_json(state / "qualification.json", population)

    async def drain():
        async with asyncio.timeout(10):
            while any(
                s.live_queue.qsize() or s.live_inflight
                for s in runtime.sessions.values()
            ):
                await asyncio.sleep(0.01)

    async def evidence():
        await drain()
        return {
            "producer": dto(registry.snapshot()),
            "frames": [await s.frame() for s in tuple(runtime.sessions.values())],
            "recordings": runtime.captures.listing(),
        }

    def capture_readback(capture_id):
        active, expected = retained[capture_id]
        if capture_id in runtime.captures.active or active.recorder._thread.is_alive():
            raise RuntimeError("exact capture writer has not released")
        with RecordingReader(active.recorder.path) as reader:
            reader.verify()
            raw_count = 0
            recorded = {}
            for raw in reader.iter_raw():
                raw_count += 1
                recorded[(str(raw.stream_id), raw.ingest_ordinal)] = raw.payload_sha256
            for raw in expected:
                if (
                    recorded.get((str(raw.stream_id), raw.ingest_ordinal))
                    != raw.payload_sha256
                ):
                    raise RuntimeError(
                        "active-capture input absent or changed in native raw readback"
                    )
            expected_keys = {
                (str(raw.stream_id), raw.ingest_ordinal) for raw in expected
            }
            normalized_keys = set()
            batches = 0
            for batch in reader.iter_batches():
                batches += 1
                for event in batch.events:
                    identity = (str(event.stream_id), event.ingest_ordinal)
                    if identity in expected_keys:
                        if not (
                            event.receive_mono_ns
                            <= event.process_start_mono_ns
                            <= event.process_end_mono_ns
                            <= event.publish_mono_ns
                        ):
                            raise RuntimeError(
                                "recorded native processing chronology mismatch"
                            )
                        normalized_keys.add(identity)
            if normalized_keys != expected_keys:
                raise RuntimeError(
                    "controlled raw input absent from normalized capture"
                )
            return {
                "recording_id": capture_id,
                "writer_released": True,
                "owner_present": active.owner in runtime.sessions,
                "owner_id": active.owner,
                "manifest": dto(reader.manifest),
                "raw_frames": raw_count,
                "normalized_batches": batches,
                "verified_controlled_raw_frames": len(expected),
                "expected_raw": [
                    {
                        "stream_id": str(r.stream_id),
                        "ingest_ordinal": str(r.ingest_ordinal),
                        "payload_sha256": r.payload_sha256,
                    }
                    for r in expected
                ],
            }

    async def execute(command):
        op = command.get("operation")
        if op == "sample":
            return await evidence()
        if op == "populate":
            if len(runtime.sessions) != 2 or runtime.captures.active:
                raise ValueError("populate requires exactly two owners and no capture")
            for key, entry in tuple(registry._entries.items()):
                count = {"book": 7, "trades": 3, "reference": 2, "context": 0}[
                    key.channel
                ]
                if count:
                    await entry.supervisor.emit(count)
                    await drain()
            return await evidence()
        if op == "loss":
            session = runtime.get(command["session_id"])
            capture_id = command["recording_id"]
            active = runtime.captures.active[capture_id]
            if len(runtime.sessions) != 2 or active.owner != session.id:
                raise ValueError(
                    "loss requires two exact owners and this owner's active capture"
                )
            await drain()
            feed = next(
                registry._entries[lease.key].supervisor
                for lease in active.binding.leases
                if lease.key.channel == "book"
                and str(lease.key.instrument_id) == session.instrument_id
            )
            expected = []
            retained[capture_id] = (active, expected)
            before = await evidence()
            # Existing native test coordination: only A's analytical lock stalls.
            # Recorder and raw processing remain active, at unchanged capacities.
            async with session.lock:
                for _ in range(session.live_queue.maxsize + 1):
                    expected.extend(await feed.emit(1))
            await drain()
            if session.status != "unavailable" or "analytical_queue_overflow" not in (
                session.error or ""
            ):
                raise RuntimeError("native analytical loss was not observed")
            if active.recorder.health.incomplete_reasons:
                raise RuntimeError(
                    "capture also lost input; independent-loss population rejected"
                )
            others = [s for s in runtime.sessions.values() if s.id != session.id]
            if any(
                s.telemetry["overflows"] or s.status in {"error", "unavailable"}
                for s in others
            ):
                raise RuntimeError("unheld owner also lost input; population rejected")
            return {
                "before": before,
                "after": await evidence(),
                "recording_id": capture_id,
                "controlled_frames_while_capture_active": len(expected),
                "coordination": "held only exact owner's native analytical lock; no telemetry writes",
            }
        if op == "readback":
            result = await asyncio.to_thread(capture_readback, command["recording_id"])
            return {**result, "evidence": await evidence()}
        raise ValueError("unrecognized private qualification command")

    async def coordinator():
        # This disposable file trigger is not a production poller or route.
        seen = set()
        while True:
            for path in sorted(control.glob("*.request.json")):
                if path.name in seen:
                    continue
                seen.add(path.name)
                try:
                    if path.is_symlink() or path.stat().st_size > 4096:
                        raise ValueError("unsafe command file")
                    command = json.loads(path.read_text())
                    result = {
                        "ok": True,
                        "command": command,
                        "result": await execute(command),
                    }
                except Exception as exc:
                    result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                private_json(
                    control / path.name.replace(".request.json", ".response.json"),
                    result,
                )
            await asyncio.sleep(0.05)

    app = create_app(
        runtime, allowed_hosts=("127.0.0.1",), allowed_origins=(population["origin"],)
    )
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=args.port,
        workers=1,
        ws_max_size=4096,
        ws_max_queue=16,
        limit_concurrency=128,
        timeout_keep_alive=5,
    )
    task = asyncio.create_task(coordinator())
    try:
        await uvicorn.Server(config).serve()
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await runtime.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--state-dir",
        required=True,
        type=Path,
        help="fresh private directory outside checkout; parent must exist",
    )
    parser.add_argument(
        "--port", required=True, type=int, help="explicit numeric loopback HTTP port"
    )
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be 1..65535")
    state = args.state_dir.absolute()
    if (
        state.parent.resolve(strict=True) != state.parent
        or state == ROOT
        or ROOT in state.parents
    ):
        parser.error("state parent must be canonical and outside checkout")
    if not (ROOT / "frontend" / "dist" / "index.html").is_file():
        parser.error("real frontend/dist bundle must already be built")
    os.umask(0o077)
    state.mkdir(mode=0o700)  # Exclusive; never reuse or clean existing state.
    deny_external_network()
    asyncio.run(serve(args, state))


if __name__ == "__main__":
    main()
