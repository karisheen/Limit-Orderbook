#!/usr/bin/env python3
"""Qualify native history against an explicit verified, external PR3 capture.

Requires a disposable offline loopback server already serving that capture.
Creates only owned paused replay sessions and a new mode-0600 external report.
No live source, runtime DTO encoder, producer recipe, or browser state is used.
Run pr3_validate_population.py separately for the full financial reconciliation.
"""

from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal, localcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pr3_validate_population import (
    Checks,
    Client,
    COINBASE,
    HYPERLIQUID,
    HYPERLIQUID_COLLATERAL,
    Oracle,
    RecordingReader,
    REPOSITORY,
    check_book,
    check_market,
    prefixes,
)
from src.workstation.events import (
    AssetContext,
    BookUpdate,
    ChecksumInfo,
    Control,
    EventEnvelope,
    Gap,
    LevelChange,
    RawRef,
    ReferencePrice,
    SequenceInfo,
    SubscriptionKey,
    Trade,
)

MAX_DELIVERY = 10**18
# Explicit native schema, including field order for the documented repr byte cap.
# No dataclass reflection or runtime.dto: omitted/new fields fail comparison.
FIELDS = {
    EventEnvelope: "session_id segment_id stream_id key instrument_metadata_version "
    "connection_id connection_epoch clock_id ingest_ordinal receive_wall_ns "
    "receive_mono_ns payload event_index exchange_event_wall_ns exchange_time_kind "
    "process_start_mono_ns process_end_mono_ns publish_mono_ns source_mode sequence "
    "checksum raw_ref schema_version",
    SubscriptionKey: "venue api_family instrument_id channel depth aggregation",
    SequenceInfo: "scope first last previous",
    ChecksumInfo: "algorithm supplied calculated scope result",
    RawRef: "file_id frame_ordinal payload_sha256",
    LevelChange: "side price quantity quantity_semantics exchange_event_wall_ns",
    BookUpdate: "kind changes subscribed_depth reset_reason",
    Trade: "trade_id dedup_key price quantity quantity_unit taker_side "
    "side_provenance is_subscription_history",
    ReferencePrice: "kind price currency interval_ns",
    AssetContext: "mark oracle funding_rate funding_interval_ns open_interest open_interest_unit",
    Control: "kind reason_code detail",
    Gap: "reason_code first_missing_ordinal last_missing_ordinal continuity_lost "
    "capture_lost affected_streams",
}
FIELDS = {kind: names.split() for kind, names in FIELDS.items()}


def native(value):
    """Independently map the declared envelope schema to exact JSON primitives."""
    if value is None or type(value) is bool:
        return value
    if isinstance(value, str):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("nonfinite stored decimal")
        rendered = format(value, "f")
        return (
            "0"
            if value == 0
            else (rendered.rstrip("0").rstrip(".") if "." in rendered else rendered)
        )
    if isinstance(value, tuple):
        return [native(item) for item in value]
    names = FIELDS.get(type(value))
    if names is None:
        raise TypeError(f"undeclared native history schema: {type(value).__name__}")
    return {name: native(getattr(value, name)) for name in names}


class ExactChecks(Checks):
    """Retain every field mismatch, including bool/int and null/string confusion."""

    def equal(self, label, actual, expected):
        self.count += 1
        if type(actual) is type(expected):
            if isinstance(expected, dict):
                if actual.keys() != expected.keys():
                    self.failures.append(
                        {
                            "check": label + ".keys",
                            "actual": list(actual),
                            "expected": list(expected),
                            "extra_fields": {
                                key: actual[key]
                                for key in actual.keys() - expected.keys()
                            },
                            "missing_fields": {
                                key: expected[key]
                                for key in expected.keys() - actual.keys()
                            },
                        }
                    )
                for key in expected:
                    if key in actual:
                        self.equal(f"{label}.{key}", actual[key], expected[key])
                return
            if isinstance(expected, (list, tuple)):
                self.equal(label + ".length", len(actual), len(expected))
                for index, (left, right) in enumerate(zip(actual, expected)):
                    self.equal(f"{label}[{index}]", left, right)
                if len(actual) != len(expected):
                    offset = min(len(actual), len(expected))
                    self.failures.append(
                        {
                            "check": label + ".unmatched_suffix",
                            "actual": actual[offset:],
                            "expected": expected[offset:],
                        }
                    )
                return
            if actual == expected:
                return
        self.failures.append(
            {
                "check": label,
                "actual": actual,
                "expected": expected,
                "actual_type": type(actual).__name__,
                "expected_type": type(expected).__name__,
            }
        )


