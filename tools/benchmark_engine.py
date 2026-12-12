"""Bounded, synthetic-only real-disk engine experiment; no capacity claim."""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from dataclasses import asdict
import hashlib
from itertools import groupby, islice
import json
import os
from pathlib import Path
import platform
import sys
import time
import tracemalloc
from types import MappingProxyType

# Select the engine before importing the recording benchmark's local helpers.
from src.workstation import demo, wire
from src.workstation.demo_memory import MemoryReplaySource
from src.workstation.events import Control, Gap, RawFrame
from src.workstation.recording import (
    RecordedBatch,
    RecorderLimits,
    RecordingReader,
    _size,
)
from src.workstation.replay import ReplaySession, ReplaySourceDescriptor

from tools.benchmark_recording import (
    Digest,
    MeasuredRecorder,
    Metrics,
    file_hash,
)
from tools.engine_workloads import NAMES, workload

SAMPLE_CAPACITY = 2000
MAX_ITEMS = 100_000
MAX_INPUT_BYTES = 128 * 1024**2
MAX_CHECKPOINTS = 100_000
MAX_LOAD_SECONDS = 180


def require(condition, message):
    if not condition:
        raise ValueError(message)


def snapshot(session):
    session.require_healthy()
    return {
        "cursor": asdict(session.cursor),
        "book_sha256": session.book_hash,
        "projection_sha256": session.state_hash,
        "clock_sha256": session.clock.state_hash,
    }


def boundary(batch):
    """First forcing event in callback order; cadence loses overlapping triggers."""
    for event in batch.events:
        if isinstance(event.payload, Gap):
            return "gap"
        if isinstance(event.payload, Control) and event.payload.kind in (
            "source_change",
            "reset",
            "disconnect",
        ):
            return event.payload.kind
    return None


def source_change(batch):
    return any(
        isinstance(event.payload, Control) and event.payload.kind == "source_change"
        for event in batch.events
    )


def admit(value):
    require(
        isinstance(value.items, tuple) and 0 < len(value.items) <= MAX_ITEMS,
        "workload exceeds finite item bound",
    )
    require(type(value.rate) is int and value.rate >= 0, "invalid workload rate")
    raw, normalized, ordered, metadata = Digest(), Digest(), Digest(), Digest()
    metadata.add(
        (
            value.streams,
            value.session_id,
            value.clock_id,
            value.config,
            value.provenance,
            value.rate,
        )
    )
    resident = sys.getsizeof(value.items) + _size(value.streams)
    batches, frames, positions = [], {}, {}
    pending = None
    event_count = 0
    for item in value.items:
        resident += _size(item)
        require(resident <= MAX_INPUT_BYTES, "workload exceeds resident input bound")
        if isinstance(item, RawFrame):
            require(pending is None, "raw input is not immediately before its callback")
            key = (str(item.stream_id), item.ingest_ordinal)
            require(key not in frames, "duplicate raw identity")
            frames[key] = item
            pending = item
            raw.add(item)
            ordered.add(("raw", item))
        else:
            require(
                isinstance(item, RecordedBatch) and item.events,
                "invalid normalized workload item",
            )
            require(item.delivery_index == len(batches) + 1, "noncontiguous workload")
            if pending is not None:
                require(
                    all(event.raw_ref == pending.ref() for event in item.events),
                    "raw input does not match following callback",
                )
                pending = None
            for event in item.events:
                key = (event.ingest_ordinal, event.event_index)
                require(key not in positions, "duplicate event position")
                positions[key] = item.delivery_index
            event_count += len(item.events)
            require(event_count <= MAX_ITEMS, "workload exceeds event bound")
            batches.append(item)
            normalized.add((item.delivery_index, item.events))
            ordered.add(("normalized", item.delivery_index, item.events))
    require(pending is None and batches, "unmatched raw or empty workload")
    require(
        not value.rate or (len(batches) - 1) / value.rate <= MAX_LOAD_SECONDS,
        "scheduled workload exceeds deadline",
    )
    resident += _size(tuple(batches)) + sys.getsizeof(frames) + sys.getsizeof(positions)
    require(resident <= MAX_INPUT_BYTES, "workload and oracle index exceed input bound")
    source = MemoryReplaySource(
        ReplaySourceDescriptor(
            value.session_id,
            value.streams,
            value.config,
            synthetic=True,
            provenance=value.provenance,
        ),
        tuple(batches),
        MappingProxyType(frames),
        MappingProxyType(positions),
        0,
    )
    return source, {
        "raw": raw.report(),
        "normalized": normalized.report(),
        "ordered_items": ordered.report(),
        "metadata": metadata.report(),
        "raw_count": raw.count,
        "batch_count": normalized.count,
        "event_count": event_count,
        "accounted_input_bytes": resident,
    }


