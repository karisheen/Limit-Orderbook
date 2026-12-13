"""Synthetic publication traces over real files, SQLite and advisory ownership.

The seams only observe or interrupt existing operations; no marker is forged and
no crash copy stands in for an owner dying. Process exit is not power-loss proof.
"""

import asyncio
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from src.workstation import recording
from src.workstation.recording import (
    RecordingError,
    RecordingReader,
    recover_recordings,
)
from tests.test_recording import fixture_message, fixture_stream, recorder_at


BOUNDARIES = ("pre-manifest", "post-manifest", "catalog-before-C", "published-owned")
DEEP = os.environ.get("PHASE3_DEEP") == "1"
PROFILES = (False, True) if DEEP else (False,)
MODES = ((True, False), (True, True), (False, False), (False, True))


def _observe(root, label):
    path = root / "synthetic-session"
    marker = path / ".active-v3"
    owned = False
    inode = None
    status = None
    if marker.exists():
        status = marker.read_bytes().decode("ascii")
        stat = marker.stat()
        inode = [stat.st_dev, stat.st_ino]
        with marker.open("rb") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                owned = True
    with closing(sqlite3.connect(root / "catalog.sqlite3")) as db:
        row = db.execute(
            "SELECT path,state FROM sessions WHERE session_id='synthetic-session'"
        ).fetchone()
    manifest = path / "manifest.json"
    index = path / "index.sqlite3"
    counts = None
    # Read only after the writer's sealing boundary; do not inspect its live index.
    if label != "initialized" and index.exists():
        with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True)) as db:
            counts = [
                db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in ("raw", "batches", "checkpoints")
            ]
    admissions = []
    for verify, allow in MODES:
        try:
            with RecordingReader(path, verify=verify, allow_incomplete=allow):
                admissions.append("admitted")
        except (RecordingError, FileNotFoundError):
            admissions.append("rejected")
    return {
        "label": label,
        "projection": {
            "marker": status,
            "catalog": "pending"
            if row and row[1] == "active"
            else row[1]
            if row
            else None,
            "manifest": manifest.exists(),
            "owner": owned,
            "directory": path.is_dir(),
        },
        "catalog_path": row[0] if row else None,
        "manifest_complete": json.loads(manifest.read_bytes())["complete"]
        if manifest.exists()
        else None,
        "inode": inode,
        "counts": counts,
        "files": sorted(
            str(p.relative_to(path)) for p in path.rglob("*") if p.is_file()
        ),
        "admissions": admissions,
    }


def _drive(root, cut=None, crash=False, incomplete=False):
    """Run real worker code, cutting only at four named finalization boundaries."""
    root = Path(root)
    recorder = recorder_at(root)
    trace = [_observe(root, "initialized")]
    raw, event = fixture_message(fixture_stream())
    recorder.append_raw(raw)
    recorder.append_events((event,))
    if incomplete:
        recorder.mark_incomplete("synthetic_source_loss")

    def boundary(label):
        trace.append(_observe(root, label))
        # Recovery must not rename a live owner, including a C-marked owner.
        assert recover_recordings(root) == ()
        if label == cut:
            if crash:
                print(json.dumps(trace), flush=True)
                os._exit(73)
            raise OSError("synthetic publication cut: " + label)

    atomic = recording._atomic
    capture_marker = recording._capture_marker
    finish = recording.Recorder._finish

    def sealing(path, payload):
        if path.name != "manifest.json":
            return atomic(path, payload)
        boundary("pre-manifest")
        atomic(path, payload)
        boundary("post-manifest")

    def catalog_committed(path, handle=None):
        marker = capture_marker(path, handle)
        if handle is recorder._active:
            boundary("catalog-before-C")
        return marker

    def published(owner):
        finish(owner)
        if owner is recorder and owner._published:
            boundary("published-owned")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(recording, "_atomic", sealing)
        patch.setattr(recording, "_capture_marker", catalog_committed)
        patch.setattr(recording.Recorder, "_finish", published)
        result = asyncio.run(recorder.finalize())
    assert not recorder._thread.is_alive(), "bounded synthetic worker did not exit"
    trace.append(_observe(root, "owner-released"))
    if cut is not None:
        assert not result.complete
        assert "finalization_failed:OSError" in result.incomplete_reasons
        assert recorder.health.terminal_failure
    else:
        assert result.complete is not incomplete
        assert result.incomplete_reasons == (
            ("synthetic_source_loss",) if incomplete else ()
        )
    return trace


def _assert_refinement(trace, *, incomplete=False):
    from tools.publication_model import validate_observations

    try:
        validate_observations(
            (row["projection"] for row in trace), complete=not incomplete
        )
    except AssertionError as exc:
        raise AssertionError(
            [(row["label"], row["projection"]) for row in trace]
        ) from exc


