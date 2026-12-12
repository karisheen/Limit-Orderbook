"""Bounded deterministic replay profile over the 2s in-memory synthetic demo.

Wall stages are uninstrumented perf_counter_ns medians of warm samples after one
discarded warmup. The projection.state_hash allocation peak is a separate
tracemalloc pass. Equality and hash checks run outside every timed region and
reuse digests produced by measured stages instead of recomputing them.
"""

import argparse
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import json
import platform
import statistics
import sys
import time
import tracemalloc

from src.workstation.analytics import AnalyticsEngine
from src.workstation.book import ReducerState
from src.workstation.demo_memory import MemoryReplaySource
from src.workstation.events import EventEnvelope
from src.workstation.ingestion import decode_frame
from src.workstation.projection import adapter_for_stream
from src.workstation.replay import ReplaySession
from src.workstation.runtime import dto
from src.workstation.wire import dumps, loads

DURATION_SECONDS = 2


@contextmanager
def stage(stages, name):
    start = time.perf_counter_ns()
    yield
    stages[name] = time.perf_counter_ns() - start


def frame_json(value):
    # Starlette JSONResponse.render / WebSocket.send_json encoder settings.
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


def encode_deliveries(delivered):
    return [dumps(batch.events, canonical=False) for batch in delivered]


def evidence(session, engine, delivered, payloads, state_hash):
    digest = sha256()
    for batch, payload in zip(delivered, payloads, strict=True):
        digest.update(batch.delivery_index.to_bytes(8, "big"))
        digest.update(len(payload).to_bytes(8, "big") + payload)
    return {
        "deliveries": len(delivered),
        "events": sum(len(batch.events) for batch in delivered),
        "delivery_noncanonical_sha256": digest.hexdigest(),
        "book_sha256": session.book_hash,
        "projection_state_sha256": state_hash,
        "clock_sha256": session.clock.state_hash,
        "analytics_checkpoint_sha256": sha256(engine.checkpoint()).hexdigest(),
    }


def sample():
    stages = {}
    with stage(stages, "source_ingestion"):
        source = MemoryReplaySource.demo(duration_seconds=DURATION_SECONDS)
    streams = source.descriptor.streams
    specs = {spec.stream_id: spec for spec in streams}
    adapters = {stream: adapter_for_stream(spec) for stream, spec in specs.items()}
    book_spec = next(spec for spec in streams if spec.key.channel == "book")
    decoded = []
    with stage(stages, "pure_decode_all_raw_frames"):
        for batch in source.batches:
            first = batch.events[0]
            frame = source.raw_frame(first.stream_id, first.ingest_ordinal)
            if frame is not None:
                spec = specs[first.stream_id]
                events = decode_frame(
                    adapters[first.stream_id],
                    spec.instrument,
                    spec.key,
                    frame,
                    first.segment_id,
                    first.source_mode,
                )
                decoded.append((len(batch.events), len(events)))

    with ExitStack() as stack:

        def replay(mode):
            engine = AnalyticsEngine(streams)
            session = ReplaySession(source, mode=mode, observers=(engine,))
            stack.callback(session.close)
            with stage(stages, mode + "_projection_with_analytics"):
                delivered = session.step(source.total_deliveries)
            return session, engine, delivered

        raw_session, raw_engine, raw_delivered = replay("raw")
        session, engine, delivered = replay("normalized")
        projection = session.projection
        reducers = [reducer for _, reducer in sorted(projection.reducers.items())]

        with stage(stages, "analytics_snapshot"):
            snap = engine.snapshot(
                book_spec.instrument.instrument_id,
                session.clock.reading,
                key=book_spec.key,
            )
        with stage(stages, "runtime_dto"):
            presented = dto(snap)
        with stage(stages, "frame_json_encode"):
            body = frame_json(presented)
        with stage(stages, "wire_encode_deliveries"):
            payloads = encode_deliveries(delivered)
        with stage(stages, "wire_decode_deliveries"):
            restored = [
                loads(payload, tuple[EventEnvelope, ...]) for payload in payloads
            ]
        with stage(stages, "projection_state_hash"):
            state_hash = projection.state_hash
        with stage(stages, "reducer_checkpoint_encode"):
            checkpoints = [reducer.checkpoint() for reducer in reducers]
        with stage(stages, "reducer_state_decode"):
            [loads(item.reducer_state, ReducerState) for item in checkpoints]

        tracemalloc.start()
        try:
            base = tracemalloc.get_traced_memory()[0]
            traced_hash = projection.state_hash
            allocation = tracemalloc.get_traced_memory()[1] - base
        finally:
            tracemalloc.stop()

        # Checks: outside every timed region above.
        if traced_hash != state_hash:
            raise AssertionError("projection.state_hash is not stable")
        if any(recorded != fresh for recorded, fresh in decoded):
            raise AssertionError("pure decode transaction length differs from source")
        if any(
            dumps(value, canonical=False) != payload
            for value, payload in zip(restored, payloads, strict=True)
        ):
            raise AssertionError("wire round trip is not byte exact")
        proof = evidence(session, engine, delivered, payloads, state_hash)
        raw_proof = evidence(
            raw_session,
            raw_engine,
            raw_delivered,
            encode_deliveries(raw_delivered),
            raw_session.projection.state_hash,
        )
        if raw_proof != proof:
            raise AssertionError(f"raw/normalized divergence: {raw_proof} != {proof}")

    workload = {
        "source": "MemoryReplaySource.demo",
        "duration_seconds": DURATION_SECONDS,
        "config": dict(source.descriptor.config),
        "streams": len(streams),
        "total_deliveries": source.total_deliveries,
        "raw_frames": len(source.raw_frames),
        "raw_payload_bytes": sum(
            len(frame.payload) for frame in source.raw_frames.values()
        ),
        "decoded_raw_transactions": len(decoded),
        "reducers": len(reducers),
        "snapshot_stream": str(book_spec.stream_id),
        "snapshot_frame_json_bytes": len(body),
        "snapshot_frame_json_sha256": sha256(body).hexdigest(),
        "wire_delivery_payload_bytes": sum(map(len, payloads)),
    }
    return stages, allocation, {"workload": workload, "replay": proof}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--samples", type=int, default=5, choices=range(1, 21), metavar="1..20"
    )
    args = parser.parse_args()
    _, _, expected = sample()
    timings, allocations = {}, []
    for _ in range(args.samples):
        stages, allocation, proof = sample()
        if proof != expected:
            raise AssertionError("nondeterministic workload or replay evidence")
        allocations.append(allocation)
        for name, ns in stages.items():
            timings.setdefault(name, []).append(ns)
    wall_ms = {
        name: {
            "median": statistics.median(values) / 1e6,
            "min": min(values) / 1e6,
            "max": max(values) / 1e6,
        }
        for name, values in timings.items()
    }
    report = {
        "schema": "benchmark_replay/1",
        "python": sys.version,
        "machine": platform.machine(),
        "samples": args.samples,
        "method": "perf_counter_ns wall per stage, untraced, GC enabled, after one discarded warmup",
        "evidence": expected,
        "wall_ms": wall_ms,
        "projection_state_hash_tracemalloc_peak_temporary_bytes": {
            "method": "separate tracemalloc pass; Python allocations only; not wall time",
            "median": statistics.median(allocations),
            "max": max(allocations),
        },
    }
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
