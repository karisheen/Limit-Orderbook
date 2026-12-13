"""Deterministic, synthetic Paper spot exploration; no universal safety claim."""

import argparse
from collections import Counter
from itertools import product
import json
from random import Random
import shlex
from time import perf_counter

from src.workstation.paper import PaperEngine
from tools.paper_conformance import Mismatch, check
from tools.paper_model import ALPHABET, DELAYS, MODES, initial, reachable, step

if not __debug__:
    raise RuntimeError("Paper verification requires assertions; do not use -O")

STARTS = tuple(product(MODES, DELAYS))
MAX_TRACE = 256
WITNESSES = (
    "BttB",
    "2gttB",
    "1ttB2ttB",
    "2ttB2ttB",
    "2ttBgt2ttB",
    "2ttBxtt2ttB",
    "xttB2ttxttB",
    "2ttBxttB",
    "2ttbgt2ttbxtt2ttBxttB",
)


def _validate(mode, delay, word):
    if mode not in MODES or delay not in DELAYS:
        raise ValueError("Unsupported baseline or delay")
    if not isinstance(word, str) or len(word) > MAX_TRACE:
        raise ValueError(f"Trace must be a string of at most {MAX_TRACE} tokens")
    if set(word) - set(ALPHABET):
        raise ValueError(f"Trace tokens must belong to {ALPHABET!r}")


def _command(mode, delay, word, seed):
    return (
        f"python -m tools.verify_paper --trace {shlex.quote(word)} "
        f"--baseline {mode} --delay {delay} --seed {seed}"
    )


def _check(mode, delay, word, *, rebuild, engine_type=PaperEngine):
    try:
        outcomes = check(mode, delay, word, rebuild=rebuild, engine_type=engine_type)
        issued = word.count("b") + word.count("B")
        accounted = sum(outcomes[name] for name in ("filled", "partial", "cancelled"))
        if accounted != issued:
            raise Mismatch("accounting", "outcomes", word, issued, accounted)
        return outcomes
    except Exception as error:
        error.add_note(f"Paper input: baseline={mode}, delay={delay}, word={word!r}")
        raise


def minimize(mode, delay, word, failure, *, engine_type=PaperEngine) -> str:
    """Find a deletion-fixed-point word preserving the first failure signature."""
    _validate(mode, delay, word)
    signature = failure.phase, failure.field
    while True:
        for index in range(len(word)):
            candidate = word[:index] + word[index + 1 :]
            try:
                _check(mode, delay, candidate, rebuild=True, engine_type=engine_type)
            except Mismatch as error:
                if (error.phase, error.field) == signature:
                    word = candidate
                    break
        else:
            return word


def _failure(mode, delay, word, error, seed):
    def describe(trace, mismatch):
        return dict(
            word=trace,
            prefix=mismatch.prefix,
            phase=mismatch.phase,
            field=mismatch.field,
            expected=repr(mismatch.expected),
            actual=repr(mismatch.actual),
            command=_command(mode, delay, trace, seed),
        )

    failure = dict(
        baseline=mode, delay=delay, seed=seed, original=describe(word, error)
    )
    try:
        reduced = minimize(mode, delay, word, error)
        try:
            _check(mode, delay, reduced, rebuild=True)
        except Mismatch as reduced_error:
            if (reduced_error.phase, reduced_error.field) != (error.phase, error.field):
                raise RuntimeError(
                    f"Reduced replay changed the first failure signature: {reduced_error}"
                ) from reduced_error
            if reduced != word:
                failure["reduced"] = describe(reduced, reduced_error)
            else:
                failure["reduction"] = "original_is_deletion_minimal"
        else:
            raise RuntimeError(
                "Mismatch did not reproduce during minimization: "
                + _command(mode, delay, reduced, seed)
            )
    except Exception as reduction_error:
        raise reduction_error from error
    return failure


