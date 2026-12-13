"""Synthetic lock-feasible publication histories and specification sensitivity.

No production imports: the concrete fault/race modules provide refinement and
real-lock evidence separately. Fast closes both completeness profiles; deep adds
one legal same-name replacement and longer seeded scheduling. No disk proof.
"""

from __future__ import annotations

from collections.abc import Mapping
import os

import pytest

from tools.publication_model import (
    RefinementError,
    State,
    explore,
    observation,
    recover_quiescent,
    sample_paths,
    transitions,
    validate_observations,
    violation,
)

DEEP = os.getenv("PHASE3_DEEP") == "1"
SEALED = ("writer.manifest", "writer.catalog", "writer.C", "writer.exit")
CANDIDATE = (
    "recovery.probe",
    "recovery.probe_release",
    "recovery.read",
    "recovery.read_release",
)
EVICT = (
    "retention.exclusive",
    "retention.intent",
    "retention.delete",
    "retention.drop",
    "retention.unlock",
)


def walk(
    *labels: str, start: State | None = None, mutation: str = "", deep: bool = False
) -> State:
    state = State() if start is None else start
    for label in labels:
        options = dict(transitions(state, mutation, deep=deep))
        assert label in options, (label, state, tuple(options))
        state = options[label]
    return state


@pytest.mark.parametrize("complete", [True, False])
def test_finite_graph_safety_and_quiescent_convergence(complete: bool) -> None:
    report = explore(deep=DEEP, complete=complete)
    assert report.failure is None, report


@pytest.mark.parametrize(
    ("mutation", "field", "expected", "actual", "length"),
    [
        (
            "pending_admission",
            "admission.marker",
            "C with sealed directory",
            ("P", "live", True),
            3,
        ),
        (
            "stale_upsert",
            "catalog.deletion_intent",
            "deleting or absent",
            "complete",
            11,
        ),
    ],
)
def test_bfs_returns_shortest_specific_counterexample(
    mutation, field, expected, actual, length
) -> None:
    failure = explore(mutation=mutation).failure
    assert failure is not None
    assert (failure.field, failure.expected, failure.actual) == (
        field,
        expected,
        actual,
    )
    assert len(failure.trace) == length
    terminal = walk(*failure.trace, mutation=mutation)
    assert violation(terminal) == (field, expected, actual)
    # Every preceding cut is safe; the witness is not merely a failing final hash.
    for stop in range(len(failure.trace)):
        assert violation(walk(*failure.trace[:stop], mutation=mutation)) is None


@pytest.mark.parametrize("cut", range(4))
def test_crash_publication_authority_is_not_manifest_or_catalog(cut: int) -> None:
    crashed = walk(*SEALED[:cut], "writer.crash")
    actions = dict(transitions(crashed))
    assert ("reader.admit" in actions) is (cut == 3)
    recovered = recover_quiescent(crashed)
    assert recovered.catalog == ("complete" if cut == 3 else "quarantined")
    assert recovered.directory == ("live" if cut == 3 else "quarantine")
    assert observation(recover_quiescent(recovered)) == observation(recovered)


def test_live_owner_excludes_read_recovery_and_retention_at_every_publish_cut() -> None:
    for cut in range(4):
        state = walk(*SEALED[:cut])
        actions = dict(transitions(state))
        assert "reader.admit" not in actions
        assert "recovery.probe" not in actions
        assert "retention.exclusive" not in actions
        assert actions["reader.reject"] == state


@pytest.mark.parametrize("holder", ["reader", "recovery"])
def test_owned_read_prevents_removal_until_release(holder: str) -> None:
    prefix = ("reader.admit",) if holder == "reader" else CANDIDATE[:-1]
    held = walk(*SEALED, *prefix)
    assert "retention.exclusive" not in dict(transitions(held))
    released = walk(
        "reader.release" if holder == "reader" else "recovery.read_release", start=held
    )
    assert walk(*EVICT, start=released).directory == "missing"


@pytest.mark.parametrize("delete_succeeds", [True, False])
def test_checked_commit_skips_both_historical_stale_candidates(
    delete_succeeds: bool,
) -> None:
    candidate = walk(*SEALED, *CANDIDATE)
    interrupted = walk(
        *(EVICT if delete_succeeds else (*EVICT[:2], "retention.delete_error")),
        start=candidate,
    )
    safe = walk("recovery.commit_skip", start=interrupted)
    assert safe.catalog == (None if delete_succeeds else "deleting")
    assert safe.directory == ("missing" if delete_succeeds else "live")
    assert violation(safe) is None
    once = recover_quiescent(safe)
    twice = recover_quiescent(once)
    assert (once.catalog, once.directory) == (None, "missing")
    assert observation(once) == observation(twice)
    stale = walk("recovery.stale_commit", start=interrupted, mutation="stale_upsert")
    assert violation(stale) == (
        ("catalog.directory", "live", "missing")
        if delete_succeeds
        else ("catalog.deletion_intent", "deleting or absent", "complete")
    )
    # The historical OSError branch loses its deletion intent permanently.
    old_once = recover_quiescent(stale)
    old_twice = recover_quiescent(old_once)
    assert old_twice.catalog == (None if delete_succeeds else "complete")


def test_reader_can_open_deleting_after_failed_removal_but_recovery_cannot_upsert() -> (
    None
):
    gap = walk(*SEALED, *CANDIDATE[:2], *EVICT[:2], "retention.delete_error")
    held = walk("reader.admit", "recovery.read", start=gap)
    assert held.catalog == "deleting"
    assert violation(held) is None
    assert "retention.exclusive" not in dict(transitions(held))
    skipped = walk(
        "recovery.read_release", "recovery.commit_skip", "reader.release", start=held
    )
    assert recover_quiescent(skipped).catalog is None


