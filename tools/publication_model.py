"""Finite synthetic publication specification, not a filesystem/durability proof.

One session, one writer, one public reader, recovery and retention contend only
on that session's stable inode. SQLite commits and marker writes are atomic;
process crash releases locks but preserves preceding committed cuts. No power
loss, partial file corruption, unfair scheduling or hostile lock bypass is proved.
Convergence assumes owners finish, crashes cease and recovery runs to completion.
The successor recorder is represented by retention, not by an invented root lock.
Directory ownership survives marker unlink independently of its stable-handle
lock. Fast uses one generation; deep permits one reused name AFTER deletion
finishes. Ordered observation refinement uses one generation and hides only
writer/recovery steps, never retention or name reuse. Uncommitted captures are
quarantined under the initial recovery probe; only published captures enter the
shared-reader path. Missing directories need only catalog pruning, not ownership
or recursive removal. Two overlapping recursive removers across generations are
outside this bounded machine and require the concrete directory-lock race regression.
"""

from __future__ import annotations

import argparse
from collections import deque
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
import json
import os
from random import Random
from typing import TypedDict, Unpack


@dataclass(frozen=True, slots=True)
class State:
    writer: str = "pending"
    directory: str = "live"
    marker: str = "P"
    marker_present: bool = True
    directory_owned: bool = False
    manifest: bool = False
    catalog: str | None = "pending"
    exclusive: str = "writer"
    reader: bool = False
    recovery: str = "idle"
    candidate: bool = False
    handle: int = 1
    inode: int = 1
    retention: str = "idle"
    deleting: bool = False  # Ghost: a durable intent cannot be undone by recovery.
    complete: bool = True


class _StateChanges(TypedDict, total=False):
    writer: str
    directory: str
    marker: str
    marker_present: bool
    directory_owned: bool
    manifest: bool
    catalog: str | None
    exclusive: str
    reader: bool
    recovery: str
    candidate: bool
    handle: int
    inode: int
    retention: str
    deleting: bool
    complete: bool


def published(s: State) -> bool:
    return s.directory == "live" and s.marker_present and s.marker == "C" and s.manifest


def shared(s: State) -> bool:
    return s.reader or s.recovery == "read"