def linear_oracle(source, interval, cuts):
    """No disk/checkpoint restore: regenerate from the exact admitted callbacks.

    Uses production reduction/wire semantics, not an independent implementation.
    Keep record hashes, never copies of every full projection/auxiliary state.
    """
    checkpoints, reasons, states = {}, {}, {}
    session = ReplaySession(source)

    def save(position, reason):
        records = session.projection.checkpoints()
        if not records:
            return
        reasons.setdefault(position, reason)
        auxiliary = session.projection.checkpoint_state()
        for checkpoint in records:
            key = (position, str(checkpoint.stream_id))
            if key not in checkpoints:
                require(
                    len(checkpoints) < MAX_CHECKPOINTS,
                    "oracle checkpoint bound exceeded",
                )
                digest = Digest()
                digest.add((position, checkpoint, auxiliary))
                checkpoints[key] = digest.report()["sha256"]

    try:
        states[0] = snapshot(session)
        for batch in source.batches:
            if source_change(batch):
                save(batch.delivery_index - 1, "before_source_change")
            delivered = session.step()
            require(delivered == (batch,), "linear oracle changed normalized input")
            reason = boundary(batch)
            if reason or batch.delivery_index % interval == 0:
                save(batch.delivery_index, reason or "cadence")
            if batch.delivery_index in cuts:
                states[batch.delivery_index] = snapshot(session)
        save(source.total_deliveries, "finalize")
        require(not session.step(), "linear oracle has unexpected suffix")
    finally:
        session.close()
    return states, checkpoints, reasons


def record(value, root, proof, revision, report):
    metrics = Metrics(SAMPLE_CAPACITY)
    started = time.perf_counter()
    recorder = MeasuredRecorder(
        root / "store",
        session_id=value.session_id,
        clock_id=value.clock_id,
        streams=value.streams,
        config=value.config,
        code_revision=revision,
        provenance=value.provenance,
        license="synthetic-only; no provider data",
        limits=RecorderLimits(),
        metrics=metrics,
    )
    report["recorder_setup_seconds"] = time.perf_counter() - started
    offered_raw = offered_batches = offered_events = 0
    producer_start = time.perf_counter()
    failure = None
    try:
        for item in value.items:
            # Raw and its callback share the next normalized delivery's deadline.
            due = (
                producer_start + offered_batches / value.rate
                if value.rate
                else producer_start
            )
            require(
                time.perf_counter() - producer_start <= MAX_LOAD_SECONDS,
                "producer deadline exceeded",
            )
            if value.rate:
                delay = due - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                metrics.add(
                    "schedule_lateness", max(0, int((time.perf_counter() - due) * 1e9))
                )
            if isinstance(item, RawFrame):
                metrics.call("producer_append_raw_inclusive", recorder.append_raw, item)
                offered_raw += 1
            else:
                metrics.call(
                    "producer_append_events_inclusive",
                    recorder.append_events,
                    item.events,
                )
                offered_batches += 1
                offered_events += len(item.events)
    except Exception as exc:
        failure = exc
        recorder.mark_incomplete("benchmark_producer_failure")
    finally:
        report["producer_seconds"] = time.perf_counter() - producer_start
        finalize_start = time.perf_counter()
        manifest = asyncio.run(recorder.finalize())
        report["finalize_drain_and_seal_seconds"] = time.perf_counter() - finalize_start
        report["writer_stages"] = metrics.report()
        report["health"] = {
            **asdict(recorder.health),
            "terminal_failure": recorder.health.terminal_failure,
        }
        report["worker_thread_cpu_seconds"] = (
            recorder.worker_cpu_ns / 1e9 if recorder.worker_cpu_ns is not None else None
        )
        report["worker_thread_wall_seconds"] = (
            recorder.worker_wall_ns / 1e9
            if recorder.worker_wall_ns is not None
            else None
        )
        report["offers"] = {
            "raw": offered_raw,
            "batches": offered_batches,
            "events": offered_events,
        }
        report["manifest"] = {
            "schema_version": manifest.schema_version,
            "wire_schema_version": manifest.wire_schema_version,
            "complete": manifest.complete,
            "incomplete_reasons": manifest.incomplete_reasons,
            "raw_count": manifest.raw_count,
            "batch_count": manifest.batch_count,
            "event_count": manifest.event_count,
            "checkpoint_count": manifest.checkpoint_count,
            "limits": asdict(manifest.limits),
        }
    if failure is not None:
        raise failure
    require(
        manifest.complete and not recorder.health.terminal_failure,
        "capture is incomplete",
    )
    require(
        (manifest.raw_count, manifest.batch_count, manifest.event_count)
        == (proof["raw_count"], proof["batch_count"], proof["event_count"]),
        "recorded counts differ from admitted input",
    )
    require(manifest.checkpoint_count <= MAX_CHECKPOINTS, "checkpoint bound exceeded")
    return recorder.path


