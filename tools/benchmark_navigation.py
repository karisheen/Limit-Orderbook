"""Fresh-process offline TestClient navigation; no network, providers or recordings.

Run with the installed environment: python -m tools.benchmark_navigation
Short profile: --seconds 10 --cuts 300 100. Optional --observers runs a SECOND
fresh process with on_batch instrumentation, never instrumenting the primary.
Request times include the in-process HTTP/DTO path, not transport or paint.
Evidence collection is outside request timing; GC stays enabled, no warmup.
"""

import argparse
from contextlib import ExitStack
from functools import wraps
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import resource
import subprocess
import sys
import time


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def fingerprint(value):
    return sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def measured(call, enabled=True):
    if not enabled:
        return call(), None
    wall, cpu = time.perf_counter_ns(), time.process_time_ns()
    result = call()
    return result, {
        "wall_ms": (time.perf_counter_ns() - wall) / 1e6,
        "cpu_ms": (time.process_time_ns() - cpu) / 1e6,
    }


def instrument(stack, classes, totals):
    for cls in classes:
        original = cls.on_batch

        @wraps(original)
        def timed(self, *args, _original=original, **kwargs):
            wall, cpu = time.perf_counter_ns(), time.thread_time_ns()
            try:
                return _original(self, *args, **kwargs)
            finally:
                row = totals.setdefault(self.observer_id, [0, 0, 0])
                row[0] += 1
                row[1] += time.perf_counter_ns() - wall
                row[2] += time.thread_time_ns() - cpu

        cls.on_batch = timed
        stack.callback(setattr, cls, "on_batch", original)