def transitions(
    s: State, mutation: str = "", *, deep: bool = False
) -> Iterator[tuple[str, State]]:
    """Each edge is a separately schedulable cut; no check spans an unlock."""

    def edge(label: str, **changes: Unpack[_StateChanges]) -> tuple[str, State]:
        return label, replace(s, **changes)

    if s.writer != "done":
        yield edge("writer.crash", writer="done", exclusive="")
        if s.writer in ("pending", "manifest", "catalog"):
            yield edge("writer.abandon", writer="abandoned")
        if s.writer == "abandoned":
            yield edge("writer.cleanup", writer="cleaned", manifest=False)
        elif s.writer == "cleaned":
            yield edge("writer.exit", writer="done", exclusive="")
        elif s.writer == "pending":
            yield edge("writer.manifest", writer="manifest", manifest=True)
        elif s.writer == "manifest":
            yield edge(
                "writer.catalog",
                writer="catalog",
                catalog="complete" if s.complete else "incomplete",
            )
        elif s.writer == "catalog":
            yield edge("writer.C", writer="committed", marker="C")
        elif s.writer == "committed":
            yield edge("writer.exit", writer="done", exclusive="")
    if s.reader:
        yield edge("reader.release", reader=False)
    elif not s.exclusive and (
        published(s)
        or (mutation == "pending_admission" and s.manifest and s.directory == "live")
    ):
        # Catalog deleting is deliberately NOT an admission veto: its lock is.
        yield edge("reader.admit", reader=True)
    else:
        yield "reader.reject", s

    free = not s.exclusive and not s.directory_owned and not shared(s)
    if s.recovery == "idle":
        if free and s.directory == "live" and s.catalog != "deleting":
            yield edge(
                "recovery.probe", recovery="probe", exclusive="recovery", handle=s.inode
            )
        else:
            yield "recovery.skip", s
    elif s.recovery == "probe":
        if published(s):
            yield edge("recovery.probe_release", recovery="gap", exclusive="")
        else:
            yield edge(
                "recovery.quarantine",
                recovery="committed",
                catalog="quarantined",
                directory="quarantine",
            )
    elif s.recovery == "gap":
        if s.exclusive or s.directory_owned:
            yield edge("recovery.read_busy", recovery="idle")
        elif s.directory != "live" or s.handle != s.inode:
            yield edge("recovery.read_missing", recovery="idle")
        elif published(s):
            yield edge("recovery.read", recovery="read", candidate=True)
        else:
            yield edge("recovery.read_reject", recovery="candidate", candidate=False)
    elif s.recovery == "read":
        yield edge("recovery.read_release", recovery="candidate")
    elif s.recovery == "candidate":
        if mutation == "stale_upsert":
            yield edge(
                "recovery.stale_commit",
                recovery="idle",
                catalog=("complete" if s.complete else "incomplete")
                if s.candidate
                else "quarantined",
                directory=s.directory if s.candidate else "quarantine",
            )
        elif (
            free
            and s.directory == "live"
            and s.handle == s.inode
            and s.catalog != "deleting"
        ):
            yield edge("recovery.reacquire", recovery="locked", exclusive="recovery")
        else:
            yield edge("recovery.commit_skip", recovery="idle")
    elif s.recovery == "locked":
        yield edge(
            "recovery.commit",
            recovery="committed",
            catalog=("complete" if s.complete else "incomplete")
            if s.candidate
            else "quarantined",
            directory="live" if s.candidate else "quarantine",
        )
    elif s.recovery == "committed":
        yield edge("recovery.unlock", recovery="idle", exclusive="")

    if s.retention == "idle":
        if (
            free
            and s.directory == "live"
            and (
                s.catalog == "deleting"
                or (published(s) and s.catalog in ("complete", "incomplete"))
            )
        ):
            yield edge(
                "retention.exclusive",
                retention="owned",
                exclusive="retention" if s.marker_present else "",
                directory_owned=True,
            )
    else:
        yield edge(
            "retention.crash", retention="idle", exclusive="", directory_owned=False
        )
        if s.retention == "owned":
            yield edge(
                "retention.intent",
                retention="intent",
                catalog="deleting",
                deleting=True,
            )
        elif s.retention in ("intent", "markerless"):
            # Failure before unlink leaves the durable intent AND directory intact.
            yield edge(
                "retention.delete_error",
                retention="idle",
                exclusive="",
                directory_owned=False,
            )
            if s.retention == "intent" and s.marker_present:
                yield edge(
                    "retention.unlink_marker",
                    retention="markerless",
                    marker_present=False,
                )
            yield edge(
                "retention.delete",
                retention="removed",
                directory="missing",
                marker_present=False,
            )
        elif s.retention == "removed":
            yield edge("retention.drop", retention="dropped", catalog=None)
        elif s.retention == "dropped":
            yield edge(
                "retention.unlock",
                retention="idle",
                exclusive="",
                directory_owned=False,
            )
    if s.catalog in ("complete", "incomplete", "deleting") and s.directory == "missing":
        yield edge("recovery.prune", catalog=None)
    if (
        deep
        and free
        and s.directory == "missing"
        and s.inode == 1
        and s.catalog is None
        and s.retention == "idle"
    ):
        # A new owner may reuse the now-absent name, never the old stable handle.
        yield edge(
            "successor.pending",
            directory="live",
            inode=2,
            writer="pending",
            exclusive="writer",
            marker="P",
            marker_present=True,
            manifest=False,
            catalog="pending",
            deleting=False,
        )


def violation(s: State) -> tuple[str, object, object] | None:
    if s.reader and not published(s):
        return (
            "admission.marker",
            "C with sealed directory",
            (s.marker, s.directory, s.manifest),
        )
    if (s.exclusive or s.directory_owned) and shared(s):
        return (
            "ownership.exclusion",
            "exclusive XOR shared",
            (s.exclusive, s.reader, s.recovery),
        )
    if s.catalog in ("complete", "incomplete") and s.directory == "missing":
        return "catalog.directory", "live", s.directory
    if s.deleting and s.catalog not in ("deleting", None):
        return "catalog.deletion_intent", "deleting or absent", s.catalog
    if shared(s) and s.directory != "live":
        return "read.directory", "live", s.directory
    return None


def observation(s: State) -> dict[str, object]:
    return dict(
        marker=s.marker if s.directory == "live" and s.marker_present else None,
        catalog=s.catalog,
        manifest=s.manifest and s.directory == "live",
        owner=s.exclusive == "writer",
        directory=s.directory == "live",
    )


def recover_quiescent(s: State) -> State:
    """One fault-free recovery pass, only after all concurrent owners finish."""
    if (
        s.writer != "done"
        or s.exclusive
        or s.directory_owned
        or shared(s)
        or s.recovery != "idle"
        or s.retention != "idle"
    ):
        raise ValueError("recovery convergence requires quiescent owners")
    labels = (
        (
            "recovery.prune",
            "retention.exclusive",
            "retention.intent",
            "retention.delete",
            "retention.drop",
            "retention.unlock",
        )
        if s.catalog == "deleting"
        else (
            "recovery.prune",
            "recovery.probe",
            "recovery.quarantine",
            "recovery.probe_release",
            "recovery.read",
            "recovery.read_reject",
            "recovery.read_release",
            "recovery.reacquire",
            "recovery.commit",
            "recovery.unlock",
        )
    )
    for label in labels:
        s = next((target for action, target in transitions(s) if action == label), s)
    return s


@dataclass(frozen=True, slots=True)
class Failure:
    field: str
    expected: object
    actual: object
    trace: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Report:
    states: int
    edges: int
    quiescent: int
    failure: Failure | None


