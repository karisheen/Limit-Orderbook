"""TEST ONLY: authored SYNTHETIC / CONTROLLED Kraken qualification, never live evidence.

python -m tools.pr10_controlled --port 8019 --state-dir /private/new-directory
python -m tools.pr10_controlled --measure --state-dir /private/new-directory

Only this launcher injects transports. Production API, bundle, registry, supervisor,
adapter, reducer, capture and replay remain native. No production CLI imports this
module. The Python audit fence is process-local, not an OS sandbox attestation.
"""

import argparse
import asyncio
from collections import Counter, defaultdict
from contextlib import suppress
import ctypes
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import ipaddress
import json
import math
import os
from pathlib import Path
import resource
import shutil
import socket
import stat
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit
import zlib
import weakref

ROOT = Path(__file__).resolve().parents[1]
LABEL = "SYNTHETIC / CONTROLLED · authored Kraken inputs · NOT live market evidence"
PRIMARY = "kraken:spot-v2:spot:BTC/USD"
PEER = "kraken:spot-v2:spot:ETH/USD"
STREAMING = "kraken:spot-v2:spot:SOL/USD"
SUSPENDED = "kraken:spot-v2:spot:ADA/USD"
DENIED = "kraken:spot-v2:spot:XRP/USD"
UNSUPPORTED = "kraken:spot-v2:spot:DOGE/USD"
FAULTS = frozenset(
    {"hold_book", "recover", "checksum", "disconnect", "drop", "peer_failure"}
)
TICK_SECONDS = 0.25
MEASURE_SECONDS = 70
COVERAGE_SECONDS = MEASURE_SECONDS
CANDIDATES = (PEER, STREAMING, SUSPENDED, DENIED, UNSUPPORTED)
REFUSALS = {
    SUSPENDED: "product_suspended",
    DENIED: "data_blocked",
    UNSUPPORTED: "data_unsupported",
}


def private_state(path):
    """Never reuse contents, follow symlinks, or write into the checkout."""
    path = Path(path)
    if not path.is_absolute() or path.parent.resolve(strict=True) != path.parent:
        raise ValueError("state-dir must be absolute with an existing canonical parent")
    if path == ROOT or ROOT in path.parents or path.is_symlink():
        raise ValueError("state-dir must be outside checkout and not a symlink")
    # Protect every directory entry, not only the empty leaf. A root/owned
    # sticky directory (e.g. /private/tmp) protects an owned child from peers.
    for parent in path.parents:
        info = parent.stat()
        if info.st_uid not in {0, os.getuid()} or (
            info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX
        ):
            raise ValueError("state-dir requires a protected canonical parent chain")
    if path.exists():
        info = path.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError("state-dir must be an owned directory")
        if stat.S_IMODE(info.st_mode) & 0o077 or any(path.iterdir()):
            raise ValueError("existing state-dir must be private and empty")
    else:
        path.mkdir(mode=0o700)
    return path


def deny_network():
    def loopback(host):
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    def audit(event, args):
        if event in {
            "socket.gethostbyname",
            "socket.gethostbyaddr",
            "socket.getaddrinfo",
        }:
            if args[0] is not None and not loopback(args[0]):
                raise PermissionError("CONTROLLED fixture denies external DNS")
        elif event in {"socket.connect", "socket.bind", "socket.sendto"}:
            sock, address = args[0], args[-1]
            if sock.family in {socket.AF_INET, socket.AF_INET6}:
                if not isinstance(address, tuple) or not loopback(address[0]):
                    raise PermissionError(
                        "CONTROLLED fixture denies non-loopback socket"
                    )
            elif event != "socket.bind":
                raise PermissionError(
                    "CONTROLLED fixture denies external socket endpoints"
                )
        elif event == "socket.getnameinfo" and not args[1] & socket.NI_NUMERICHOST:
            raise PermissionError("CONTROLLED fixture denies reverse DNS")

    sys.addaudithook(audit)


