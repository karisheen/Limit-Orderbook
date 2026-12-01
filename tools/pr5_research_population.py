#!/usr/bin/env python3
"""Build offline native PR5 research attempts in a new PRIVATE directory.

Usage: python tools/pr5_research_population.py --capture "$CAPTURE" "$NEW_RUN"
The capture must already exist; no server, network, browser, or database editor is used.
Run before `serve --state-dir NEW_RUN/state --capture CAPTURE`.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SOURCE_NAME = "pr3-native-population-v1"
INSTRUMENT = "coinbase:advanced-trade:spot:BTC-USD"
PAGE_LIMIT = 500


def private_path(path: Path) -> Path:
    path = path.expanduser().absolute()
    if (
        path.is_symlink()
        or path.parent.is_symlink()
        or path.resolve().is_relative_to(ROOT)
    ):
        raise ValueError(
            "capture/output must be outside the checkout and not a symlink"
        )
    return path


def save(path: Path, value: object) -> None:
    with path.open("x", encoding="utf-8") as target:
        os.fchmod(target.fileno(), 0o600)
        json.dump(value, target, indent=2, sort_keys=True)
        target.write("\n")


def cli(*args: str, expected: int = 0) -> tuple[dict, dict]:
    proc = subprocess.run(
        [sys.executable, "-m", "src.workstation.cli", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )
    if proc.returncode != expected:
        raise RuntimeError(
            f"research CLI exit {proc.returncode}, expected {expected}: {proc.stderr[-1500:]}"
        )
    stdout = json.loads(proc.stdout) if proc.stdout.strip() else {}
    stderr = json.loads(proc.stderr) if proc.stderr.strip() else {}
    return stdout, stderr


def redact(value: str, capture: Path, output: Path) -> str:
    return value.replace(str(capture), "[private capture]").replace(
        str(output), "[private run]"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--capture",
        type=Path,
        required=True,
        help="existing verified PR3 native synthetic recording",
    )
    parser.add_argument(
        "output", type=Path, help="NEW private output directory, outside checkout"
    )
    args = parser.parse_args()
    capture, output = private_path(args.capture), private_path(args.output)
    if capture.name != SOURCE_NAME or not capture.is_dir():
        parser.error(f"--capture must point to an existing {SOURCE_NAME} recording")
    if not output.parent.is_dir() or output.exists():
        parser.error("output parent must exist and NEW output must not exist")
    if (
        output == capture
        or output.is_relative_to(capture)
        or capture.is_relative_to(output)
    ):
        parser.error("capture and output must be separate")
    print(
        "Inspecting existing PR3 native capture before creating private research state…",
        flush=True,
    )
    inspection, _ = cli("inspect", str(capture), "--limit", "1")
    if inspection.get("status") == "failure":
        raise ValueError("native capture inspection failed")
    output.mkdir(mode=0o700)
    state = output / "state"
    state.mkdir(mode=0o700)
    rejected = output / "rejected-source"
    rejected.mkdir(
        mode=0o700
    )  # Existing empty directory: native verified scan actually rejects it.
    fee = {
        "rate": "0.0005",
        "asset_id": "USD",
        "provenance": "explicit synthetic-fixture fee assumption; not observed account tier",
        "asof_wall_ns": "1793545279085000000",
        "assumed": True,
    }
    # Two exact comparable fee states. Stress changes ONLY the scenario, not the population,
    # feature/horizon/split definitions or the explicit assumed fee schedule.
    common = {
        "stream_ids": ["pr3-coinbase-btc-book"],
        "sample_interval_ns": "5000000000",
        "feature_window_ns": "60000000000",
        "horizons_ns": ["1000000000", "5000000000", "30000000000", "60000000000"],
        "thresholds": ["0", "0.25", "0.5"],
        "min_samples": "30",
        "max_observations": "500",
    }
    scenarios = [
        {
            "name": "base",
            "latency_ns": "0",
            "extra_fee_bps": "0",
            "extra_slippage_bps": "0",
        },
        {
            "name": "fee_slippage",
            "latency_ns": "0",
            "extra_fee_bps": "2",
            "extra_slippage_bps": "2",
        },
        {
            "name": "latency_1s",
            "latency_ns": "1000000000",
            "extra_fee_bps": "0",
            "extra_slippage_bps": "0",
        },
    ]
    configs = {
        "unknown_fee": {**common, "scenarios": scenarios},
        "known_fee": {**common, "fees": [[INSTRUMENT, fee]], "scenarios": scenarios},
        "stress": {
            **common,
            "fees": [[INSTRUMENT, fee]],
            "scenarios": [
                {
                    "name": "base",
                    "latency_ns": "0",
                    "extra_fee_bps": "0",
                    "extra_slippage_bps": "0",
                },
                {
                    "name": "fee_slippage",
                    "latency_ns": "0",
                    "extra_fee_bps": "8",
                    "extra_slippage_bps": "8",
                },
                {
                    "name": "latency_2s",
                    "latency_ns": "2000000000",
                    "extra_fee_bps": "0",
                    "extra_slippage_bps": "0",
                },
            ],
        },
    }
    public = {
        "schema": 1,
        "source": SOURCE_NAME,
        "source_class": "test-only synthetic verified recording",
        "limitations": [
            "synthetic_data_cannot_establish_edge",
            "independent_unfunded_markouts_not_portfolio_returns",
            "fee_schedule_explicit_assumption_not_observed_tier",
        ],
        "roles": {},
        "comparisons": [["known_fee", "unknown_fee"], ["known_fee", "stress"]],
    }
    private = {
        "capture": str(capture),
        "state": str(state),
        "roles": {},
        "inspect": inspection,
    }
    save(output / "configs.json", configs)
    save(output / "capture-inspect.json", inspection)
    try:
        for role, config in configs.items():
            config_path = output / f"{role}-config.json"
            save(config_path, config)
            print(f"Running native research role {role} (offline)…", flush=True)
            result, _ = cli(
                "research",
                "run",
                "--capture",
                str(capture),
                "--config",
                str(config_path),
                "--state-dir",
                str(state),
                "--limit",
                str(PAGE_LIMIT),
            )
            attempt, report = result["attempt"], result["report"]
            if attempt["status"] != "completed" or report is None:
                raise RuntimeError(f"{role}: native research did not complete")
            attempt_id = attempt["attempt_id"]
            private["roles"][role] = {"attempt_id": attempt_id, "initial": result}
            pages = []
            total = int(result["trial_total"])
            for offset in range(0, total, PAGE_LIMIT):
                page, _ = cli(
                    "research",
                    "show",
                    attempt_id,
                    "--state-dir",
                    str(state),
                    "--limit",
                    str(PAGE_LIMIT),
                    "--offset",
                    str(offset),
                )
                if (
                    int(page["trial_total"]) != total
                    or int(page["trial_offset"]) != offset
                ):
                    raise RuntimeError(f"{role}: native trial pagination changed")
                pages.append(page)
            save(output / f"{role}-pages.json", pages)
            trials = [trial for page in pages for trial in page["report"]["trials"]]
            if len(trials) != total:
                raise RuntimeError(f"{role}: native trials were omitted")
            public["roles"][role] = {
                "config": config,
                "config_sha256": sha256(config_path.read_bytes()).hexdigest(),
                "config_hash": report["config_hash"],
                "source_hash": report["source_hash"],
                "report_hash": report["report_hash"],
                "observation_hash": report["observation_hash"],
                "label_hash": report["label_hash"],
                "outcome": report["outcome"],
                "synthetic": report["synthetic"],
                "trial_total": total,
                "observation_count": report["observation_count"],
                "label_count": report["label_count"],
                "split_counts": report["split_counts"],
                "exclusions": report["exclusions"],
                "limitations": report["limitations"],
                "portfolio_unavailable_reasons": report[
                    "portfolio_unavailable_reasons"
                ],
                "selections": report["selections"],
                "trial_examples": [
                    {
                        "hypothesis": trial["hypothesis"],
                        "threshold": trial["threshold"],
                        "horizon_ns": trial["horizon_ns"],
                        "scenario": trial["scenario"],
                        "split": trial["split"],
                        "group": trial["group"],
                        "statistics": trial["statistics"],
                    }
                    for trial in trials
                    if trial["group"] == "all"
                    and trial["split"] == "test"
                    and trial["scenario"] == "base"
                ][:4],
            }
        print(
            "Running native rejected-source scan for a persisted FAILED attempt…",
            flush=True,
        )
        _, error = cli(
            "research",
            "run",
            "--capture",
            str(rejected),
            "--state-dir",
            str(state),
            expected=1,
        )
        attempts, _ = cli(
            "research", "list", "--state-dir", str(state), "--limit", "10"
        )
        failures = [
            entry for entry in attempts["attempts"] if entry["status"] == "failed"
        ]
        if (
            len(failures) != 1
            or not failures[0]["failure"]
            or error.get("status") != "failure"
        ):
            raise RuntimeError(
                "native rejected scan did not produce exactly one durable failed attempt"
            )
        failure = failures[0]
        failed_show, _ = cli(
            "research", "show", failure["attempt_id"], "--state-dir", str(state)
        )
        if failed_show["report"] is not None:
            raise RuntimeError("failed scan incorrectly published a report")
        private["roles"]["rejected_scan"] = {
            "attempt_id": failure["attempt_id"],
            "cli_error": error,
            "attempt": failure,
            "show": failed_show,
        }
        public["roles"]["rejected_scan"] = {
            "status": "failed",
            "report": None,
            "failure": redact(failure["failure"], capture, output),
            "error_type": error.get("error_type"),
            "failure_is_native_scan": True,
        }
        save(output / "private-attempt-lookup.json", private)
        save(output / "public-safe-research.json", public)
        print(
            json.dumps(
                {
                    "status": "complete",
                    "state_dir": str(state),
                    "private_attempt_lookup": str(
                        output / "private-attempt-lookup.json"
                    ),
                    "public_safe_report": str(output / "public-safe-research.json"),
                },
                sort_keys=True,
            ),
            flush=True,
        )
    except BaseException:
        # Never erase partial state/receipts: a genuine native failure stays available for inspection.
        if not (output / "private-attempt-lookup.json").exists():
            save(output / "private-attempt-lookup.json", private)
        raise


if __name__ == "__main__":
    main()