def _hash_delivery(delivered, position, digest):
    require(
        len(delivered) == 1 and delivered[0].delivery_index == position,
        "replay changed delivery boundaries or ended early",
    )
    batch = delivered[0]
    digest.add((batch.delivery_index, batch.events))


def replay_steps(reader, mode, total, expected, *, recording_start=None):
    metrics = Metrics(SAMPLE_CAPACITY)
    delivered_digest = Digest()
    session = ReplaySession(reader, mode=mode, checkpoint_policy="reject")
    try:
        start = time.perf_counter()
        for position in range(1, total + 1):
            step_start = time.perf_counter_ns()
            delivered = session.step()
            step_ns = time.perf_counter_ns() - step_start
            # An early EOF is a failure, not a latency sample.
            if delivered:
                metrics.add("step_inclusive", step_ns)
            # Stream lexical evidence outside the measured production step:
            # no observer, second reader, or retained full replay output.
            _hash_delivery(delivered, position, delivered_digest)
        loop_end = time.perf_counter()
        result = {
            "step_loop_seconds": loop_end - start,
            "step_loop_scope": "real steps plus between-step metrics, boundary checks and lexical hashing; excludes EOF probe and snapshot",
            "stages": metrics.report(),
            "deliveries": delivered_digest.count,
            "delivered_normalized": delivered_digest.report(),
        }
        if recording_start is not None:
            result["recording_through_step_loop_seconds"] = loop_end - recording_start
        require(not session.step(), "replay has unexpected suffix")
        require(
            session.cursor.delivery_index == total,
            "replay did not consume the entire workload",
        )
        require(
            result["delivered_normalized"] == expected,
            "replay delivered lexical events differ from admitted input",
        )
        result["state"] = snapshot(session)
        return result
    finally:
        session.close()


def seek_sequence(reader, total, middle, mode, expected):
    session = ReplaySession(reader, mode=mode, checkpoint_policy="reject")
    results = []
    try:
        for target in (total, 0, middle):
            start = time.perf_counter()
            session.seek_delivery(target)
            elapsed = time.perf_counter() - start
            results.append(
                {
                    "operation": "seek",
                    "target": target,
                    "seconds": elapsed,
                    "checkpoint_status": session.checkpoint_status,
                    "state": snapshot(session),
                }
            )
        delivered_digest = Digest()
        start = time.perf_counter()
        for position in range(middle + 1, total + 1):
            _hash_delivery(session.step(), position, delivered_digest)
        elapsed = time.perf_counter() - start
        require(not session.step(), "seek continuation has unexpected suffix")
        require(
            session.cursor.delivery_index == total,
            "seek continuation did not consume the entire workload",
        )
        delivered_normalized = delivered_digest.report()
        require(
            delivered_normalized == expected,
            "seek continuation delivered lexical events differ from admitted suffix",
        )
        results.append(
            {
                "operation": "continue_to_end",
                "target": total,
                "seconds": elapsed,
                "seconds_scope": "real steps plus between-step boundary checks and lexical hashing; excludes EOF probe and snapshot",
                "deliveries": delivered_digest.count,
                "delivered_normalized": delivered_normalized,
                "state": snapshot(session),
            }
        )
        start = time.perf_counter()
        session.seek_delivery(total)
        elapsed = time.perf_counter() - start
        results.append(
            {
                "operation": "seek",
                "target": total,
                "seconds": elapsed,
                "checkpoint_status": session.checkpoint_status,
                "state": snapshot(session),
            }
        )
        for result in results:
            result["mode"] = mode
        return results
    finally:
        session.close()