def encoded(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode()


def timestamp(wall_ns):
    seconds, nanos = divmod(wall_ns, 1_000_000_000)
    return (
        datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        + f".{nanos:09d}Z"
    )


def metadata(adapter):
    rows = {}
    for base in ("BTC", "ETH", "SOL", "ADA", "XRP", "DOGE"):
        rows[base + "USD"] = {
            "wsname": base + "/USD",
            "base": base,
            "quote": "USD",
            "lot_decimals": 8,
            "pair_decimals": 2,
            "tick_size": "0.01",
            "status": "maintenance" if base == "ADA" else "online",
        }
    snapshot = adapter.parse_metadata(
        encoded({"error": [], "result": rows}), fetch_wall_ns=1_700_000_000_000_000_000
    )
    instruments = []
    for instrument in snapshot.instruments:
        changes = {"metadata_source": LABEL, "data_access": "available"}
        if instrument.instrument_id == STREAMING:
            from src.workstation.instruments import OrderConstraints

            changes.update(
                metadata_status="streaming_only",
                status="unknown",
                tick_size=None,
                lot_size=None,
                constraints=OrderConstraints(
                    price_rule="unconstrained", size_rule="unconstrained"
                ),
            )
        elif instrument.instrument_id == DENIED:
            changes["data_access"] = "blocked"
        elif instrument.instrument_id == UNSUPPORTED:
            changes["data_access"] = "unsupported"
        instruments.append(replace(instrument, **changes))
    return replace(snapshot, source=LABEL, instruments=tuple(instruments))


def book_payload(symbol, sequence, wall_ns, *, snapshot=False, corrupt=False):
    """Numeric JSON and independently authored CRC, not adapter-generated checksums."""
    price = 60000 if symbol == "BTC/USD" else 3000
    quantity = 1 + sequence % 9
    bids = [
        {"price": price - index, "qty": quantity if index == 0 else index + 1}
        for index in range(25)
    ]
    asks = [{"price": price + 1 + index, "qty": index + 2} for index in range(25)]
    crc_input = "".join(
        str(row["price"]) + str(row["qty"])
        for side in (asks, bids)
        for row in side[:10]
    )
    checksum = zlib.crc32(crc_input.encode("ascii")) & 0xFFFFFFFF
    row = {
        "symbol": symbol,
        "bids": bids if snapshot else bids[:1],
        "asks": asks if snapshot else [],
        "checksum": checksum ^ int(corrupt),
        "timestamp": timestamp(wall_ns),
    }
    return encoded(
        {"channel": "book", "type": "snapshot" if snapshot else "update", "data": [row]}
    )


def trade_payload(symbol, sequence, wall_ns, *, history=False):
    price = 60000 if symbol == "BTC/USD" else 3000
    return encoded(
        {
            "channel": "trade",
            "type": "snapshot" if history else "update",
            "data": [
                {
                    "symbol": symbol,
                    "price": price + sequence % 2,
                    "qty": 1,
                    "side": "buy" if sequence % 2 else "sell",
                    "ord_type": "market",
                    "trade_id": sequence,
                    "timestamp": timestamp(wall_ns),
                }
            ],
        }
    )


class Distribution:
    """Bounded exact retained population; saturation is explicit, never a pass."""

    def __init__(self):
        self.values = []
        self.total = 0

    def add(self, value):
        self.total += 1
        if len(self.values) < 100_000:
            self.values.append(value)

    def report(self):
        values = sorted(self.values)

        def percentile(fraction):
            return (
                values[max(0, math.ceil(len(values) * fraction) - 1)]
                if values
                else None
            )

        return {
            "n": len(values),
            "observed": self.total,
            "omitted": self.total - len(values),
            "unit": "ms",
            "quantile_definition": "nearest rank: sorted retained values[ceil(p*n)-1]; null for empty populations; successful-only where labeled; omitted values excluded",
            "p50": percentile(0.5),
            "p95": percentile(0.95),
            "p99": percentile(0.99),
            "max": values[-1] if values else None,
            "sparse": len(values) < 100,
        }


class AuthoredSocket:
    """Injected WS transport; FeedSupervisor still owns reader/recovery/backoff."""

    def __init__(self, fixture, feed):
        self.fixture, self.feed = fixture, feed
        self.sent = False
        self.initial = True
        self.closed = False
        self.wake = asyncio.Event()
        self.ack = None

    async def __aenter__(self):
        self.fixture.sockets.add(self)
        self.fixture.counters["connection_attempts"] += 1
        return self

    async def __aexit__(self, *_):
        self.closed = True
        self.wake.set()
        self.fixture.sockets.discard(self)

    async def send(self, body):
        request = json.loads(body)
        params = request["params"]
        expected = self.feed.adapter.subscription_requests(
            self.feed.instrument, self.feed.key
        )[0].body
        if encoded(request) != expected:
            raise ValueError("unexpected authored subscription")
        self.ack = encoded(
            {
                "method": "subscribe",
                "success": True,
                "result": {**params, "symbol": self.feed.instrument.native_symbol},
            }
        )
        self.sent = True
        self.wake.set()
        self.fixture.counters["subscription_requests"] += 1

    def __aiter__(self):
        return self

    async def __anext__(self):
        while not self.sent:
            await self.wake.wait()
            self.wake.clear()
        if self.ack is not None:
            result, self.ack = self.ack, None
            return result
        while True:
            if self.closed:
                raise StopAsyncIteration
            instrument_id = str(self.feed.key.instrument_id)
            peer_held = instrument_id == PEER and self.fixture.peer_failed
            held = (
                instrument_id == PRIMARY
                and self.feed.key.channel == "book"
                and self.fixture.hold_book
            )
            if not held and not peer_held:
                break
            self.wake.clear()
            await self.wake.wait()
        await asyncio.sleep(TICK_SECONDS)
        if self.closed:
            raise StopAsyncIteration
        self.fixture.sequence[(instrument_id, self.feed.key.channel)] += 1
        sequence = self.fixture.sequence[(instrument_id, self.feed.key.channel)]
        # Authored event clock is deterministic per channel. Receive/processing
        # clocks below are untouched real monotonic clocks, never accelerated.
        wall = self.fixture.wall_origin + sequence * int(TICK_SECONDS * 1e9)
        if self.feed.key.channel == "book":
            corrupt = instrument_id in self.fixture.corrupt
            self.fixture.corrupt.discard(instrument_id)
            result = book_payload(
                self.feed.instrument.native_symbol,
                sequence,
                wall,
                snapshot=self.initial,
                corrupt=corrupt,
            )
            if corrupt:
                # Hold subsequent bootstrap until the browser has observed the
                # native rejection and explicitly POSTed recover.
                self.fixture.hold_book = True
        else:
            result = trade_payload(
                self.feed.instrument.native_symbol, sequence, wall, history=self.initial
            )
        self.initial = False
        return result


class ControlledFixture:
    def __init__(self, state):
        from src.workstation.adapter_catalog import AdapterCatalog
        from src.workstation.adapters.kraken import KrakenAdapter
        from src.workstation.ingestion import FeedSupervisor
        from src.workstation.runtime import TerminalRuntime
        from src.workstation.subscriptions import SubscriptionRegistry

        self.state = Path(state)
        self.wall_origin = time.time_ns()
        self.started = time.monotonic()
        self.cpu_started = time.process_time()
        self.sequence = Counter()
        self.counters = Counter()
        self.stages = defaultdict(Distribution)
        self.sockets = set()
        self.corrupt = set()
        self.hold_book = False
        self.peer_failed = False
        self.affected_channels = set()
        self.retired_raw = {}
        self.recorders = {}
        self.fault_log = []
        self.sampler = None
        self.analytical_samples = {}
        self.analytical_highwater = Counter()
        fixture = self

        class MeasuredSupervisor(FeedSupervisor):
            def _receive(self, payload, *args, **kwargs):
                # Common actual ingress boundary includes ACKs and forced offers,
                # including rejected queue admissions. Not sealed raw counts.
                fixture.counters["authored_frames"] += 1
                fixture.counters["authored_bytes"] += len(payload)
                if payload.startswith(b'{"method":'):
                    fixture.counters["authored_control_frames"] += 1
                    fixture.counters["authored_control_bytes"] += len(payload)
                return super()._receive(payload, *args, **kwargs)

            async def run(self):
                try:
                    await super().run()
                finally:
                    key = repr(self.key)
                    previous = fixture.retired_raw.get(
                        key, {"count": 0, "bytes": 0, "capture_complete": True}
                    )
                    fixture.retired_raw[key] = {
                        "count": max(previous["count"], self.queue_highwater_count),
                        "bytes": max(previous["bytes"], self.queue_highwater_bytes),
                        "capture_complete": previous["capture_complete"]
                        and self.capture_complete,
                    }

            async def _process(self, frame):
                previous = self.last_processing
                try:
                    await super()._process(frame)
                finally:
                    observation = self.last_processing
                    if observation is not None and observation is not previous:
                        prefix = f"{self.key.instrument_id}/{self.key.channel}/"
                        fixture.stages[prefix + "raw_queue_wait"].add(
                            (
                                observation.queue_exit_mono_ns
                                - observation.receive_mono_ns
                            )
                            / 1e6
                        )
                        fixture.stages[prefix + "decode"].add(
                            (
                                observation.decode_end_mono_ns
                                - observation.decode_start_mono_ns
                            )
                            / 1e6
                        )
                        fixture.stages[prefix + "validation"].add(
                            (
                                observation.validation_end_mono_ns
                                - observation.decode_end_mono_ns
                            )
                            / 1e6
                        )
                        # ACKs, heartbeat controls, bad CRCs and retained old books
                        # are excluded even when the previous book was valid.
                        if (
                            self.key.channel == "book"
                            and self.book is not None
                            and self.book.quality.integrity == "valid"
                            and json.loads(frame.payload).get("channel") == "book"
                            and not self._fault.is_set()
                        ):
                            fixture.stages[prefix + "receive_to_validated_book"].add(
                                (
                                    observation.validation_end_mono_ns
                                    - observation.receive_mono_ns
                                )
                                / 1e6
                            )

        def factory(adapter, instrument, key, **kwargs):
            if instrument.instrument_id not in {PRIMARY, PEER, STREAMING}:
                raise ValueError("CONTROLLED transport refuses this exact candidate")
            feed = MeasuredSupervisor(
                adapter,
                instrument,
                key,
                ws_connect=lambda *a, **kw: AuthoredSocket(self, feed_ref()),
                http_fetch=self.fetch,
                **kwargs,
            )
            feed_ref = weakref.ref(feed)
            return feed

        adapter = KrakenAdapter()
        catalog = AdapterCatalog()
        catalog.adapters["kraken"] = adapter
        catalog.instruments.apply_metadata(metadata(adapter))
        self.registry = SubscriptionRegistry(
            catalog, supervisor_factory=factory, lock_path=self.state / "collector.lock"
        )

        class ControlledRuntime(TerminalRuntime):
            async def start(self):
                await super().start()
                self.sources["live"].update(label=LABEL, synthetic=True)

            async def recording_action(self, request, *, stop=False):
                result = await super().recording_action(request, stop=stop)
                for capture_id, active in self.captures.active.items():
                    fixture.recorders[capture_id] = active.recorder
                    self.captures.rows[capture_id]["label"] = LABEL
                for source in self.sources.values():
                    if source["mode"] == "replay":
                        source.update(label=LABEL, synthetic=True)
                return result

            async def _close(self):
                try:
                    await super()._close()
                finally:
                    await fixture.registry.close()

        self.runtime = ControlledRuntime(
            registry=self.registry, state_dir=self.state / "native"
        )

    async def fetch(self, request, **kwargs):
        """Only independent authored OHLC through the unmodified CandleService."""
        url = urlsplit(request.endpoint_id)
        if (
            url.scheme != "https"
            or url.netloc != "api.kraken.com"
            or url.path != "/0/public/OHLC"
        ):
            self.counters["denied_fetches"] += 1
            raise PermissionError(
                "CONTROLLED fixture denies discovery, depth fallback and all other HTTP"
            )
        query = parse_qs(url.query)
        pair = query["pair"][0]
        if pair not in {"BTCUSD", "ETHUSD", "SOLUSD"}:
            raise PermissionError("CONTROLLED candle candidate denied")
        self.counters["authored_candle_requests"] += 1
        width = int(query["interval"][0]) * 60
        end = int(time.time()) // width * width
        start = max(int(query["since"][0]) // width * width, end - 499 * width)
        base = 60000 if pair == "BTCUSD" else 3000
        rows = []
        for index, stamp in enumerate(range(start, end + 1, width)):
            # Independent price history, not synthetic aggregation of the tape.
            opening = base + index % 7
            rows.append(
                [
                    stamp,
                    str(opening),
                    str(opening + 3),
                    str(opening - 2),
                    str(opening + 1),
                    str(opening),
                    "17",
                    11,
                ]
            )
        return encoded({"error": [], "result": {pair: rows, "last": end}})

    async def sample(self):
        while True:
            for session in tuple(self.runtime.sessions.values()):
                # Distinct last-value gauges sampled every 50ms, not all batches,
                # not observer CPU and never a sample of every pump callback.
                token = (
                    session.telemetry.get("queue_wait_ms"),
                    session.telemetry.get("observer_duration_ms"),
                )
                if self.analytical_samples.get(session.id) != token:
                    self.analytical_samples[session.id] = token
                    for name, value in zip(
                        (
                            "analytical_queue_wait_last_value_sampled",
                            "session_work_elapsed_last_value_sampled",
                        ),
                        token,
                    ):
                        if value is not None:
                            self.stages[name].add(value)
                self.analytical_highwater[session.id] = max(
                    self.analytical_highwater[session.id], session.live_bytes
                )
            await asyncio.sleep(0.05)

    async def fault(self, kind):
        if kind not in FAULTS:
            raise ValueError("unknown controlled fault")
        affected = PEER if kind == "peer_failure" else PRIMARY
        restored = []
        restored_at = None
        if kind == "recover":
            restored = sorted(self.affected_channels)
            self.hold_book = self.peer_failed = False
            restored_at = time.monotonic_ns()
            for ws in tuple(self.sockets):
                if (
                    str(ws.feed.key.instrument_id),
                    ws.feed.key.channel,
                ) in self.affected_channels:
                    ws.wake.set()
            self.affected_channels.clear()
        else:
            channels = (
                ("book", "trades")
                if kind in {"disconnect", "peer_failure"}
                else ("book",)
            )
            self.affected_channels.update((affected, channel) for channel in channels)
            if kind in {"hold_book", "disconnect"}:
                self.hold_book = True
            elif kind == "checksum":
                self.corrupt.add(PRIMARY)
                self.hold_book = False
            elif kind == "peer_failure":
                self.peer_failed = True
            if kind in {"disconnect", "peer_failure"}:
                for ws in tuple(self.sockets):
                    if str(ws.feed.key.instrument_id) == affected:
                        ws.closed = True
                        ws.wake.set()
        if kind == "drop":
            self.hold_book = True
            for key, entry in tuple(self.registry._entries.items()):
                if str(key.instrument_id) == PRIMARY and key.channel == "book":
                    feed = entry.supervisor
                    # Actual required raw-queue overflow, not a fabricated health
                    # counter: native receive boundary records every lost ordinal.
                    for index in range(feed.config.queue_count + 1):
                        payload = book_payload("BTC/USD", index, time.time_ns())
                        self.counters["forced_burst_offers"] += 1
                        self.counters["forced_burst_bytes"] += len(payload)
                        feed._receive(
                            payload, "ws", feed.adapter.websocket_url, feed.epoch
                        )
        row = {
            "kind": kind,
            "elapsed_seconds": time.monotonic() - self.started,
            "restored_channels": restored,
            "restored_mono_ns": str(restored_at) if restored_at is not None else None,
        }
        self.fault_log.append(row)
        return {
            "evidence": LABEL,
            "fault": row,
            "applied_to": (
                sorted({instrument for instrument, _ in restored})
                if kind == "recover"
                else [affected]
            ),
        }

    def status(self, *, include_stages=True):
        from src.workstation.runtime import dto, LIVE_QUEUE_BYTES

        usage = resource.getrusage(resource.RUSAGE_SELF)
        elapsed = time.monotonic() - self.started
        leases = tuple(self.registry._leases.values())
        active_owners = {str(item.client_id) for item in leases}
        recorder_owners = {
            str(active.binding.client_id)
            for active in self.runtime.captures.active.values()
        }
        sessions = set(self.runtime.sessions)
        return {
            "schema": "pr10-controlled.v1",
            "evidence": LABEL,
            "live_qualification": "BLOCKED",
            "network": "numeric loopback only; authored transports; zero provider requests",
            "request_ceilings": "not live-enforced; no live authorization or provider traffic",
            "elapsed_real_seconds": elapsed,
            "authored_tick_seconds": TICK_SECONDS,
            "counters": dict(self.counters),
            "physical_key_count": len(self.registry._entries),
            "physical_keys": dto(tuple(self.registry._entries)),
            "leases": dto(leases),
            "orphan_owners": sorted(active_owners - sessions - recorder_owners),
            "socket_count": len(self.sockets),
            "session_count": len(sessions),
            "writer_threads": [
                {
                    "id": key,
                    "alive": recorder._thread.is_alive(),
                    "active": key in self.runtime.captures.active,
                }
                for key, recorder in self.recorders.items()
            ],
            "threads_self_only": [thread.name for thread in threading.enumerate()],
            "stages": {name: values.report() for name, values in self.stages.items()}
            if include_stages
            else {},
            "stage_populations": {
                "raw_queue_wait/decode/validation": "native processing stamps for processed data and controls; failed frames without processing observation excluded",
                "receive_to_validated_book": "successful authored book payloads with native valid integrity; excludes ACKs, controls and rejected CRCs",
                "analytical_queue_wait_last_value_sampled": "50ms sampling of changed production (queue_wait, work_elapsed) tuples; last-batch gauge, not all-event latency",
                "session_work_elapsed_last_value_sampled": "same sampled tuples; elapsed session.work including scheduling, not observer CPU",
            },
            "raw": {
                "count_bound": self.registry.config.queue_count,
                "byte_bound": self.registry.config.queue_bytes,
                "streams": dto(self.registry.snapshot()),
                "retired_highwater_by_key": dict(self.retired_raw),
            },
            "analytical": {
                "count_bound": 256,
                "byte_bound": LIVE_QUEUE_BYTES,
                "byte_highwater_population": "production all-admission count/bytes incl in-flight; sampled bytes separately labeled",
                "sessions": [
                    {
                        "id": session.id,
                        "telemetry": dict(session.telemetry),
                        "charged_bytes": session.live_bytes,
                        "sampled_highwater_bytes": self.analytical_highwater[
                            session.id
                        ],
                    }
                    for session in self.runtime.sessions.values()
                ],
            },
            "writer": [
                {
                    "id": key,
                    "health": dto(recorder.health),
                    "count_bound": recorder.limits.queue_count,
                    "byte_bound": recorder.limits.queue_bytes,
                }
                for key, recorder in self.recorders.items()
            ],
            "resources": {
                "scope": "backend self only; no browser or other process",
                "cpu_seconds": time.process_time() - self.cpu_started,
                "mean_one_core_percent": 100
                * (time.process_time() - self.cpu_started)
                / elapsed,
                "rss_highwater_bytes": usage.ru_maxrss
                * (1 if sys.platform == "darwin" else 1024),
            },
            "faults": list(self.fault_log),
        }

    def app(self, port=8019):
        from fastapi import APIRouter, Request
        from src.workstation import candles, capture_service
        from src.workstation.api import create_app

        fixture = self
        app = create_app(
            self.runtime,
            allowed_hosts=("127.0.0.1",),
            allowed_origins=(f"http://127.0.0.1:{port}",),
            intelligence_root=self.state / "absent-intelligence",
        )
        original_lifespan = app.router.lifespan_context
        from contextlib import asynccontextmanager

        native_recorder = capture_service.Recorder

        class AuthoredRecorder(native_recorder):
            def __init__(self, *args, **kwargs):
                config = dict(kwargs.get("config", ()))
                config["evidence_class"] = "synthetic_controlled"
                kwargs["config"] = tuple(sorted(config.items()))
                kwargs.update(
                    provenance=LABEL,
                    license="authored test inputs only",
                    code_revision="pr10-controlled:"
                    + sha256(Path(__file__).read_bytes()).hexdigest(),
                )
                super().__init__(*args, **kwargs)

        @asynccontextmanager
        async def lifespan(application):
            previous = candles.fetch_public
            candles.fetch_public = fixture.fetch
            previous_recorder = capture_service.Recorder
            capture_service.Recorder = AuthoredRecorder
            try:
                async with original_lifespan(application):
                    fixture.sampler = asyncio.create_task(fixture.sample())
                    try:
                        yield
                    finally:
                        fixture.sampler.cancel()
                        with suppress(asyncio.CancelledError):
                            await fixture.sampler
            finally:
                candles.fetch_public = previous
                capture_service.Recorder = previous_recorder

        app.router.lifespan_context = lifespan
        router = APIRouter()

        @router.get("/__pr10/status")
        async def status_route():
            return fixture.status()

        @router.post("/__pr10/fault")
        async def fault_route(request: Request):
            body = await request.json()
            if (
                not isinstance(body, dict)
                or set(body) != {"kind"}
                or not isinstance(body["kind"], str)
            ):
                raise ValueError("fault requires exactly {kind: string}")
            return await fixture.fault(body["kind"])

        # StaticFiles is a root mount; test routes must precede it.
        app.router.routes[0:0] = router.routes
        return app


def readback(path):
    from src.workstation.recording import RecordingReader
    from src.workstation.replay import ReplaySession

    results = {}
    with RecordingReader(path) as reader:
        reader.verify()
        for mode in ("raw", "normalized"):
            replay = ReplaySession(reader, mode=mode, checkpoint_policy="reject")
            try:
                count = event_count = 0
                while batches := replay.step(128):
                    count += len(batches)
                    event_count += sum(len(batch.events) for batch in batches)
                if (
                    count != reader.manifest.batch_count
                    or event_count != reader.manifest.event_count
                ):
                    raise AssertionError("truncated replay")
                digest = replay.state_hash
                replay.seek_delivery(count)
                if replay.state_hash != digest:
                    raise AssertionError("checkpoint seek parity failed")
                results[mode] = {
                    "batches": count,
                    "events": event_count,
                    "state_hash": digest,
                    "seek": replay.checkpoint_status,
                }
            finally:
                replay.close()
        if results["raw"]["state_hash"] != results["normalized"]["state_hash"]:
            raise AssertionError("raw/normalized replay parity failed")
        results["complete"] = reader.manifest.complete
        results["provenance"] = reader.manifest.provenance
        results["evidence_class"] = dict(reader.manifest.config).get("evidence_class")
        results["checkpoint_count"] = reader.manifest.checkpoint_count
        results["raw_frames"] = sum(1 for _ in reader.iter_raw())
        results["files"] = [
            {"path": entry.path, "kind": entry.kind, "bytes": entry.size_bytes}
            for entry in reader.manifest.files
        ]
    results["disk_bytes_including_indexes_checkpoints"] = sum(
        item.stat().st_size for item in Path(path).rglob("*") if item.is_file()
    )
    return results


def measurement_report():
    return {
        "schema": "pr10-controlled-measure.v2",
        "evidence": LABEL,
        "live_qualification": "BLOCKED",
        "daily_ready": False,
        "coverage_limit_seconds": MEASURE_SECONDS,
        "population": "fault-rich coverage; separate isolated lifecycle attempts, not nominal qualification",
        "scheduled_seconds": COVERAGE_SECONDS,
        "coverage_basis": "periodic readiness polls in one-second bins at proven native evaluation time, otherwise only within-bin request intervals; not full tick completeness or continuous eligibility between polls",
        "bin_seconds": 1,
        "bins": [
            {
                "second": index,
                "book": False,
                "trades": False,
                "joint": False,
                "sample_count": 0,
                "cuts": [],
                "discarded_cuts": [],
            }
            for index in range(COVERAGE_SECONDS)
        ],
        "cycles": [
            {
                "index": index + 1,
                "requested": CANDIDATES[index % len(CANDIDATES)],
                "attempted": False,
                "outcome": "not_reached",
                "phases": {
                    name: {"state": "not_reached"}
                    for name in ("primary", "candidate", "restore")
                },
            }
            for index in range(20)
        ],
        "failures": [],
        "recordings": [],
        "recoveries": [],
        "clock_contract": "authored 250ms event increments; real monotonic receive/process; independent cuts from before admission through setup and sealing; crossing-bin requests require a unique registry-clock evaluation inside the request interval, otherwise discarded; native evaluation is not browser receipt",
        "startup_basis": "zero fabricated preselection samples; actual pending observations before admission remain ineligible",
        "browser": "not measured by headless exercise",
    }


def invalidate_recoveries(report, instrument, fault_mono_ns):
    """End unresolved restoration windows before another same-scope fault."""
    for recovery in report["recoveries"]:
        if (
            recovery["instrument_id"] == instrument
            and recovery["recovered_after_seconds"] is None
            and recovery["invalidated_mono_ns"] is None
        ):
            recovery["invalidated_mono_ns"] = str(fault_mono_ns)


def _native_evaluation_ns(rows, clock_id, request_at, observed_at):
    """Recover the evaluation clock, never the source observation or HTTP receipt."""
    if not clock_id:
        return None
    evaluation = None
    complete_pair = False
    instruments = set()
    for row in rows:
        if row["instrument_id"] in instruments:
            return None
        instruments.add(row["instrument_id"])
        stamped = 0
        for name in ("book", "trades"):
            lane = row[name]
            observed = lane.get("last_observed_mono_ns")
            age = lane.get("age_ns")
            if observed is None and age is None:
                continue
            if observed is None or age is None or lane.get("clock_id") != clock_id:
                return None
            observed, age = int(observed), int(age)
            if observed < 0 or age < 0:
                return None
            candidate = observed + age
            if evaluation is not None and evaluation != candidate:
                return None
            evaluation = candidate
            stamped += 1
        complete_pair |= stamped == 2
    if (
        complete_pair
        and evaluation is not None
        and request_at <= evaluation / 1e9 <= observed_at
    ):
        return evaluation
    return None


def record_cut(report, started, request_at, observed_at, rows):
    """Attribute only proven evaluations; keep ambiguous crossings diagnostic."""
    evaluation_ns = _native_evaluation_ns(
        rows, report.get("registry_clock_id"), request_at, observed_at
    )
    cut_at = evaluation_ns / 1e9 if evaluation_ns is not None else observed_at
    index = math.floor(cut_at - started)
    if index < 0 or index >= len(report["bins"]):
        return
    primary = next((row for row in rows if row["instrument_id"] == PRIMARY), None)
    crossed = math.floor(request_at - started) != math.floor(observed_at - started)
    discarded = crossed and evaluation_ns is None
    cut = {
        "elapsed": cut_at - started,
        "request_elapsed": request_at - started,
        "response_elapsed": observed_at - started,
        "evaluation_mono_ns": str(evaluation_ns) if evaluation_ns is not None else None,
        "evaluation_clock_id": (
            report.get("registry_clock_id") if evaluation_ns is not None else None
        ),
        "attribution": (
            "native_evaluation"
            if evaluation_ns is not None
            else "unproven_crossing"
            if discarded
            else "request_interval"
        ),
        "crossed_bin_boundary": crossed,
        "book": bool(primary and primary["book"]["eligible"]),
        "trades": bool(primary and primary["trades"]["eligible"]),
        "readiness": rows,
    }
    report["bins"][index]["discarded_cuts" if discarded else "cuts"].append(cut)
    if discarded:
        return
    for recovery in report["recoveries"]:
        restored_at = int(recovery["restored_mono_ns"]) / 1e9
        invalidated = recovery["invalidated_mono_ns"]
        if (
            recovery["recovered_after_seconds"] is not None
            or (
                evaluation_ns is not None
                and (
                    report["registry_clock_id"] != recovery["clock_id"]
                    or cut_at <= restored_at
                )
            )
            or (evaluation_ns is None and request_at < restored_at)
            or (invalidated is not None and cut_at >= int(invalidated) / 1e9)
        ):
            continue
        row = next(
            (row for row in rows if row["instrument_id"] == recovery["instrument_id"]),
            None,
        )
        if row and all(
            row[lane]["eligible"]
            and row[lane]["clock_id"] == recovery["clock_id"]
            and row[lane]["last_observed_mono_ns"] is not None
            and int(row[lane]["last_observed_mono_ns"])
            > int(recovery["restored_mono_ns"])
            for lane in ("book", "trades")
        ):
            recovery["recovered_after_seconds"] = cut_at - restored_at
            recovery["evaluation_mono_ns"] = cut["evaluation_mono_ns"]
            recovery["attribution"] = cut["attribution"]
            # Trade readiness uses the actual last nonhistory print, never ACK,
            # subscription snapshot or heartbeat receive time.
            recovery["readiness"] = row


async def sample_coverage(report, started, observe):
    """Observe independently of slow admission, candles, faults and sealing."""
    deadline = started + len(report["bins"])
    while time.monotonic() < deadline:
        request_at = time.monotonic()
        rows = await observe()
        record_cut(report, started, request_at, time.monotonic(), rows)
        await asyncio.sleep(min(0.1, max(0, deadline - time.monotonic())))


def current_rss_bytes():
    """Current resident pages of this process, not getrusage's lifetime peak."""
    if sys.platform.startswith("linux"):
        with open("/proc/self/statm", encoding="ascii") as stream:
            return int(stream.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    if sys.platform == "darwin":

        class MachTaskBasicInfo(ctypes.Structure):
            _fields_ = [
                ("virtual_size", ctypes.c_uint64),
                ("resident_size", ctypes.c_uint64),
                ("resident_size_max", ctypes.c_uint64),
                ("user_time", ctypes.c_int32 * 2),
                ("system_time", ctypes.c_int32 * 2),
                ("policy", ctypes.c_int32),
                ("suspend_count", ctypes.c_int32),
            ]

        system = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        system.mach_task_self.argtypes = []
        system.mach_task_self.restype = ctypes.c_uint32
        system.task_info.argtypes = [
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        system.task_info.restype = ctypes.c_int32
        info = MachTaskBasicInfo()
        count = ctypes.c_uint32(ctypes.sizeof(info) // ctypes.sizeof(ctypes.c_int32))
        result = system.task_info(
            system.mach_task_self(), 20, ctypes.byref(info), ctypes.byref(count)
        )
        if result:
            raise OSError(f"Mach self task_info failed: {result}")
        return info.resident_size
    raise NotImplementedError(f"current self RSS unsupported on {sys.platform}")


def validate_selection(status, response, before, after, candidate):
    reason = REFUSALS.get(candidate)
    if reason is not None:
        if status != 422 or response.get("detail") != reason:
            raise AssertionError(
                f"expected exact refusal {reason}, received {status}: {response}"
            )
        if any(
            after[key] != before[key] for key in ("selection", "generation", "source")
        ):
            raise AssertionError("refusal changed primary, generation or source")
        return "refused"
    if status >= 400:
        raise AssertionError(
            f"known/streaming candidate was refused: {status}: {response}"
        )
    if (
        after["selection"]["instrument_id"] != candidate
        or after["source"]["id"] != "live"
    ):
        raise AssertionError("silent selection/source substitution")
    return "accepted"


def population_snapshot(fixture):
    status = fixture.status(include_stages=False)
    return {
        "scope": "current owners; raw retired/writer/counters are cumulative fixture totals, not interval-local peaks",
        **{
            key: status[key]
            for key in ("counters", "raw", "analytical", "writer", "resources")
        },
    }


def ownership_snapshot(fixture):
    status = fixture.status(include_stages=False)
    return {
        key: status[key]
        for key in (
            "session_count",
            "physical_key_count",
            "socket_count",
            "leases",
            "orphan_owners",
            "writer_threads",
        )
    }


async def release_owner(fixture, request, frame, receipt):
    """Snapshot live highwaters first; cleanup/RSS errors never erase an attempt."""
    receipt["cleanup_errors"] = []
    safe = True
    try:
        receipt["before_retirement"] = population_snapshot(fixture)
    except Exception as exc:
        receipt["cleanup_errors"].append(f"snapshot: {type(exc).__name__}: {exc}")
    if frame is not None:
        try:
            await request("DELETE", f"/api/v1/sessions/{frame['session_id']}")
        except Exception as exc:
            safe = False
            receipt["cleanup_errors"].append(f"DELETE: {type(exc).__name__}: {exc}")
    try:
        receipt["postcleanup_ownership"] = status = ownership_snapshot(fixture)
        if (
            status["session_count"]
            or status["physical_key_count"]
            or status["socket_count"]
            or status["leases"]
            or status["orphan_owners"]
            or any(row["alive"] for row in status["writer_threads"])
        ):
            safe = False
            receipt["cleanup_errors"].append("ownership or writer remained")
    except Exception as exc:
        safe = False
        receipt["cleanup_errors"].append(f"ownership: {type(exc).__name__}: {exc}")
    try:
        receipt["rss_current_bytes"] = current_rss_bytes()
        receipt["rss_current_state"] = "observed"
    except NotImplementedError as exc:
        receipt["rss_current_bytes"] = None
        receipt["rss_current_state"] = str(exc)
    except Exception as exc:
        receipt["cleanup_errors"].append(f"RSS: {type(exc).__name__}: {exc}")
    return safe


def finish_report(report):
    for row in report["bins"]:
        cuts = row["cuts"]
        row["sample_count"] = len(cuts)
        for lane in ("book", "trades"):
            row[lane] = bool(cuts) and all(cut[lane] for cut in cuts)
        row["joint"] = row["book"] and row["trades"]
        if not cuts:
            row["reason"] = "not_sampled"
    for recovery in report["recoveries"]:
        elapsed = recovery["recovered_after_seconds"]
        if elapsed is None or not 0 <= elapsed <= 30:
            report["failures"].append(
                f"recovery within 30s not proven: {recovery['instrument_id']} "
                f"after {recovery['restored_elapsed']:.3f}s"
                + (
                    "; interrupted by next same-instrument fault"
                    if recovery["invalidated_mono_ns"] is not None
                    else ""
                )
            )
    for lane in ("book", "trades", "joint"):
        count = sum(row[lane] for row in report["bins"])
        report[lane + "_coverage"] = {
            "eligible_seconds": count,
            "scheduled_seconds": len(report["bins"]),
            "fraction": count / len(report["bins"]),
        }
    full_minutes = len(report["bins"]) // 60
    matched = sum(
        all(row["joint"] for row in report["bins"][start : start + 60])
        for start in range(0, full_minutes * 60, 60)
    )
    report["matched_1m"] = {
        "eligible": matched,
        "expected_complete_intervals": full_minutes,
        "fraction": matched / full_minutes if full_minutes else None,
        "partial_tail_seconds": len(report["bins"]) % 60,
        "definition": "selection-relative half-open full 60s windows with eligible retained polls in every one-second bin; not full tick completeness or continuous eligibility; no claim from a partial window",
    }
    for name in ("primary", "candidate", "restore"):
        phases = [cycle["phases"][name] for cycle in report["cycles"]]
        counts = Counter(phase["state"] for phase in phases)
        distribution = Distribution()
        for phase in phases:
            if phase["state"] == "succeeded":
                distribution.add(phase["first_valid_book_ms"])
        qualifying = [
            phase
            for cycle, phase in zip(report["cycles"], phases)
            if name == "primary" or cycle["requested"] not in REFUSALS
        ]
        report[name + "_selection_to_crc_poll_upper_bound"] = {
            "scheduled": len(phases),
            "attempted": len(phases) - counts["not_reached"],
            **{
                state: counts[state]
                for state in (
                    "succeeded",
                    "timed_out",
                    "refused",
                    "failed",
                    "not_reached",
                    "pending",
                )
            },
            "qualifying_scheduled": len(qualifying),
            "qualifying_deadline_met": sum(
                phase["state"] == "succeeded" and phase["first_valid_book_ms"] <= 10000
                for phase in qualifying
            ),
            "all_qualifying_within_deadline": all(
                phase["state"] == "succeeded" and phase["first_valid_book_ms"] <= 10000
                for phase in qualifying
            ),
            "successful_only_ms": distribution.report(),
        }
    report["attempts"] = {
        "scheduled": 20,
        "attempted": sum(cycle["attempted"] for cycle in report["cycles"]),
        "not_reached": sum(not cycle["attempted"] for cycle in report["cycles"]),
        "succeeded": sum(
            cycle["outcome"] in {"accepted", "refused"} for cycle in report["cycles"]
        ),
    }
    report["passed_software_exercise"] = (
        not report["failures"]
        and report["attempts"]["succeeded"] == 20
        and all(
            report[name + "_selection_to_crc_poll_upper_bound"][
                "all_qualifying_within_deadline"
            ]
            for name in ("primary", "candidate", "restore")
        )
    )
    report["source_sha256"] = sha256(Path(__file__).read_bytes()).hexdigest()


async def exercise_measurement(fixture, client, report):
    coverage_deadline = None

    async def request(method, path, body=None):
        timeout = (
            20
            if coverage_deadline is None
            else min(20, max(0, coverage_deadline - time.monotonic()))
        )
        response = await asyncio.wait_for(
            client.request(method, path, json=body), timeout
        )
        if response.status_code >= 400:
            raise RuntimeError(
                f"{method} {path}: {response.status_code}: {response.text}"
            )
        return response.json()

    def action(frame):
        return {"session_id": frame["session_id"], "generation": frame["generation"]}

    async def create():
        return await request(
            "POST",
            "/api/v1/sessions",
            {"mode": "live", "source_id": "live", "instrument_id": PRIMARY},
        )

    async def first_book(current, instrument, phase):
        async with asyncio.timeout(max(0, 10 - (time.monotonic() - phase["started"]))):
            while True:
                current = await request(
                    "GET", f"/api/v1/sessions/{current['session_id']}"
                )
                book = current.get("book")
                if (
                    current["selection"]["instrument_id"] == instrument
                    and current["source"]["id"] == "live"
                    and book
                    and book["instrument_id"] == instrument
                    and book["quality"]["integrity"] == "valid"
                    and book["quality"]["source_mode"] == "ws_delta"
                    and book["bids"]
                    and book["asks"]
                ):
                    phase.update(
                        state="succeeded",
                        first_valid_book_ms=(time.monotonic() - phase["started"])
                        * 1000,
                    )
                    return current
                await asyncio.sleep(0.025)

    started = time.monotonic()
    report["registry_clock_id"] = fixture.registry.clock_id
    coverage_deadline = started + COVERAGE_SECONDS
    frame = None
    capture = None
    safe = False
    coverage = report["coverage_population"] = {}
    schedule = {
        8: "hold_book",
        16: "recover",
        22: "checksum",
        24: "recover",
        28: "disconnect",
        30: "recover",
        34: "peer_failure",
        40: "recover",
        60: "drop",
        63: "recover",
    }
    peer_ready = False

    async def observe():
        nonlocal peer_ready
        # No owner exists yet: this is a real pending observation, not an
        # unsampled bin or invented channel health. Admission responses can be
        # slow; once an owner exists, observe it even before create returns.
        session_id = (
            frame["session_id"]
            if frame is not None
            else next(iter(fixture.runtime.sessions), None)
        )
        if session_id is None:
            pending = {
                "state": "pending",
                "eligible": False,
                "last_observed_mono_ns": None,
                "clock_id": None,
                "age_ns": None,
                "reasons": ["session_admission_pending"],
            }
            return [
                {
                    "instrument_id": PRIMARY,
                    "role": "primary",
                    "book": dict(pending),
                    "trades": dict(pending),
                }
            ]
        observed = await request("GET", f"/api/v1/sessions/{session_id}")
        rows = observed.get("market_readiness", [])
        peer = next((row for row in rows if row["instrument_id"] == PEER), None)
        elapsed = time.monotonic() - started
        if (
            elapsed < 34
            and peer
            and peer["book"]["eligible"]
            and peer["trades"]["eligible"]
        ):
            peer_ready = True
        if 34 <= elapsed < 40 and peer and not peer["book"]["eligible"]:
            report["peer_transition_observed"] = True
        return rows

    sampler = asyncio.create_task(sample_coverage(report, started, observe))
    try:
        # Give the sampler its initial pre-admission observation.
        await asyncio.sleep(0)
        frame = await create()
        report["independent_candles"] = await request(
            "POST",
            "/api/v1/candles",
            {**action(frame), "interval": "1m", "limit": 20, "source": "venue_ohlcv"},
        )
        if not report["independent_candles"].get("candles"):
            raise AssertionError("independent authored candles unavailable")
        frame = await request(
            "POST",
            "/api/v1/comparisons",
            {
                **action(frame),
                "instrument_id": PEER,
                "enabled": True,
                "scope": "market",
            },
        )
        recording = await request("POST", "/api/v1/recordings/start", action(frame))
        capture = recording["recording_id"]
        capture_started = time.monotonic()
        for index in range(COVERAGE_SECONDS):
            scheduled_at = started + index
            await asyncio.sleep(max(0, scheduled_at - time.monotonic()))
            deadline = scheduled_at + 1
            if index in schedule:
                if time.monotonic() >= deadline:
                    report["failures"].append(f"missed scheduled fault second {index}")
                if schedule[index] == "peer_failure" and not peer_ready:
                    raise AssertionError(
                        "both peer channels must qualify before isolated failure"
                    )
                if schedule[index] != "recover":
                    # Fence before awaiting HTTP: the independent sampler must
                    # not credit a pending recovery during the next intervention.
                    invalidate_recoveries(
                        report,
                        PEER if schedule[index] == "peer_failure" else PRIMARY,
                        time.monotonic_ns(),
                    )
                result = await request(
                    "POST", "/__pr10/fault", {"kind": schedule[index]}
                )
                if schedule[index] == "recover":
                    restored = result["fault"]
                    instruments = sorted(
                        {item[0] for item in restored["restored_channels"]}
                    )
                    for instrument in instruments:
                        report["recoveries"].append(
                            {
                                "instrument_id": instrument,
                                "restored_mono_ns": restored["restored_mono_ns"],
                                "restored_elapsed": (
                                    int(restored["restored_mono_ns"]) / 1e9 - started
                                ),
                                "clock_id": fixture.registry.clock_id,
                                "affected_channels": [
                                    channel
                                    for owner, channel in restored["restored_channels"]
                                    if owner == instrument
                                ],
                                "recovered_after_seconds": None,
                                "invalidated_mono_ns": None,
                            }
                        )
            await asyncio.sleep(max(0, deadline - time.monotonic()))
            if index == 7:
                coverage["nominal_before_faults"] = population_snapshot(fixture)
            if index == 15:
                report["candles_while_book_stale"] = await request(
                    "POST",
                    "/api/v1/candles",
                    {
                        **action(frame),
                        "interval": "1m",
                        "limit": 20,
                        "source": "venue_ohlcv",
                    },
                )
                if not report["candles_while_book_stale"].get("candles"):
                    raise AssertionError("independent candles unavailable during hold")
            if index == 55:
                coverage["fault_rich_before_clean_finalization"] = population_snapshot(
                    fixture
                )
                seal_start = time.monotonic()
                await request(
                    "POST", "/api/v1/recordings/stop", {**action(frame), "id": capture}
                )
                sealed_at = time.monotonic()
                coverage["after_clean_finalization"] = population_snapshot(fixture)
                recorder = fixture.recorders[capture]
                # Sealing is part of the measured workload; full offline replay
                # and restore happen after ingress stops, not between 1s cuts.
                report["recordings"].append(
                    {
                        "id": capture,
                        "stop_seal_seconds": sealed_at - seal_start,
                        "recording_real_seconds": seal_start - capture_started,
                        "writer_released": not recorder._thread.is_alive(),
                    }
                )
                recording = await request(
                    "POST", "/api/v1/recordings/start", action(frame)
                )
                capture = recording["recording_id"]
        await sampler
        for index, row in enumerate(report["bins"]):
            cuts = row["cuts"]
            if not cuts:
                report["failures"].append(
                    f"unobserved scheduled coverage second {index}"
                )
            if index in {15, 23, 29} and (not cuts or any(cut["book"] for cut in cuts)):
                report["failures"].append(
                    f"gap withholding not proven at second {index}"
                )
            if index == 36 and (not cuts or not all(cut["book"] for cut in cuts)):
                report["failures"].append(
                    f"primary continuity not proven at second {index}"
                )
        if not report.get("peer_transition_observed"):
            raise AssertionError("peer failure transition not observed")
    except Exception as exc:
        report["failures"].append(f"coverage/capture: {type(exc).__name__}: {exc}")
    finally:
        if not sampler.done():
            sampler.cancel()
        try:
            await sampler
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            report["failures"].append(f"coverage sampler: {type(exc).__name__}: {exc}")
        coverage["observed_wall_seconds"] = time.monotonic() - started
        coverage_deadline = None
        safe = await release_owner(fixture, request, frame, coverage)
        report["failures"].extend(
            "coverage cleanup: " + error for error in coverage["cleanup_errors"]
        )
    if not safe:
        return
    if capture is not None:
        listing = await request("GET", "/api/v1/recordings")
        report["recording_listing"] = listing
        lost = next(row for row in listing["recordings"] if row["id"] == capture)
        report["interrupted_capture"] = lost
        if lost["status"] != "incomplete" or lost.get("source_id"):
            report["failures"].append(
                "lost capture incorrectly admitted to normal replay"
            )
    for receipt in report["recordings"]:
        try:
            recorder = fixture.recorders[receipt["id"]]
            verify_started = time.monotonic()
            receipt.update(await asyncio.to_thread(readback, recorder.path))
            receipt["replay_verify_seconds"] = time.monotonic() - verify_started
            receipt["capture_envelope_bytes"] = sum(
                path.stat().st_size
                for path in recorder.root.rglob("*")
                if path.is_file()
            )
            receipt["disk_bytes_per_hour_at_this_authored_load"] = (
                receipt["capture_envelope_bytes"]
                * 3600
                / receipt["recording_real_seconds"]
            )
            restore = fixture.state / "restore"
            await asyncio.to_thread(shutil.copytree, recorder.root, restore)
            restored = await asyncio.to_thread(readback, restore / recorder.path.name)
            receipt["restore"] = restored
            if not receipt["complete"] or not restored["complete"]:
                raise AssertionError("clean capture or restore is incomplete")
            if restored["raw"]["state_hash"] != receipt["raw"]["state_hash"]:
                raise AssertionError("restore parity failed")
        except Exception as exc:
            receipt["error"] = f"{type(exc).__name__}: {exc}"
            report["failures"].append(f"offline readback: {receipt['error']}")
    await fixture.fault("recover")
    for cycle in report["cycles"]:
        candidate = cycle["requested"]
        current = None
        active_phase = cycle["phases"]["primary"]
        cycle.update(attempted=True, outcome="pending")
        try:
            async with asyncio.timeout(20):
                active_phase.update(state="pending", started=time.monotonic())
                current = await create()
                current = await first_book(current, PRIMARY, active_phase)
                if len(fixture.registry._entries) != 2:
                    raise AssertionError(
                        "primary-only selection did not own exactly two keys"
                    )
                before = current
                active_phase = cycle["phases"]["candidate"]
                active_phase.update(state="pending", started=time.monotonic())
                response = await asyncio.wait_for(
                    client.post(
                        "/api/v1/subscriptions",
                        json={**action(current), "instrument_id": candidate},
                    ),
                    20,
                )
                body = response.json()
                active_phase["http_status"] = response.status_code
                if response.status_code >= 400:
                    active_phase["state"] = "refused"
                    cycle["refusal"] = body
                after = (
                    body
                    if response.status_code < 400
                    else await request(
                        "GET", f"/api/v1/sessions/{current['session_id']}"
                    )
                )
                cycle["status"] = response.status_code
                outcome = validate_selection(
                    response.status_code, body, before, after, candidate
                )
                current = after
                if outcome == "accepted":
                    current = await first_book(current, candidate, active_phase)
                    active_phase = cycle["phases"]["restore"]
                    active_phase.update(state="pending", started=time.monotonic())
                    current = await request(
                        "POST",
                        "/api/v1/subscriptions",
                        {**action(current), "instrument_id": PRIMARY},
                    )
                    current = await first_book(current, PRIMARY, active_phase)
                else:
                    active_phase["state"] = "refused"
                    cycle["refusal"] = body
                interval = await request(
                    "POST",
                    "/api/v1/candles",
                    {
                        **action(current),
                        "interval": "3m",
                        "limit": 20,
                        "source": "venue_ohlcv",
                    },
                )
                if interval.get("history", {}).get(
                    "state"
                ) != "unsupported" or interval.get("candles"):
                    raise AssertionError("unsupported interval was substituted")
                cycle["outcome"] = outcome
        except BaseException as exc:
            if active_phase["state"] == "pending":
                active_phase["state"] = (
                    "timed_out"
                    if isinstance(exc, (TimeoutError, asyncio.CancelledError))
                    else "failed"
                )
            cycle.update(
                outcome="timed_out"
                if isinstance(exc, (TimeoutError, asyncio.CancelledError))
                else "failed",
                error=f"{type(exc).__name__}: {exc}",
            )
            report["failures"].append(f"cycle {cycle['index']}: {cycle['error']}")
            if not isinstance(exc, Exception):
                raise
        finally:
            cycle["elapsed_seconds"] = (
                time.monotonic() - cycle["phases"]["primary"]["started"]
            )
            safe = await release_owner(fixture, request, current, cycle)
            report["failures"].extend(
                f"cycle {cycle['index']} cleanup: {error}"
                for error in cycle["cleanup_errors"]
            )
        if not safe:
            break


async def measure(fixture, app):
    """70 scheduled coverage seconds plus separately bounded lifecycle attempts."""
    import httpx

    report = measurement_report()
    started = time.monotonic()
    try:
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8019"
            ) as client:
                try:
                    await exercise_measurement(fixture, client, report)
                except BaseException as exc:
                    report["failures"].append(
                        f"measurement: {type(exc).__name__}: {exc}"
                    )
                    raise
                finally:
                    report["measurement_real_seconds"] = time.monotonic() - started
                    try:
                        report["before_runtime_close"] = population_snapshot(fixture)
                    except Exception as exc:
                        report["failures"].append(
                            f"pre-close snapshot: {type(exc).__name__}: {exc}"
                        )
    except BaseException as exc:
        report["failures"].append(f"exercise/lifespan: {type(exc).__name__}: {exc}")
        if not isinstance(exc, Exception):
            raise
    finally:
        report["actual_real_seconds_including_cleanup"] = time.monotonic() - started
        try:
            report["status"] = fixture.status()
            if any(thread["alive"] for thread in report["status"]["writer_threads"]):
                report["failures"].append("writer thread remained after cleanup")
            if any(values["omitted"] for values in report["status"]["stages"].values()):
                report["failures"].append("stage population exceeded retention bound")
        except Exception as exc:
            report["failures"].append(f"final status: {type(exc).__name__}: {exc}")
        finish_report(report)
        (fixture.state / "measurement.json").write_text(
            json.dumps(report, indent=2, allow_nan=False) + "\n"
        )
    return report


async def run(args, state):
    fixture = ControlledFixture(state)
    app = fixture.app(args.port or 8019)
    if args.measure:
        report = await measure(fixture, app)
        print(json.dumps(report, indent=2, allow_nan=False))
        return 0 if report["passed_software_exercise"] else 1
    import uvicorn

    await uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=args.port,
            workers=1,
            ws_max_size=4096,
            ws_max_queue=16,
            limit_concurrency=128,
            timeout_keep_alive=5,
        )
    ).serve()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--port", type=int)
    parser.add_argument("--measure", action="store_true")
    args = parser.parse_args(argv)
    if not args.measure and args.port is None:
        parser.error("--port is required unless --measure is used")
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("port must be 1..65535")
    if not args.measure and not (ROOT / "frontend" / "dist" / "index.html").is_file():
        parser.error("real frontend/dist bundle must already be built")
    os.umask(0o077)
    try:
        state = private_state(args.state_dir)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    deny_network()
    return asyncio.run(run(args, state))


if __name__ == "__main__":
    raise SystemExit(main())
