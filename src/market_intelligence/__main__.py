"""Explicit offline archive administration; no implicit initialization or network."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from .backfill import backfill, calendar_window, coverage, plan, private_directory
from .catalog import Catalog


def _dates(args):
    if args.start is not None or args.end is not None:
        if args.start is None or args.end is None:
            raise ValueError("--start and --end must be supplied together")
        if args.window is not None:
            raise ValueError("choose --window or explicit --start/--end")
        return args.start, args.end
    return calendar_window(args.window or "fixed2025")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "coverage", "history", "rollback", "plan", "backfill"):
        command = commands.add_parser(name)
        command.add_argument("--root", type=Path, required=name != "plan")
        if name in {"plan", "backfill"}:
            command.add_argument("--mirror", type=Path, required=True)
            command.add_argument("--window", choices=("fixed2025", "rolling"))
            command.add_argument("--start", type=date.fromisoformat)
            command.add_argument("--end", type=date.fromisoformat)
            command.add_argument("--leg", choices=("spot", "um"), action="append")
            command.add_argument(
                "--product", choices=("aggTrades", "trades", "1m"), action="append"
            )
            command.add_argument(
                "--cadence", choices=("canonical", "daily"), default="canonical"
            )
        if name == "backfill":
            command.add_argument("--grant", type=Path, required=True)
            command.add_argument("--timeout", type=float, default=3600)
        if name in {"coverage", "rollback"}:
            command.add_argument("--bundle", required=name == "rollback")
        if name == "coverage":
            command.add_argument("--known-ns", type=int)
        if name == "rollback":
            command.add_argument("--reason", required=True)
    # Each installed integration retains its own authorization/parser boundary.
    # Merely selecting the command below never executes network acquisition.
    commands.add_parser(
        "acquire", add_help=False, help="delegate to explicit acquisition CLI"
    )
    commands.add_parser(
        "packet", add_help=False, help="delegate to evidence authorize/import CLI"
    )
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in {"acquire", "packet"}:
        if argv[0] == "acquire":
            from .acquisition import main as acquisition_main

            return acquisition_main(argv[1:])
        from .evidence import main as evidence_main

        return evidence_main(argv[1:])
    args = parser.parse_args(argv)
    try:
        result: dict[str, object]
        if args.command == "plan":
            start, end = _dates(args)
            result = plan(
                args.mirror,
                start=start,
                end=end,
                legs=args.leg or ("spot", "um"),
                products=args.product or ("aggTrades",),
                cadence=args.cadence,
                catalog=Catalog(args.root) if args.root is not None else None,
            )
        else:
            catalog = Catalog(args.root)
            if args.command == "init":
                catalog.root.mkdir(mode=0o700, parents=True, exist_ok=True)
                private_directory(catalog.root)
                catalog.initialize()
                result = {"status": "initialized"}
            elif args.command == "backfill":
                start, end = _dates(args)
                bundle = backfill(
                    catalog,
                    args.mirror,
                    start=start,
                    end=end,
                    grant=args.grant,
                    legs=args.leg or ("spot", "um"),
                    products=args.product or ("aggTrades",),
                    timeout=args.timeout,
                    cadence=args.cadence,
                )
                result = {
                    "status": "published",
                    "bundle": bundle.id,
                    "known_ns": bundle.known_ns,
                    "archive": bundle.context["archive"],
                }
            elif args.command == "coverage":
                result = coverage(
                    catalog, bundle_id=args.bundle, known_ns=args.known_ns
                )
            elif args.command == "history":
                result = {
                    "publications": catalog.history(),
                    "attempts": catalog.attempts(),
                }
            else:
                bundle = catalog.rollback(args.bundle, reason=args.reason)
                result = {
                    "status": "rolled_back",
                    "bundle": bundle.id,
                    "known_ns": bundle.known_ns,
                }
        print(json.dumps(result, sort_keys=True))
        return 0
    except (ValueError, OSError, TimeoutError) as exc:
        print(json.dumps({"status": "failed", "reason": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