def expected_history(batches, instrument, generation, cursor, start, end, limit):
    """Delivery traversal, instrument filtering, and inclusive bounds are independent."""
    lower = max(1, start)
    admitted_end = min(cursor, end)
    upper = min(admitted_end, lower + 9999)
    rows, size = [], 0
    truncated = upper < admitted_end
    for batch in batches:
        if not lower <= batch.delivery_index <= upper:
            continue
        for event in batch.events:
            if str(event.key.instrument_id) != instrument:
                continue
            encoded = native(event)
            event_size = len(repr(encoded))
            if len(rows) == limit or size + event_size > 4 * 1024 * 1024:
                return {
                    "generation": generation,
                    "cursor": str(cursor),
                    "events": rows,
                    "truncated": True,
                }
            rows.append(encoded)
            size += event_size
    return {
        "generation": generation,
        "cursor": str(cursor),
        "events": rows,
        "truncated": truncated,
    }


def history_cases(batches, instrument, cut):
    suffix = max(1, cut - 7)
    cases = [
        ("ordered-prefix", 0, cut, 1000),
        ("future-end-clamped", 0, MAX_DELIVERY, 1000),
        ("suffix", suffix, cut, 1000),
        ("limited-suffix", suffix, cut, 1),
        ("limited-range", max(1, cut - 5), max(0, cut - 1), 2),
        ("entirely-future", cut + 1, MAX_DELIVERY, 1000),
        ("inverted", max(1, cut), max(0, cut - 1), 1000),
    ]
    matching = [
        (
            batch.delivery_index,
            sum(str(event.key.instrument_id) == instrument for event in batch.events),
        )
        for batch in batches
        if batch.delivery_index <= cut
    ]
    multi = next(
        ((delivery, count) for delivery, count in reversed(matching) if count > 1), None
    )
    if multi:
        delivery, count = multi
        cases.extend(
            [
                ("multi-event-singleton", delivery, delivery, 1000),
                ("split-singleton", delivery, delivery, 1),
                ("exact-singleton-limit", delivery, delivery, min(count, 1000)),
            ]
        )
    other = next(
        (delivery for delivery, count in reversed(matching) if count == 0), None
    )
    if other is not None:
        cases.append(("other-instrument-singleton", other, other, 1000))
    return cases


def check_owner(checks, client, source, instrument, cut):
    frame = client.frame
    checks.equal("owner session", frame["session_id"], client.session)
    checks.equal("owner source", frame["source"], source)
    checks.equal("owner instrument", frame["selection"]["instrument_id"], instrument)
    checks.equal("owner paused", frame["status"], "paused")
    checks.equal(
        "owner delivery", frame["replay"]["cursor"]["delivery_index"], str(cut)
    )