def _workload(cases, seed, *, expected_graphs=None):
    started = perf_counter()
    counts = Counter(
        {
            key: 0
            for key in (
                "histories",
                "original_transitions",
                "directed_transitions",
                "issued_orders",
                "filled",
                "partial",
                "cancelled",
                "reset",
                "reload",
                "restore",
            )
        }
    )
    prefixes, edges, directed = set(), set(), set()
    failure = None
    for mode, delay, word, rebuild, is_directed in cases:
        try:
            outcomes = _check(mode, delay, word, rebuild=rebuild)
        except Mismatch as error:
            failure = _failure(mode, delay, word, error, seed)
            break
        counts["issued_orders"] += word.count("b") + word.count("B")
        for name in ("filled", "partial", "cancelled", "reset", "reload", "restore"):
            counts[name] += outcomes[name]
        counts["histories"] += 1
        counts["original_transitions"] += len(word)
        state = initial(mode, delay)
        for index, action in enumerate(word):
            edge = delay, state, action
            prefixes.add((mode, delay, word[: index + 1]))
            edges.add(edge)
            if is_directed and index == len(word) - 2:
                directed.add(edge)
            state = step(state, action)
        if is_directed:
            counts["directed_transitions"] += 1
    counts["probe_transitions"] = counts["directed_transitions"]
    counts.update(
        distinct_prefixes=len(prefixes),
        distinct_abstract_edges=len(edges),
        distinct_directed_edges=len(directed),
    )
    counts["repeated_prefix_transitions"] = counts["original_transitions"] - len(
        prefixes
    )
    counts["repeated_abstract_edge_transitions"] = counts["original_transitions"] - len(
        edges
    )
    counts["non_probe_transitions"] = (
        counts["original_transitions"] - counts["probe_transitions"]
    )
    counts["access_transitions"] = (
        counts["original_transitions"] - 2 * counts["directed_transitions"]
        if counts["directed_transitions"]
        else 0
    )
    if expected_graphs is not None:
        expected = sum(len(graph) for graph in expected_graphs.values()) * len(ALPHABET)
        # Subset membership plus cardinality proves equality without allocating
        # a second copy of the closed graph's full labelled edge population.
        valid = all(
            delay in expected_graphs
            and state in expected_graphs[delay]
            and action in ALPHABET
            for delay, state, action in directed
        )
        counts["expected_directed_edges"] = expected
        if failure is None and (not valid or len(directed) != expected):
            failure = dict(
                phase="coverage",
                field="directed_edges",
                expected=expected,
                actual=len(directed),
                all_edges_in_graph=valid,
                command=f"python -m tools.verify_paper --deep --seed {seed}",
            )
    return dict(counts, elapsed_seconds=perf_counter() - started), failure


def run(*, deep=False, seed=40) -> dict:
    """Run finite graph safety and native comparisons, stopping at first mismatch."""
    started = perf_counter()
    graphs = {}
    graph_report: dict[str, dict[str, int | float]] = {}
    report = dict(
        status="passed", deep=deep, seed=seed, graph=graph_report, workloads={}
    )
    for delay in DELAYS:
        before = perf_counter()
        graph = graphs[delay] = reachable(delay)
        # All roots reach one another, including the pending delay=2 root:
        # empty --2--> explicit --g--> empty; implicit == empty.
        # Thus each root reaches the entire multi-source closure.
        empty, explicit = initial("empty", delay), initial("explicit", delay)
        assert initial("implicit", delay) == empty
        assert step(empty, "2") == explicit and step(explicit, "g") == empty
        graph_report[str(delay)] = dict(
            states=len(graph),
            labelled_edges=len(graph) * len(ALPHABET),
            elapsed_seconds=perf_counter() - before,
        )
    bounded = (
        (mode, delay, "".join(tokens), True, False)
        for mode, delay in STARTS
        for tokens in product(ALPHABET, repeat=3 if deep else 2)
    )
    witnesses = (
        (mode, delay, word, True, False) for mode, delay in STARTS for word in WITNESSES
    )
    workloads = [
        ("length_3" if deep else "length_2", bounded),
        ("witnesses", witnesses),
    ]
    if deep:
        directed = (
            (mode, delay, word + action + "B", False, True)
            for delay, graph in graphs.items()
            for mode, word in graph.values()
            for action in ALPHABET
        )

        def random_cases():
            for index in range(8192):
                rng = Random((seed << 32) + index)
                mode, delay = STARTS[(index % 32 + index // 32) % len(STARTS)]
                word = "".join(rng.choice(ALPHABET) for _ in range(32))
                yield mode, delay, word, index % 32 == 0, False

        workloads.extend((("directed", directed), ("random", random_cases())))
    for name, cases in workloads:
        result, failure = _workload(
            cases, seed, expected_graphs=graphs if name == "directed" else None
        )
        report["workloads"][name] = result
        if failure is not None:
            report.update(status="failed", failure=failure)
            break
    report["elapsed_seconds"] = perf_counter() - started
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--deep", action="store_true")
    selection.add_argument(
        "--trace", help=f"At most {MAX_TRACE} tokens from {ALPHABET}; empty is legal"
    )
    parser.add_argument("--seed", type=int, default=40)
    parser.add_argument("--baseline", choices=MODES, default="implicit")
    parser.add_argument("--delay", type=int, choices=DELAYS, default=0)
    args = parser.parse_args()
    if args.trace is None:
        report = run(deep=args.deep, seed=args.seed)
    else:
        try:
            _validate(args.baseline, args.delay, args.trace)
        except ValueError as error:
            parser.error(str(error))
        result, failure = _workload(
            [(args.baseline, args.delay, args.trace, True, False)], args.seed
        )
        report = dict(
            status="failed" if failure else "passed",
            seed=args.seed,
            baseline=args.baseline,
            delay=args.delay,
            word=args.trace,
            workloads={"trace": result},
        )
        if failure is not None:
            report["failure"] = failure
    print(json.dumps(report, sort_keys=True, indent=2))
    return int(report["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