def worker(args):
    import asyncio

    from fastapi.testclient import TestClient

    from src.workstation.api import create_app
    from src.workstation.demo_memory import MemoryReplaySource
    from src.workstation.ownership import join_owned
    from src.workstation import runtime as rt
    from src.workstation.wire import dumps

    class ShortRuntime(rt.TerminalRuntime):
        # Only the optional short profile replaces source preparation. All
        # session, observer, reconstruction and request paths remain production.
        async def _load_sources(self):
            try:
                self.demo = await join_owned(
                    asyncio.create_task(
                        asyncio.to_thread(
                            MemoryReplaySource.demo, duration_seconds=args.seconds
                        )
                    )
                )
                old = self.demo_id
                self.demo_id = self.demo.descriptor.source_id
                source = self.sources.pop(old)
                source.update(
                    id=self.demo_id,
                    status="ready",
                    duration_ns=str(self.demo.duration_ns),
                    label=f"Synthetic {args.seconds}s / {len(self.demo.descriptor.streams)} streams (memory, not recording)",
                )
                self.sources[self.demo_id] = source
                self.source_instruments[self.demo_id] = self.source_instruments.pop(old)
            finally:
                self.demo_ready.set()

    attribution = args.worker == "observers"
    classes = (
        rt.VisualHistory,
        rt.AdmittedTradeHistory,
        rt.PositioningHistory,
        rt.ContextEngine,
        rt.AlertEngine,
        rt.PaperEngine,
    )
    totals, operations = {}, []
    with ExitStack() as stack:
        if attribution:
            instrument(stack, classes, totals)
        runtime = (rt.TerminalRuntime if args.seconds == 180 else ShortRuntime)(
            enable_live=False, captures=(), max_sessions=1, orphan_seconds=3600
        )
        # Explicit fresh paths override environment-provided private repositories.
        app = create_app(
            runtime,
            intelligence_root=runtime.state_dir / "intelligence",
            frontend_dist=runtime.state_dir / "frontend",
        )
        client = TestClient(app, base_url="http://127.0.0.1")

        def start():
            stack.enter_context(client)
            client.portal.call(runtime.demo_ready.wait)
            if runtime.demo_task is not None:

                async def loaded():
                    await runtime.demo_task

                client.portal.call(loaded)

        _, startup = measured(start, not attribution)
        source = runtime.demo
        require(source is not None, "synthetic source failed to load")
        require(
            not runtime.enable_live and runtime.registry is None, "live source enabled"
        )
        require(
            runtime.sources[runtime.demo_id]["status"] == "ready", "source not ready"
        )
        require(
            source.descriptor.source_id == runtime.demo_id, "source identity mismatch"
        )
        require(
            source.descriptor.synthetic and not source.descriptor.recording,
            "source is not an offline demo",
        )
        require(source.duration_ns == args.seconds * 1_000_000_000, "duration mismatch")
        high, low = args.cuts
        require(
            0 < low < high and high + 2 <= source.total_deliveries, "cuts exceed source"
        )
        if args.seconds == 180:
            require(source.total_deliveries == 6970, "default demo workload changed")

        def selected(symbol):
            matches = [
                spec.instrument
                for spec in source.descriptor.streams
                if spec.key.channel == "book"
                and spec.instrument.venue == "coinbase"
                and spec.instrument.native_symbol == symbol
            ]
            require(len(matches) == 1, "expected unique Coinbase " + symbol)
            return str(matches[0].instrument_id)

        btc, eth = selected("BTC-USD"), selected("ETH-USD")
        source_evidence = {
            "status": dict(runtime.sources[runtime.demo_id]),
            "total_deliveries": source.total_deliveries,
            "descriptor_lexical_sha256": sha256(
                dumps(source.descriptor, canonical=False)
            ).hexdigest(),
        }
        frame = None
        session = None
        repeated = None

        def snapshot(body, instrument_id, target, generation):
            require(body["session_id"] == session.id, "session identity changed")
            require(body["generation"] == str(generation), "generation mismatch")
            require(
                body["status"] == body["replay"]["status"] == "paused",
                "session not paused",
            )
            require(body["error"] is None and not session.closed, "unhealthy owner")
            require(
                body["source"] == source_evidence["status"], "source status changed"
            )
            require(
                body["selection"]["instrument_id"] == instrument_id,
                "selection mismatch",
            )
            require(
                body["book"]["instrument_id"] == instrument_id, "book identity mismatch"
            )
            require(
                body["analytics"]["instrument_id"] == instrument_id,
                "analytics identity mismatch",
            )
            cursor = body["replay"]["cursor"]
            delivery = int(cursor["delivery_index"])
            require(
                delivery == target and 0 < delivery <= source.total_deliveries,
                "cursor mismatch",
            )
            last = source.batches[delivery - 1].events[-1]
            require(
                cursor
                == {
                    "delivery_index": str(delivery),
                    "ordinal": str(last.ingest_ordinal),
                    "event_index": str(last.event_index),
                },
                "cursor transaction identity mismatch",
            )
            require(
                body["replay"]["total_deliveries"] == str(source.total_deliveries),
                "source length mismatch",
            )

            def owned_evidence():
                session.replay.require_healthy()
                require(session.paper._run is None, "unexpected active paper run")
                require(
                    session.instrument_id == instrument_id
                    and session.source_id == runtime.demo_id,
                    "owner identity mismatch",
                )
                require(
                    rt.dto(session.replay.cursor) == cursor, "owner cursor mismatch"
                )
                require(
                    tuple(type(o) for o in session.replay.observers) == classes,
                    "observer group changed",
                )
                require(
                    session.visuals.engine is session.engine,
                    "VisualHistory does not own analytics",
                )
                books = session.replay.books()
                book = next(book for book in books if book.key == session.key)
                analytics = session.engine.snapshot(
                    instrument_id, session.replay.clock.reading, key=session.key
                )
                return {
                    "book_lexical_sha256": sha256(
                        dumps(book, canonical=False)
                    ).hexdigest(),
                    "books_lexical_sha256": sha256(
                        dumps(books, canonical=False)
                    ).hexdigest(),
                    "analytics_lexical_sha256": sha256(
                        dumps(
                            analytics,
                            canonical=False,
                            decimal_policy=rt.DERIVED_DECIMAL_POLICY,
                        )
                    ).hexdigest(),
                }

            async def evidence():
                async with session.lock:
                    return await session.work(owned_evidence)

            return {
                "selection": body["selection"],
                "cursor": cursor,
                "status": body["status"],
                "health": body["health"],
                "market_readiness": body["market_readiness"],
                "book_dto_sha256": fingerprint(body["book"]),
                "analytics_dto_sha256": fingerprint(body["analytics"]),
                **client.portal.call(evidence),
            }

        try:
            schedule = [
                (
                    "create_btc",
                    "/api/v1/sessions",
                    {
                        "mode": "demo",
                        "source_id": runtime.demo_id,
                        "instrument_id": btc,
                    },
                    btc,
                    None,
                ),
                (
                    "seek_high",
                    "/api/v1/replay",
                    {"action": "seek", "delivery_index": str(high)},
                    btc,
                    high,
                ),
                (
                    "seek_low",
                    "/api/v1/replay",
                    {"action": "seek", "delivery_index": str(low)},
                    btc,
                    low,
                ),
                (
                    "return_high",
                    "/api/v1/replay",
                    {"action": "seek", "delivery_index": str(high)},
                    btc,
                    high,
                ),
                (
                    "select_eth",
                    "/api/v1/subscriptions",
                    {"instrument_id": eth},
                    eth,
                    high,
                ),
                (
                    "select_btc",
                    "/api/v1/subscriptions",
                    {"instrument_id": btc},
                    btc,
                    high,
                ),
                (
                    "adjacent_seek",
                    "/api/v1/replay",
                    {"action": "seek", "delivery_index": str(high + 1)},
                    btc,
                    high + 1,
                ),
                (
                    "step",
                    "/api/v1/replay",
                    {"action": "step", "count": 1},
                    btc,
                    high + 2,
                ),
            ]
            for name, path, payload, identity, target in schedule:
                generation = (
                    1 if frame is None else int(frame["generation"]) + (name != "step")
                )
                if frame is not None:
                    payload = {
                        **payload,
                        "session_id": frame["session_id"],
                        "generation": frame["generation"],
                    }
                totals.clear()
                response, timing = measured(
                    lambda: client.post(path, json=payload), not attribution
                )
                require(
                    response.status_code == (201 if name == "create_btc" else 200),
                    f"{name}: HTTP {response.status_code}: {response.text}",
                )
                frame = response.json()
                if session is None:
                    session = runtime.sessions[frame["session_id"]]
                    target = session.replay.cursor.delivery_index
                proof = snapshot(frame, identity, target, generation)
                if name == "seek_high":
                    repeated = proof
                if name in ("return_high", "select_btc"):
                    require(proof == repeated, name + " changed same-cut evidence")
                row = {
                    "operation": name,
                    "http_status": response.status_code,
                    "evidence": proof,
                }
                if attribution:
                    row["on_batch"] = {
                        cls.observer_id: {
                            "calls": totals.get(cls.observer_id, [0, 0, 0])[0],
                            "wall_ms": totals.get(cls.observer_id, [0, 0, 0])[1] / 1e6,
                            "thread_cpu_ms": totals.get(cls.observer_id, [0, 0, 0])[2]
                            / 1e6,
                        }
                        for cls in classes
                    }
                else:
                    row.update(timing)
                operations.append(row)
        finally:
            if session is not None:
                response, teardown = measured(
                    lambda: client.delete("/api/v1/sessions/" + session.id),
                    not attribution,
                )
                require(
                    response.status_code == 200 and response.json() == {"closed": True},
                    "session deletion failed",
                )
                require(
                    session.closed and not runtime.sessions, "session owner not retired"
                )
        _, shutdown = measured(stack.close, not attribution)
        require(
            runtime.closed and not runtime.state_dir.exists(),
            "runtime state not cleaned up",
        )

    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {
        "mode": "observer_attribution" if attribution else "primary",
        "python": platform.python_version(),
        "platform": platform.platform(),
        "hash_seed": os.environ.get("PYTHONHASHSEED"),
        "source": source_evidence,
        "source_startup": startup,
        "observers": [
            {"id": cls.observer_id, "version": cls.version} for cls in classes
        ],
        "operations": operations,
        "session_teardown": {"closed": True, "http_status": 200, **(teardown or {})},
        "runtime_shutdown": {
            "closed": True,
            "temporary_state_removed": True,
            **(shutdown or {}),
        },
        "max_rss_bytes": rss if sys.platform == "darwin" else rss * 1024,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=180)
    parser.add_argument(
        "--cuts", type=int, nargs=2, default=(5000, 1200), metavar=("HIGH", "LOW")
    )
    parser.add_argument(
        "--observers",
        action="store_true",
        help="separate fresh-process callback attribution",
    )
    parser.add_argument(
        "--worker", choices=("primary", "observers"), help=argparse.SUPPRESS
    )
    args = parser.parse_args()
    if not 2 <= args.seconds <= 180 or not 0 < args.cuts[1] < args.cuts[0]:
        parser.error(
            "require 2 <= seconds <= 180 and 0 < LOW < HIGH; HIGH+2 must fit the source"
        )
    if args.worker:
        print(json.dumps(worker(args), indent=2, sort_keys=True))
        return
    command = [
        sys.executable,
        "-m",
        "tools.benchmark_navigation",
        "--seconds",
        str(args.seconds),
        "--cuts",
        *map(str, args.cuts),
    ]
    env = {**os.environ, "PYTHONHASHSEED": "1", "PYTHONDONTWRITEBYTECODE": "1"}

    def child(mode):
        result = subprocess.run(
            [*command, "--worker", mode],
            cwd=Path(__file__).resolve().parents[1],
            env=env,
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        )
        return json.loads(result.stdout)

    primary = child("primary")
    report = {
        "schema": "benchmark_navigation/1",
        "seconds": args.seconds,
        "cuts": list(args.cuts),
        "method": "Fresh interpreter per pass; uninstrumented individual TestClient request wall/process CPU; no warmup; GC enabled. Source startup includes app lifespan and source-ready wait, excludes imports/runtime construction. Evidence is outside timing. RSS is process lifetime peak, not OS-cold evidence; no network/paint claim.",
        "fingerprints": "SHA256 of sorted compact JSON DTOs plus noncanonical wire books/analytics retaining Decimal spelling. Session IDs and generations are verified, then excluded; frame IDs and telemetry are omitted, never hashed. Equality is bounded same-path evidence, not an independent correctness oracle.",
        "primary": primary,
    }
    if args.observers:
        attribution = child("observers")
        require(
            attribution["source"] == primary["source"], "attribution source differs"
        )
        require(
            [(r["operation"], r["evidence"]) for r in attribution["operations"]]
            == [(r["operation"], r["evidence"]) for r in primary["operations"]],
            "instrumentation changed navigation evidence",
        )
        report["observer_attribution"] = {
            "method": "Separate pass, no request timings. Inclusive on_batch wall/thread CPU totals and counts only; excludes reset/restore, DTO, reduction and dispatch. VisualHistory includes analytics; instrumentation overhead is not subtracted.",
            **attribution,
        }
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