def _trace(
    parents: Mapping[State, tuple[State, str] | None], s: State
) -> tuple[str, ...]:
    labels: list[str] = []
    while (parent := parents[s]) is not None:
        s, label = parent
        labels.append(label)
    return tuple(reversed(labels))


def explore(*, mutation: str = "", deep: bool = False, complete: bool = True) -> Report:
    """BFS graph closure; the first failed edge has a shortest action witness."""
    root = State(complete=complete)
    parents: dict[State, tuple[State, str] | None] = {root: None}
    queue = deque([root])
    edges = quiet = 0
    while queue:
        s = queue.popleft()
        if (
            s.writer == "done"
            and not s.exclusive
            and not s.directory_owned
            and not shared(s)
            and s.recovery == s.retention == "idle"
        ):
            quiet += 1
            once = recover_quiescent(s)
            twice = recover_quiescent(once)
            if (
                observation(once) != observation(twice)
                or (once.directory == "live" and not published(once))
                or once.catalog == "deleting"
            ):
                return Report(
                    len(parents),
                    edges,
                    quiet,
                    Failure(
                        "recovery.convergence",
                        "stable published/quarantined/absent",
                        observation(once),
                        _trace(parents, s),
                    ),
                )
        for label, target in transitions(s, mutation, deep=deep):
            edges += 1
            failed = violation(target)
            if failed:
                return Report(
                    len(parents),
                    edges,
                    quiet,
                    Failure(*failed, _trace(parents, s) + (label,)),
                )
            if target not in parents:
                parents[target] = s, label
                queue.append(target)
    return Report(len(parents), edges, quiet, None)


class RefinementError(AssertionError):
    def __init__(self, index: int, fields: Mapping[str, object]):
        self.index, self.fields = index, dict(fields)
        super().__init__(f"publication refinement observation {index}: {self.fields!r}")


def validate_observations(
    observations: Iterable[Mapping[str, object]], *, complete: bool = True
) -> tuple[State, ...]:
    """Existential ordered refinement, subset observations and stuttering allowed.

    This is the one-generation graph, even when deep exploration is requested
    elsewhere. Only writer/recovery steps may be hidden, never retention or a
    replacement owner. The frontier retains all compatible states, not a greedy
    guessed phase.
    """
    frontier: dict[State, tuple[State, ...]] = {State(complete=complete): ()}
    for index, fields in enumerate(observations):
        if fields.keys() - observation(State()).keys():
            raise ValueError(
                f"unknown observation fields: {fields.keys() - observation(State()).keys()}"
            )
        reachable = dict(frontier)
        queue = deque(sorted(frontier, key=repr))
        while queue:
            source = queue.popleft()
            for label, target in transitions(source):
                if (
                    label.startswith(("writer.", "recovery."))
                    and target not in reachable
                ):
                    reachable[target] = reachable[source]
                    queue.append(target)
        frontier = {
            s: history + (s,)
            for s, history in reachable.items()
            if all(observation(s)[key] == value for key, value in fields.items())
        }
        if not frontier:
            raise RefinementError(index, fields)
    return frontier[min(frontier, key=repr)]


def sample_paths(*, seed: int = 81, deep: bool = False) -> tuple[tuple[str, ...], ...]:
    """Reproducible schedulings in addition to closure; no fairness claim."""
    rng = Random(seed)
    paths = []
    for _ in range(64 if deep else 8):
        s = State(complete=bool(rng.randrange(2)))
        labels: list[str] = []
        for _ in range(96 if deep else 24):
            label, s = rng.choice(tuple(transitions(s, deep=deep)))
            failed = violation(s)
            if failed:
                raise AssertionError((failed, tuple(labels) + (label,)))
            labels.append(label)
        paths.append(tuple(labels))
    return tuple(paths)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--deep", action="store_true", default=os.getenv("PHASE3_DEEP") == "1"
    )
    parser.add_argument("--seed", type=int, default=81)
    args = parser.parse_args()
    reports = []
    for complete in (True, False):
        report = explore(deep=args.deep, complete=complete)
        if report.failure:
            raise AssertionError(report.failure)
        reports.append(
            dict(
                complete=complete,
                states=report.states,
                edges=report.edges,
                quiescent=report.quiescent,
            )
        )
    controls = []
    for mutation in ("pending_admission", "stale_upsert"):
        report = explore(mutation=mutation)
        if report.failure is None:
            raise AssertionError(f"insensitive control: {mutation}")
        controls.append(
            dict(
                mutation=mutation,
                field=report.failure.field,
                trace=report.failure.trace,
            )
        )
    paths = sample_paths(seed=args.seed, deep=args.deep)
    print(
        json.dumps(
            dict(
                deep=args.deep,
                seed=args.seed,
                graphs=reports,
                controls=controls,
                sampled_paths=len(paths),
                sampled_steps=sum(map(len, paths)),
            ),
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