def test_pre_reader_gap_rejects_vanished_session() -> None:
    gap = walk(*SEALED, *CANDIDATE[:2], *EVICT)
    skipped = walk("recovery.read_missing", start=gap)
    assert skipped.directory == "missing" and skipped.catalog is None


@pytest.mark.parametrize("cut", [2, 4])
def test_stable_handle_cannot_read_or_commit_same_name_successor(cut: int) -> None:
    old = walk(*SEALED, *CANDIDATE[:cut], *EVICT, "successor.pending", deep=True)
    successor = walk(*SEALED, start=old)
    label = "recovery.read_missing" if cut == 2 else "recovery.commit_skip"
    skipped = walk(label, start=successor)
    assert skipped.catalog == "complete"
    assert skipped.inode != skipped.handle
    assert violation(skipped) is None


@pytest.mark.parametrize("cut", range(1, 5))
def test_durable_retention_cuts_converge_after_owner_crash(cut: int) -> None:
    lost = walk(*SEALED, *EVICT[:cut], "retention.crash")
    if cut == 3:
        actions = dict(transitions(lost))
        assert "retention.exclusive" not in actions
        pruned = walk("recovery.prune", start=lost)
        assert pruned.catalog is None and pruned.directory == "missing"
        assert not pruned.exclusive and not pruned.directory_owned
    recovered = recover_quiescent(lost)
    # Before intent commit, retention has not promised deletion.
    assert (recovered.directory, recovered.catalog) == (
        ("live", "complete") if cut == 1 else ("missing", None)
    )
    assert observation(recover_quiescent(recovered)) == observation(recovered)


def test_markerless_deletion_retains_independent_directory_ownership() -> None:
    markerless = walk(*SEALED, *EVICT[:2], "retention.unlink_marker")
    assert markerless.directory_owned and not markerless.marker_present
    assert "reader.admit" not in dict(transitions(markerless))
    assert "recovery.probe" not in dict(transitions(markerless))
    interrupted = walk("retention.crash", start=markerless)
    resumed = walk("retention.exclusive", start=interrupted)
    assert resumed.directory_owned and resumed.exclusive == ""
    assert "reader.admit" not in dict(transitions(resumed))
    assert "recovery.probe" not in dict(transitions(resumed))
    assert recover_quiescent(interrupted).directory == "missing"


def test_checked_catalog_commit_keeps_exclusive_until_commit_finishes() -> None:
    held = walk(*SEALED, *CANDIDATE, "recovery.reacquire")
    for state in (held, walk("recovery.commit", start=held)):
        actions = dict(transitions(state))
        assert "retention.exclusive" not in actions
        assert "reader.admit" not in actions
    released = walk("recovery.commit", "recovery.unlock", start=held)
    assert "retention.exclusive" in dict(transitions(released))


@pytest.mark.parametrize("cut", range(3))
def test_uncommitted_quarantine_keeps_initial_exclusive_probe(cut: int) -> None:
    held = walk(*SEALED[:cut], "writer.crash", "recovery.probe")
    quarantined = walk("recovery.quarantine", start=held)
    for state in (held, quarantined):
        assert state.exclusive == "recovery"
        assert not state.candidate
        actions = dict(transitions(state))
        assert "recovery.probe_release" not in actions
        assert "recovery.read" not in actions
        assert "recovery.reacquire" not in actions
        assert "reader.admit" not in actions
        assert "retention.exclusive" not in actions
    released = walk("recovery.unlock", start=quarantined)
    assert (released.directory, released.catalog) == ("quarantine", "quarantined")
    assert not released.exclusive


def test_rejected_read_cannot_quarantine_markerless_deletion_intent() -> None:
    gap = walk(
        *SEALED,
        *CANDIDATE[:2],
        *EVICT[:2],
        "retention.unlink_marker",
        "retention.crash",
    )
    rejected = walk("recovery.read_reject", start=gap)
    assert not rejected.candidate
    assert "recovery.reacquire" not in dict(transitions(rejected))
    skipped = walk("recovery.commit_skip", start=rejected)
    assert (skipped.directory, skipped.catalog) == ("live", "deleting")
    assert recover_quiescent(skipped).catalog is None


def test_ordered_partial_refinement_accepts_stutters_and_failure_cleanup() -> None:
    rows: list[Mapping[str, object]] = [
        dict(marker="P", owner=True),
        dict(manifest=True, owner=True),
        dict(catalog="complete", marker="P"),
        dict(catalog="complete", marker="P"),
        dict(manifest=False, owner=True),
        dict(owner=False, marker="P"),
        dict(catalog="quarantined", directory=False),
    ]
    validate_observations(rows)
    validate_observations(
        [
            dict(marker="C", owner=True, catalog="incomplete"),
            dict(marker="C", owner=False),
        ],
        complete=False,
    )


@pytest.mark.parametrize(
    "rows",
    [
        [dict(marker="P", owner=False), dict(marker="C")],
        [dict(marker="C", owner=False), dict(owner=True)],
        [dict(marker="C"), dict(manifest=False, directory=True)],
        [dict(catalog="quarantined"), dict(catalog="complete")],
    ],
)
def test_refinement_rejects_illegal_order_instead_of_repairing(rows) -> None:
    with pytest.raises(RefinementError) as caught:
        validate_observations(rows)
    assert caught.value.index == 1
    assert caught.value.fields == rows[1]


def test_seeded_paths_preserve_each_scheduled_cut() -> None:
    paths = sample_paths(seed=81, deep=DEEP)
    for path in paths:
        # Both completeness profiles share the scheduler/lock semantics.
        for complete in (False, True):
            state = State(complete=complete)
            for label in path:
                state = walk(label, start=state, deep=DEEP)
                assert violation(state) is None