def evidence_and_checkpoint_proof(reader, expected, reasons):
    """Hash each logical record once; reuse checkpoint bytes for oracle proof."""
    raw, batches, checkpoints = Digest(), Digest(), Digest()
    low = high = frontier = second = None
    count_in_second = peak = payload_bytes = 0
    for frame in reader.iter_raw():
        raw.add(frame)
        payload_bytes += len(frame.payload)
        stamp = frame.receive_mono_ns
        low = stamp if low is None else min(low, stamp)
        high = stamp if high is None else max(high, stamp)
        frontier = stamp if frontier is None else max(frontier, stamp)
        bucket = frontier // 1_000_000_000
        if bucket != second:
            peak = max(peak, count_in_second)
            second, count_in_second = bucket, 0
        count_in_second += 1
    for batch in reader.iter_batches():
        batches.add((batch.delivery_index, batch.events))
    logical = Counter()
    actual_hashes = {}
    aux_reason = {}
    for position, records in groupby(
        reader.iter_checkpoints(), key=lambda record: record.delivery_index
    ):
        require(position in reasons, "unexpected checkpoint position")
        reason = reasons[position]
        for record in records:
            key = (position, str(record.checkpoint.stream_id))
            encoded = wire.dumps(
                (position, record.checkpoint, record.observer_state), canonical=False
            )
            # Identical length framing to benchmark_recording.Digest.add, shared
            # between aggregate evidence and the per-record oracle comparison.
            prefix = len(encoded).to_bytes(8, "big")
            checkpoints.digest.update(prefix)
            checkpoints.digest.update(encoded)
            checkpoints.count += 1
            checkpoints.bytes += len(encoded)
            digest = hashlib.sha256(prefix)
            digest.update(encoded)
            record_sha = digest.hexdigest()
            require(
                key in expected and record_sha == expected[key],
                "regenerated checkpoint or auxiliary mismatch",
            )
            require(key not in actual_hashes, "duplicate logical checkpoint")
            actual_hashes[key] = record_sha
            logical[reason] += 1
            state_sha = hashlib.sha256(record.observer_state).hexdigest()
            previous = aux_reason.get(state_sha)
            if previous is None or position < previous[0]:
                aux_reason[state_sha] = (position, reason)
    require(actual_hashes == expected, "missing regenerated checkpoints")
    require(
        sum(logical.values()) == reader.manifest.checkpoint_count,
        "logical checkpoint count mismatch",
    )
    declared, physical, auxiliary = Counter(), Counter(), Counter()
    for file in reader.manifest.files:
        declared[file.kind] += file.size_bytes
        if file.kind == "checkpoint":
            require(
                file.first_delivery in reasons,
                "checkpoint file lacks trigger attribution",
            )
            physical[reasons[file.first_delivery]] += file.size_bytes
        elif file.kind == "checkpoint_aux":
            # Content-addressed aux filenames are the production state SHA,
            # not the SHA of the gzip container declared in the manifest.
            name = Path(file.path).name
            require(
                name.startswith("aux-") and name.endswith(".json.gz"),
                "unknown auxiliary file identity",
            )
            state_sha = name[4:-8]
            require(state_sha in aux_reason, "unattributed auxiliary file")
            auxiliary[aux_reason[state_sha][1]] += file.size_bytes
    canonical = Digest()
    for key in sorted(actual_hashes, key=lambda key: (-key[0], key[1])):
        canonical.add((key, actual_hashes[key]))
    span = (high - low) / 1e9 if low is not None else 0
    evidence = {
        "raw": raw.report(),
        "normalized": batches.report(),
        "checkpoints": checkpoints.report(),
        "raw_receive": {
            "span_seconds": span,
            "payload_bytes": payload_bytes,
            "average_frames_per_second": raw.count / span if span else None,
            "peak_frames_per_receive_highwater_aligned_second": max(
                peak, count_in_second
            ),
        },
    }
    accounting = {
        "logical_count_by_reason": dict(sorted(logical.items())),
        "checkpoint_file_bytes_by_reason": dict(sorted(physical.items())),
        "auxiliary_file_bytes_by_reason": dict(sorted(auxiliary.items())),
        "declared_bytes_by_kind": dict(sorted(declared.items())),
        "declared_total_bytes": sum(declared.values()),
        "regenerated_record_hashes": canonical.report(),
        "exact_including_auxiliary": actual_hashes == expected,
        "attribution": "first effective trigger at overlapping delivery; checkpoint file first_delivery; auxiliary earliest referencing delivery",
    }
    return evidence, accounting