def qualify(
    client, batches, manifest, source, identity, display_prefix, checks, report
):
    for instrument in (COINBASE, HYPERLIQUID):
        metadata = next(
            spec.instrument
            for spec in manifest.streams
            if str(spec.instrument.instrument_id) == instrument
            and spec.key.channel == "book"
        )
        units = {
            "base": str(metadata.base.asset_id),
            "quote": str(metadata.quote.asset_id),
            "settlement": None
            if metadata.settlement is None
            else str(metadata.settlement.asset_id),
        }
        checks.equal(
            instrument + " native units",
            units,
            {"base": "BTC", "quote": "USD", "settlement": None}
            if instrument == COINBASE
            else {"base": "BTC", "quote": "USDT", "settlement": HYPERLIQUID_COLLATERAL},
        )
        cuts = prefixes(batches, manifest.streams, instrument, display_prefix)
        selected = [
            event
            for batch in batches
            for event in batch.events
            if str(event.key.instrument_id) == instrument
        ]
        checks.true(
            instrument + " multi-event witness",
            any(
                sum(
                    str(event.key.instrument_id) == instrument for event in batch.events
                )
                > 1
                for batch in batches
            ),
        )
        checks.true(
            instrument + " nullable exchange clock witness",
            any(event.exchange_event_wall_ns is None for event in selected),
        )
        checks.true(
            instrument + " distinct receive/exchange clock witness",
            any(
                event.exchange_event_wall_ns is not None
                and event.exchange_event_wall_ns != event.receive_wall_ns
                for event in selected
            ),
        )
        initial = client.request(
            "POST",
            "/api/v1/sessions",
            {
                "mode": "replay",
                "source_id": source["id"],
                "instrument_id": instrument,
            },
        )
        client.session, client.frame = initial["session_id"], initial
        report["owned_sessions"].append(client.session)
        try:
            client.settled(initial)
            # Identity is verified before any seek or history qualification.
            admission = client.owned(
                "/api/v1/market-data", after_delivery="0", after_event=-1, limit=1
            )
            checks.equal(
                "verified source identity", admission["source_identity"], identity
            )
            if admission["source_identity"] != identity:
                raise ValueError("runtime selected a different verified recording")
            for index, cut in enumerate(cuts):
                before = len(checks.failures)
                frame = client.seek(cut)
                check_owner(checks, client, source, instrument, cut)
                generation = frame["generation"]
                oracle = Oracle(batches, manifest.streams, cut)
                page, trades = check_market(client, oracle, instrument, checks)
                checks.equal(
                    "cut recording identity", page["source_identity"], identity
                )
                usable = check_book(client, oracle, instrument, metadata, page, checks)
                case = {
                    "instrument_id": instrument,
                    "cut": str(cut),
                    "generation": generation,
                    "rewind": index > 0 and cut < cuts[index - 1],
                    "units": units,
                    "current_context": {
                        "book_eligible": usable,
                        "flow_prints": len(trades),
                        "clock": page["now"],
                        "book": frame["book"],
                        "analytics": frame["analytics"],
                    },
                    "history": [],
                }
                checks.cases.append(case)
                for name, start, end, limit in history_cases(batches, instrument, cut):
                    query = {
                        "session_id": client.session,
                        "generation": generation,
                        "start_delivery": start,
                        "end_delivery": end,
                        "limit": limit,
                    }
                    expected = expected_history(
                        batches, instrument, generation, cut, start, end, limit
                    )
                    actual = client.request(
                        "GET", "/api/v1/history?" + urlencode(query)
                    )
                    label = f"{instrument}/cut={cut}/case={index}/{name}"
                    count = len(checks.failures)
                    checks.equal(label, actual, expected)
                    case["history"].append(
                        {
                            "name": name,
                            "query": query,
                            "expected_events": len(expected["events"]),
                            "expected_truncated": expected["truncated"],
                            "response_sha256": sha256(
                                json.dumps(actual, sort_keys=True).encode()
                            ).hexdigest(),
                            "discrepancies": len(checks.failures) - count,
                        }
                    )
                # History is observation: it must not seek/admit or alter the selected view.
                after = client.request("GET", f"/api/v1/sessions/{client.session}")
                for name in (
                    "generation",
                    "selection",
                    "source",
                    "book",
                    "analytics",
                    "replay",
                ):
                    checks.equal(
                        f"{instrument}/cut={cut}/history preserves {name}",
                        after[name],
                        frame[name],
                    )
                case["discrepancies"] = len(checks.failures) - before
        finally:
            close_owned(client, checks, report)