def _assert_sealed_prefix(trace):
    inode = trace[0]["inode"]
    for row in trace:
        if row["projection"]["directory"]:
            assert row["inode"] == inode, row["label"]
        if row["label"] in BOUNDARIES:
            assert row["counts"] == [1, 1, 1], row["label"]
            assert row["projection"]["owner"] is True, row["label"]
            assert row["admissions"] == ["rejected"] * 4, row["label"]
            assert "index.sqlite3" in row["files"]
            assert not any(name.endswith(".partial") for name in row["files"])
            assert any(name.startswith("raw/") for name in row["files"])
            assert any(name.endswith(".parquet") for name in row["files"])
    for label, marker, catalog, manifest in (
        ("pre-manifest", "P", "pending", False),
        ("post-manifest", "P", "pending", True),
        ("catalog-before-C", "P", None, True),
        ("published-owned", "C", None, True),
    ):
        for row in trace:
            if row["label"] == label:
                actual = row["projection"]
                assert (actual["marker"], actual["manifest"]) == (marker, manifest)
                assert actual["catalog"] == (
                    catalog
                    or ("complete" if row["manifest_complete"] else "incomplete")
                )


def _assert_committed(root, incomplete):
    path = root / "synthetic-session"
    raw, event = fixture_message(fixture_stream())
    with RecordingReader(path, allow_incomplete=incomplete) as reader:
        assert reader.manifest.complete is not incomplete
        assert reader.manifest.incomplete_reasons == (
            ("synthetic_source_loss",) if incomplete else ()
        )
        assert list(reader.iter_raw()) == [raw]
        (batch,) = reader.iter_batches()
        assert (batch.delivery_index, batch.events) == (1, (event,))
        (checkpoint,) = reader.iter_checkpoints()
        assert checkpoint.delivery_index == 1
        assert checkpoint.observer_state


def _recover_twice(root, trace, *, committed, incomplete=False):
    before = trace[-1]
    if committed:
        assert before["projection"]["marker"] == "C"
        assert before["admissions"] == (
            ["rejected", "admitted", "rejected", "admitted"]
            if incomplete
            else ["admitted"] * 4
        )
        assert recover_recordings(root) == ()
        _assert_committed(root, incomplete)
    else:
        assert before["projection"]["marker"] == "P"
        assert before["admissions"] == ["rejected"] * 4
        (quarantined,) = recover_recordings(root)
        assert quarantined.parent == root
        assert (quarantined / ".active-v3").read_bytes() == b"P"
        assert (
            sorted(
                str(p.relative_to(quarantined))
                for p in quarantined.rglob("*")
                if p.is_file()
            )
            == before["files"]
        )
        for verify, allow in MODES:
            with pytest.raises((RecordingError, FileNotFoundError)):
                RecordingReader(quarantined, verify=verify, allow_incomplete=allow)
    trace.append(_observe(root, "recovered"))
    first = trace[-1]
    assert first["projection"]["catalog"] == (
        ("incomplete" if incomplete else "complete") if committed else "quarantined"
    )
    assert recover_recordings(root) == ()
    trace.append(_observe(root, "recovered-again"))
    assert trace[-1] | {"label": first["label"]} == first
    if committed:
        _assert_committed(root, incomplete)
    _assert_refinement(trace, incomplete=incomplete)


@pytest.mark.parametrize("incomplete", (False, True))
def test_publication_trace_separates_completeness_from_admission(tmp_path, incomplete):
    trace = _drive(tmp_path, incomplete=incomplete)
    assert [row["label"] for row in trace] == [
        "initialized",
        *BOUNDARIES,
        "owner-released",
    ]
    _assert_sealed_prefix(trace)
    _recover_twice(tmp_path, trace, committed=True, incomplete=incomplete)


@pytest.mark.parametrize("cut", BOUNDARIES[:3])
@pytest.mark.parametrize("incomplete", PROFILES)
def test_finalization_error_trace_never_admits_failed_prefix(tmp_path, cut, incomplete):
    trace = _drive(tmp_path, cut=cut, incomplete=incomplete)
    _assert_sealed_prefix(trace)
    released = trace[-1]["projection"]
    assert released["owner"] is False
    assert released["manifest"] is False
    assert released["catalog"] == (
        ("incomplete" if incomplete else "complete")
        if cut == "catalog-before-C"
        else "pending"
    )
    _recover_twice(tmp_path, trace, committed=False, incomplete=incomplete)


@pytest.mark.parametrize("cut", BOUNDARIES)
@pytest.mark.parametrize("incomplete", PROFILES)
def test_process_owner_loss_trace_preserves_publication_decision(
    tmp_path, cut, incomplete
):
    # Abrupt exit skips Python finally blocks and releases the real process locks.
    # communicate's timeout bounds failure; no sleeps or timestamp race selects a cut.
    command = (
        "from tests.test_recording_publication_faults import _drive; "
        "import sys; _drive(sys.argv[1], sys.argv[2], True, sys.argv[3] == '1')"
    )
    result = subprocess.run(
        [sys.executable, "-c", command, str(tmp_path), cut, str(int(incomplete))],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 73, result.stdout + result.stderr
    trace = json.loads(result.stdout)
    assert trace[-1]["label"] == cut
    _assert_sealed_prefix(trace)
    trace.append(_observe(tmp_path, "owner-lost"))
    assert trace[-1]["projection"]["owner"] is False
    assert trace[-1]["projection"]["manifest"] is (cut != "pre-manifest")
    if cut != "pre-manifest":
        assert trace[-1]["manifest_complete"] is not incomplete
    _recover_twice(
        tmp_path, trace, committed=cut == "published-owned", incomplete=incomplete
    )