def memory_pass(path, expected):
    require(not tracemalloc.is_tracing(), "tracing already active")
    tracemalloc.start()
    try:
        with RecordingReader(path, verify=True) as reader:
            verified_current, verified_peak = tracemalloc.get_traced_memory()
            session = ReplaySession(reader, checkpoint_policy="reject")
            try:
                while session.step():
                    pass
                require(
                    snapshot(session) == expected,
                    "memory replay differs from timed replay",
                )
                current, peak = tracemalloc.get_traced_memory()
            finally:
                session.close()
            return {
                "verification_retained_bytes_before_reader_close": verified_current,
                "verification_peak_bytes": verified_peak,
                "replay_retained_bytes_before_session_and_reader_close": current,
                "verification_and_replay_peak_bytes": peak,
                "scope": "separate warm-process verified-reader normalized replay; Python allocations only, excludes preexisting input/native Arrow allocations",
                "timings_claimed": False,
            }
    finally:
        tracemalloc.stop()


def _create_output_root(path):
    # Resolve only the parent: resolving the leaf would follow a final symlink.
    # Resolve symlink parents before interpreting any following ".." component.
    expanded = path.expanduser()
    root = expanded.parent.resolve(strict=True) / expanded.name
    root.mkdir(mode=0o700, parents=False, exist_ok=False)
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workload", required=True, choices=NAMES)
    parser.add_argument(
        "--output-root",
        required=True,
        type=Path,
        help="fresh nonexistent private directory for store and report.json",
    )
    parser.add_argument(
        "--memory", action="store_true", help="separate untimed tracemalloc pass"
    )
    args = parser.parse_args()
    args.output_root = _create_output_root(args.output_root)
    report = {
        "schema": "engine-benchmark-v1",
        "status": "failed",
        "workload": args.workload,
        "labels": {
            "input": "finite deterministic synthetic; no provider inputs",
            "measurement": "single instrumented real-disk run; not a capacity or latency guarantee",
            "timers": "nested inclusive stages; never sum stage distributions",
            "reader": "verification enabled before all timed replay/seek; shared verified-reader warm caches",
            "oracle": "linear admitted input, no restore; shared production reducer and lexical wire encoding, not an independent wire implementation",
        },
        "environment": {
            "python": sys.version,
            "platform": platform.platform(),
            "logical_cpus": os.cpu_count(),
        },
        "bounds": {
            "items": MAX_ITEMS,
            "events": MAX_ITEMS,
            "input_bytes": MAX_INPUT_BYTES,
            "checkpoints": MAX_CHECKPOINTS,
            "producer_seconds": MAX_LOAD_SECONDS,
            "samples_per_stage": SAMPLE_CAPACITY,
        },
    }
    try:
        require(not tracemalloc.is_tracing(), "timing under tracing is forbidden")
        selected = Path(demo.__file__).resolve()
        require(
            selected.is_relative_to((Path.cwd() / "src").resolve()),
            "engine imports did not select cwd/src",
        )
        report["engine_revision"] = demo.source_tree_revision()
        report["engine_source"] = str(selected.parent)
        report["harness_sha256"] = file_hash(__file__)
        tool_root = Path(__file__).resolve().parent
        for field, helper, filename in (
            ("benchmark_recording_sha256", file_hash, "benchmark_recording.py"),
            ("input_generator_sha256", workload, "engine_workloads.py"),
        ):
            loaded = Path(helper.__code__.co_filename).resolve()
            sibling = (tool_root / filename).resolve()
            report[field] = file_hash(loaded)
            require(
                loaded == sibling or report[field] == file_hash(sibling),
                f"loaded {filename} is neither the sibling tool nor byte-identical",
            )
        start = time.perf_counter()
        value = workload(args.workload)
        source, proof = admit(value)
        report["input_setup_seconds"] = time.perf_counter() - start
        report["input_proof"] = proof
        report["provenance"] = value.provenance
        report["scheduled_normalized_deliveries_per_second"] = value.rate
        total = proof["batch_count"]
        middle = (total - 1) // 2
        if args.workload == "startup":
            require(
                total == 168 and middle == 83,
                "startup control no longer has required cuts",
            )
        report["cut_sequence"] = [total, 0, middle, "continue_to_end", total]
        # Admit the exact suffix once, outside the recording/replay wall and all
        # seek timers; both continuation modes compare against this evidence.
        suffix_digest = Digest()
        for batch in islice(source.batches, middle, None):
            suffix_digest.add((batch.delivery_index, batch.events))
        proof["continuation_normalized"] = suffix_digest.report()
        wall_start = time.perf_counter()
        report["recording"] = {}
        path = record(
            value,
            args.output_root,
            proof,
            report["engine_revision"],
            report["recording"],
        )
        report["capture_path"] = str(path)
        # Open separately so verify alone excludes reader setup and evidence hashing.
        open_start = time.perf_counter()
        with RecordingReader(path, verify=False) as reader:
            report["reader_open_seconds"] = time.perf_counter() - open_start
            start = time.perf_counter()
            reader.verify()
            report["verification_alone_seconds"] = time.perf_counter() - start
            report["normalized_replay"] = replay_steps(
                reader,
                "normalized",
                total,
                proof["normalized"],
                recording_start=wall_start,
            )
            report["recording_through_first_normalized_replay_seconds"] = report[
                "normalized_replay"
            ]["recording_through_step_loop_seconds"]
            report["first_normalized_wall_scope"] = (
                "direct elapsed recorder setup, scheduled producer, drain/seal, reader open, verification and first normalized step loop including between-step lexical checks; stops before EOF probe, snapshot hashing, raw replay and extra seeks"
            )
            report["raw_replay"] = replay_steps(
                reader, "raw", total, proof["normalized"]
            )
            report["strict_seek"] = [
                result
                for mode in ("normalized", "raw")
                for result in seek_sequence(
                    reader, total, middle, mode, proof["continuation_normalized"]
                )
            ]
            report["recording_through_verified_replay_seconds"] = (
                time.perf_counter() - wall_start
            )
            report["total_wall_scope"] = (
                "recorder setup, scheduled producer, drain/seal, reader open, verification, normalized/raw steps and seek continuations with delivered lexical checks, strict seek sequence and state snapshots; excludes input generation, admitted suffix hashing, oracle, persisted evidence hashing and tracing"
            )
            states, checkpoints, reasons = linear_oracle(
                source,
                reader.manifest.limits.checkpoint_interval_batches,
                {0, middle, total},
            )
            require(
                report["normalized_replay"]["state"] == states[total],
                "disk normalized replay differs from linear input",
            )
            require(
                report["raw_replay"]["state"] == states[total],
                "disk raw replay differs from linear input",
            )
            for result in report["strict_seek"]:
                require(
                    result["state"] == states[result["target"]],
                    "seek/continuation differs from linear prefix",
                )
                if (
                    result["operation"] == "seek"
                    and result["target"]
                    and any(position <= result["target"] for position in reasons)
                ):
                    require(
                        result["checkpoint_status"] == "restored",
                        "strict seek did not use an available checkpoint",
                    )
                result["exact_vs_linear"] = True
            report["linear_prefix_states"] = states
            report["evidence"], report["checkpoint_accounting"] = (
                evidence_and_checkpoint_proof(reader, checkpoints, reasons)
            )
            require(
                report["evidence"]["raw"] == proof["raw"], "raw lexical input mismatch"
            )
            require(
                report["evidence"]["normalized"] == proof["normalized"],
                "normalized lexical input mismatch",
            )
        if args.memory:
            report["memory"] = memory_pass(path, states[total])
        report["exact"] = {
            "raw_input": True,
            "normalized_input": True,
            "raw_normalized_linear_book_projection_clock": True,
            "regenerated_checkpoints_and_auxiliary": True,
            "every_requested_cut_and_continuation": True,
        }
        report["status"] = "completed"
    except Exception as exc:
        report["error"] = {"type": type(exc).__name__, "message": str(exc)}
    with open(
        args.output_root / "report.json",
        "x",
        encoding="utf-8",
        opener=lambda path, flags: os.open(path, flags, 0o600),
    ) as handle:
        json.dump(report, handle, indent=2, sort_keys=True, allow_nan=False)
        handle.write("\n")
    return 0 if report["status"] == "completed" else 1


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