def close_owned(client, checks, report):
    if client.session is None:
        return
    identifier = client.session
    try:
        result = client.close()
        checks.equal("owned session deletion", result, {"closed": True})
        report["cleanup"].append({"session_id": identifier, "response": result})
    except Exception as error:
        report["cleanup"].append({"session_id": identifier, "error": str(error)})
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--capture",
        type=Path,
        required=True,
        help="complete TEST ONLY capture outside repository",
    )
    parser.add_argument(
        "--base-url", required=True, help="explicit http://numeric-loopback:port"
    )
    parser.add_argument(
        "--offline-server",
        action="store_true",
        required=True,
        help="acknowledge disposable server started without --network",
    )
    parser.add_argument(
        "--source-label",
        help="exact unique runtime label; default: capture directory name",
    )
    parser.add_argument("--display-prefix", type=int, default=1672)
    parser.add_argument(
        "--report",
        type=Path,
        required=True,
        help="unused private JSON file outside repository/capture",
    )
    args = parser.parse_args()
    try:
        client = Client(args.base_url)
        capture = args.capture.expanduser().resolve(strict=True)
        if not capture.is_dir() or capture.is_relative_to(REPOSITORY):
            raise ValueError("--capture must be a directory outside the repository")
        output = args.report.expanduser()
        output = output.parent.resolve(strict=True) / output.name
        if output.is_relative_to(REPOSITORY) or output.is_relative_to(capture):
            raise ValueError("--report must be outside repository and capture")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(output, flags, 0o600)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    checks = ExactChecks()
    report = {
        "kind": "PR4 offline ordered history qualification",
        "status": "failed",
        "checker_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "owned_sessions": [],
        "cleanup": [],
        "limits": [
            "Synthetic offline evidence only; not live readiness, exchange completeness, performance or UI acceptance.",
            "RecordingReader verification/decoding and PR3 HTTP client are shared with native storage tooling.",
            "History schema mapping and type-strict ordered comparisons are independent of runtime.dto.",
            "Current book/flow context reuses PR3 Oracle/check_market/check_book; this is not independent financial requalification.",
            "Run pr3_validate_population.py separately for financial reconciliation; stored normalization is not independently re-decoded here.",
            "Prepared two-venue PR3 population and its single-clock context oracle are required; no ordinal-to-delivery assumption.",
            "Bounded history queries are not resumable pagination; split singletons remain explicitly incomplete.",
            "Scan/representation cap semantics are modeled; only actually encountered cuts are qualified.",
        ],
    }
    with os.fdopen(descriptor, "w", encoding="utf-8") as output_file:
        try:
            with localcontext() as context:
                context.prec = 80
                with RecordingReader(capture, verify=True) as reader:
                    manifest = reader.manifest
                    if not manifest.complete or "TEST ONLY" not in manifest.provenance:
                        raise ValueError(
                            "only complete explicitly TEST ONLY captures are accepted"
                        )
                    if not 1 <= manifest.batch_count <= 10000:
                        raise ValueError("capture must have 1..10000 verified batches")
                    batches = list(reader.iter_batches())
                    checks.equal(
                        "contiguous verified deliveries",
                        [int(batch.delivery_index) for batch in batches],
                        list(range(1, manifest.batch_count + 1)),
                    )
                    events = [event for batch in batches for event in batch.events]
                    checks.equal(
                        "manifest event count", len(events), manifest.event_count
                    )
                    if checks.failures:
                        raise ValueError("verified population ordering/count mismatch")
                    digest = sha256(
                        (capture / "manifest.json").read_bytes()
                    ).hexdigest()
                    identity = f"recording:{manifest.session_id}:{digest}"
                    report["population"] = {
                        "source_identity": identity,
                        "batches": len(batches),
                        "events": len(events),
                        "provenance": manifest.provenance,
                        "clock_ids": sorted({str(event.clock_id) for event in events}),
                        "null_exchange_times": sum(
                            event.exchange_event_wall_ns is None for event in events
                        ),
                        "distinct_receive_exchange_times": sum(
                            event.exchange_event_wall_ns is not None
                            and event.exchange_event_wall_ns != event.receive_wall_ns
                            for event in events
                        ),
                        "payload_types": dict(
                            Counter(type(event.payload).__name__ for event in events)
                        ),
                    }
                    catalog = client.request("GET", "/api/v1/sources")["sources"]
                    if any(source["mode"] == "live" for source in catalog):
                        raise ValueError("live runtime refused")
                    label = (
                        args.source_label
                        if args.source_label is not None
                        else capture.name
                    )
                    sources = [source for source in catalog if source["label"] == label]
                    if len(sources) != 1:
                        raise ValueError(
                            "source label must identify exactly one runtime source"
                        )
                    source = sources[0]
                    if not (
                        source["mode"] == "replay"
                        and source["status"] == "ready"
                        and source["synthetic"] is True
                        and source["recording"] is True
                    ):
                        raise ValueError(
                            "selected source must be ready, synthetic recording replay"
                        )
                    report["source"] = source
                    qualify(
                        client,
                        batches,
                        manifest,
                        source,
                        identity,
                        args.display_prefix,
                        checks,
                        report,
                    )
                    report["status"] = "failed" if checks.failures else "passed"
        except (Exception, KeyboardInterrupt) as error:
            report["error"] = {"type": type(error).__name__, "message": str(error)}
            report["status"] = "failed"
        finally:
            try:
                close_owned(client, checks, report)
            except Exception as error:
                report["cleanup_error"] = str(error)
                report["status"] = "failed"
            report.update(
                checks=checks.count,
                discrepancies=checks.failures,
                cases=checks.cases,
                requests=client.requests,
            )
            json.dump(report, output_file, indent=2, sort_keys=True, default=native)
            output_file.write("\n")
    print(
        json.dumps(
            {
                "status": report["status"],
                "checks": checks.count,
                "discrepancies": len(checks.failures),
                "report": str(output),
            }
        )
    )
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
