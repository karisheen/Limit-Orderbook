"""Synthetic recovery/retention schedules using real flock and SQLite ownership.

Named threads pause at real ownership, directory and publication boundaries.
Recorder startup, verification, deletion locks and all catalog commits run
normally. Copy this standalone module beside historical
``src`` to run the same negative controls; it needs no new production helpers.
These schedules model process interleavings, not power-loss durability.
"""

import asyncio
from contextlib import closing, contextmanager
import fcntl
import os
from pathlib import Path
import sqlite3
import threading
import time

import pytest

from src.workstation import recording
from src.workstation.recording import (
    Recorder,
    RecorderLimits,
    RecordingError,
    RecordingReader,
    recover_recordings,
)


_DEADLINE = 15.0
_COMPLETENESS = (True, False) if os.environ.get("PHASE3_DEEP") == "1" else (True,)


def _seal(
    root,
    session="victim",
    *,
    complete=True,
    limits=RecorderLimits(),
    clock="synthetic-clock",
):
    recorder = Recorder(
        root,
        session_id=session,
        clock_id=clock,
        provenance="synthetic recovery ownership schedule",
        license="CC0-1.0",
        limits=limits,
    )
    if not complete:
        recorder.mark_incomplete("synthetic_gap")
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete is complete, manifest.incomplete_reasons
    return recorder.path, manifest


def _rows(root):
    # Fresh independent connections observe committed state, not recovery's
    # transaction or a mocked catalog. Close explicitly, including on failure.
    with closing(sqlite3.connect(root / "catalog.sqlite3", timeout=2)) as db:
        return tuple(
            db.execute(
                "SELECT session_id,path,state,created_ns,bytes "
                "FROM sessions ORDER BY session_id"
            )
        )


def _snapshot(root):
    return _rows(root), tuple(sorted(p.name for p in root.iterdir() if p.is_dir()))


def _states(snapshot):
    return tuple(row[:3] for row in snapshot[0])


def _verify(path, manifest):
    with RecordingReader(path, verify=True, allow_incomplete=True) as reader:
        assert reader.manifest == manifest
        assert tuple(reader.iter_raw()) == ()
        assert tuple(reader.iter_batches()) == ()
        assert tuple(reader.iter_checkpoints()) == ()
    assert (path / ".active-v3").read_bytes() == b"C"


def _capture_bytes(path):
    return {
        child.relative_to(path): child.read_bytes()
        for child in path.rglob("*")
        if child.is_file()
    }


def _assert_exclusive_owner(path):
    descriptor = os.open(path, os.O_RDONLY)
    try:
        with pytest.raises(BlockingIOError):
            fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
    finally:
        os.close(descriptor)


@contextmanager
def _paused_recovery(root, victim, monkeypatch, boundary):
    """Bound every wait; release and join even when the controller assertion fails."""
    reached, release = threading.Event(), threading.Event()
    errors, results = [], []
    expires = time.monotonic() + _DEADLINE

    def remaining():
        return max(0.0, expires - time.monotonic())

    def pause(path):
        if (
            threading.current_thread() is thread
            and Path(path) == victim
            and not reached.is_set()
        ):
            reached.set()
            if not release.wait(remaining()):
                raise AssertionError(f"recovery release deadline at {boundary}")

    original_close = RecordingReader.close
    original_init = RecordingReader.__init__
    original_safe = recording._safe

    def close(reader):
        original_close(reader)  # Never pause while recovery's reader owns flock.
        pause(reader.path)

    def initialize(reader, path, *args, **kwargs):
        pause(path)  # Recovery has unlocked its original handle, not opened a reader.
        original_init(reader, path, *args, **kwargs)

    def safe(base, relative):
        path = original_safe(base, relative)
        pause(path)  # First victim path follows the real deletion-intent SELECT.
        return path

    def run():
        try:
            results.append(recover_recordings(root))
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=run, name="synthetic-recovery-R", daemon=True)

    def resume(before_join=None):
        release.set()
        if before_join is not None:
            before_join()
        thread.join(remaining())
        assert not thread.is_alive(), f"recovery join deadline at {boundary}"
        if errors:
            raise AssertionError(f"recovery failed at {boundary}") from errors[0]
        assert results == [()], "stale recovery must neither raise nor quarantine"

    with monkeypatch.context() as patch:
        if boundary == "after_close":
            patch.setattr(RecordingReader, "close", close)
        elif boundary == "before_reader":
            patch.setattr(RecordingReader, "__init__", initialize)
        else:
            assert boundary == "retention_path"
            patch.setattr(recording, "_safe", safe)
        thread.start()
        try:
            assert reached.wait(remaining()), f"recovery pause deadline at {boundary}"
            yield resume
        finally:
            # Patches remain installed until the worker exits; other readers and
            # successor startup are never paused because thread identity differs.
            resume()


@pytest.mark.parametrize("complete", _COMPLETENESS)
@pytest.mark.parametrize("boundary", ("after_close", "before_reader"))
@pytest.mark.parametrize("interrupted", (False, True), ids=("removed", "deleting"))
def test_recovery_cannot_resurrect_retention(
    tmp_path, monkeypatch, complete, boundary, interrupted
):
    victim, victim_manifest = _seal(tmp_path, complete=complete)
    _verify(victim, victim_manifest)
    original_manifest = (victim / "manifest.json").read_bytes()
    original_marker = (victim / ".active-v3").stat()
    limits = RecorderLimits(retention_max_sessions=1)
    removal_calls = []
    original_rmtree = recording.shutil.rmtree

    def remove(path, *args, **kwargs):
        if Path(path) == victim:
            # Retention has acquired its actual exclusive lock and committed the
            # intent before entering rmtree. An independent connection proves it.
            removal_calls.append(_snapshot(tmp_path))
            assert _states(removal_calls[-1]) == (("victim", "victim", "deleting"),)
            if interrupted:
                raise OSError("synthetic rmtree interruption before unlink")
        return original_rmtree(path, *args, **kwargs)

    with _paused_recovery(tmp_path, victim, monkeypatch, boundary) as resume:
        with monkeypatch.context() as patch:
            patch.setattr(recording.shutil, "rmtree", remove)
            if interrupted:
                with pytest.raises(OSError, match="synthetic rmtree interruption"):
                    Recorder(
                        tmp_path,
                        session_id="successor",
                        clock_id="synthetic-clock",
                        limits=limits,
                    )
                assert not (tmp_path / "successor").exists()
                assert (victim / "manifest.json").read_bytes() == original_manifest
                assert os.path.samestat(original_marker, (victim / ".active-v3").stat())
                successor = None
            else:
                successor, successor_manifest = _seal(
                    tmp_path, "successor", limits=limits
                )
                assert not victim.exists()
        assert len(removal_calls) == 1
        at_retention = _snapshot(tmp_path)
        resume()
        after_resume = _snapshot(tmp_path)

    # Observe both recovery passes before asserting the stale-write invariant.
    # Historical completed deletion repairs its ghost row on pass one; historical
    # interrupted deletion stays complete with intact files through BOTH passes.
    passes = []
    for _ in range(2):
        assert recover_recordings(tmp_path) == ()
        passes.append(_snapshot(tmp_path))

    if interrupted:
        expected = (("victim", "victim", "deleting"),)
        assert _states(at_retention) == expected
        assert _states(after_resume) == expected, (
            "stale R resurrected deleting as finalized"
        )
        assert after_resume[1] == ("victim",)
        assert passes == [((), ()), ((), ())], "deletion intent did not converge twice"
        # The interrupted constructor never made a successor; retry publicly only
        # after observing intent reconciliation, rather than masking it by retention.
        successor, successor_manifest = _seal(tmp_path, "successor", limits=limits)
    else:
        expected = (("successor", "successor", "complete"),)
        assert _states(at_retention) == expected
        assert _states(after_resume) == expected, (
            "stale R reinserted a row without files"
        )
        assert after_resume[1] == ("successor",)
        assert passes == [after_resume, after_resume]
    assert not victim.exists()
    _verify(successor, successor_manifest)
    assert _states(_snapshot(tmp_path)) == (("successor", "successor", "complete"),)


@pytest.mark.parametrize("complete", _COMPLETENESS)
def test_new_reader_fences_recovery_catalog_repair(tmp_path, monkeypatch, complete):
    victim, manifest = _seal(tmp_path, complete=complete)
    with closing(sqlite3.connect(tmp_path / "catalog.sqlite3")) as db:
        db.execute("DELETE FROM sessions WHERE session_id='victim'")
        db.commit()
    # A missing derived row is repairable, but not while a NEW reader owns the
    # shared lock acquired after R released its own verified reader.
    with _paused_recovery(tmp_path, victim, monkeypatch, "after_close") as resume:
        with RecordingReader(victim, allow_incomplete=True) as reader:
            resume()
            assert _rows(tmp_path) == (), (
                "recovery wrote while a new reader held ownership"
            )
            assert reader.manifest == manifest
            reader.verify()
    assert recover_recordings(tmp_path) == ()
    repaired = _snapshot(tmp_path)
    assert _states(repaired) == (
        ("victim", "victim", "complete" if complete else "incomplete"),
    )
    assert recover_recordings(tmp_path) == ()
    assert _snapshot(tmp_path) == repaired
    _verify(victim, manifest)


@pytest.mark.parametrize("complete", _COMPLETENESS)
@pytest.mark.parametrize("damage", ("missing", "stale"))
def test_uncontended_recovery_still_repairs_valid_catalog(tmp_path, complete, damage):
    victim, manifest = _seal(tmp_path, complete=complete)
    # Root catalog is derived metadata, unlike the immutable session index.
    # Exercise genuine SQLite damage without replacing production catalog helpers.
    with closing(sqlite3.connect(tmp_path / "catalog.sqlite3")) as db:
        if damage == "missing":
            db.execute("DELETE FROM sessions WHERE session_id='victim'")
        else:
            db.execute(
                "UPDATE sessions SET state=?,created_ns='0',bytes=0 "
                "WHERE session_id='victim'",
                ("incomplete" if complete else "complete",),
            )
        db.commit()
    before_files = {
        path.relative_to(victim): path.read_bytes()
        for path in victim.rglob("*")
        if path.is_file()
    }
    for _ in range(2):
        assert recover_recordings(tmp_path) == ()
        assert _rows(tmp_path) == (
            (
                "victim",
                "victim",
                "complete" if complete else "incomplete",
                str(manifest.created_wall_ns),
                sum(len(data) for data in before_files.values()),
            ),
        )
        assert {
            path.relative_to(victim): path.read_bytes()
            for path in victim.rglob("*")
            if path.is_file()
        } == before_files
    _verify(victim, manifest)


def test_transient_reader_lock_contention_is_not_corruption(tmp_path, monkeypatch):
    victim, manifest = _seal(tmp_path)
    before = _snapshot(tmp_path)
    contended, peer_released = threading.Event(), threading.Event()
    original_flock = fcntl.flock
    controller = threading.current_thread()

    def flock(handle, operation):
        try:
            return original_flock(handle, operation)
        except BlockingIOError:
            if (
                threading.current_thread() is not controller
                and threading.current_thread().name == "synthetic-recovery-R"
                and operation == fcntl.LOCK_SH | fcntl.LOCK_NB
            ):
                contended.set()
                assert peer_released.wait(_DEADLINE), "peer release deadline"
            raise  # Preserve the actual kernel contention, never synthesize it.

    with _paused_recovery(tmp_path, victim, monkeypatch, "before_reader") as resume:
        with (victim / ".active-v3").open("rb") as peer:
            original_flock(peer, fcntl.LOCK_EX | fcntl.LOCK_NB)

            def release_peer():
                try:
                    assert contended.wait(_DEADLINE), "shared contention deadline"
                finally:
                    original_flock(peer, fcntl.LOCK_UN)
                    peer_released.set()

            with monkeypatch.context() as patch:
                patch.setattr(recording.fcntl, "flock", flock)
                resume(release_peer)
    assert _snapshot(tmp_path) == before, "healthy session quarantined after contention"
    for _ in range(2):
        assert recover_recordings(tmp_path) == ()
        assert _snapshot(tmp_path) == before
    _verify(victim, manifest)


def test_stale_deletion_snapshot_cannot_remove_reused_session_id(tmp_path, monkeypatch):
    victim, old_manifest = _seal(tmp_path, "repeated")

    def interrupted_removal(path):
        assert Path(path) == victim
        raise OSError("synthetic deletion intent before unlink")

    with monkeypatch.context() as patch:
        patch.setattr(recording.shutil, "rmtree", interrupted_removal)
        with pytest.raises(OSError, match="synthetic deletion intent"):
            Recorder(
                tmp_path,
                session_id="successor",
                clock_id="synthetic-clock",
                limits=RecorderLimits(retention_max_sessions=1),
            )
    assert _states(_snapshot(tmp_path)) == (("repeated", "repeated", "deleting"),)

    # Pause after the SELECT of the old intent, before opening its ownership inode.
    # Public recovery finishes deletion; a public writer then legitimately reuses
    # the identifier. A stale SELECT cannot authorize deleting this new capture.
    with _paused_recovery(tmp_path, victim, monkeypatch, "retention_path") as resume:
        assert recover_recordings(tmp_path) == ()
        assert _snapshot(tmp_path) == ((), ())
        replacement, manifest = _seal(
            tmp_path, "repeated", clock="synthetic-replacement-clock"
        )
        assert manifest.clock_id != old_manifest.clock_id
        _verify(replacement, manifest)
        published = _snapshot(tmp_path)
        resume()
        after_resume = _snapshot(tmp_path)
    passes = []
    for _ in range(2):
        assert recover_recordings(tmp_path) == ()
        passes.append(_snapshot(tmp_path))
    assert after_resume == published, (
        "stale deletion intent removed a new published owner"
    )
    assert passes == [published, published]
    _verify(replacement, manifest)


@pytest.mark.parametrize("owner", ("recovery", "retention"))
def test_markerless_deletion_stays_owned_until_removal_finishes(
    tmp_path, monkeypatch, owner
):
    victim, old_manifest = _seal(tmp_path, "repeated")
    limits = RecorderLimits(retention_max_sessions=1)
    original_rmtree = recording.shutil.rmtree

    if owner == "recovery":

        def interrupt(path):
            assert Path(path) == victim
            (victim / ".active-v3").unlink()
            raise OSError("synthetic markerless deletion interruption")

        with monkeypatch.context() as patch:
            patch.setattr(recording.shutil, "rmtree", interrupt)
            with pytest.raises(OSError, match="synthetic markerless deletion"):
                Recorder(
                    tmp_path,
                    session_id="successor",
                    clock_id="synthetic-clock",
                    limits=limits,
                )

    reached, release = threading.Event(), threading.Event()
    errors, results = [], []
    expires = time.monotonic() + _DEADLINE

    def remaining():
        return max(0.0, expires - time.monotonic())

    def remove(path, *args, **kwargs):
        if Path(path) == victim:
            assert threading.current_thread() is thread, (
                "peer recovery entered rmtree while markerless deletion was owned"
            )
            if owner == "retention":
                (victim / ".active-v3").unlink()
            assert not (victim / ".active-v3").exists()
            assert _states(_snapshot(tmp_path)) == (
                ("repeated", "repeated", "deleting"),
            )
            reached.set()
            assert release.wait(remaining()), "markerless removal release deadline"
        return original_rmtree(path, *args, **kwargs)

    def run():
        try:
            if owner == "recovery":
                results.append(recover_recordings(tmp_path))
            else:
                results.append(_seal(tmp_path, "successor", limits=limits))
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=run, name="synthetic-deletion-R1", daemon=True)
    with monkeypatch.context() as patch:
        patch.setattr(recording.shutil, "rmtree", remove)
        thread.start()
        try:
            assert reached.wait(remaining()), "markerless removal entry deadline"
            # R2 is public and real. It must skip the live directory lease rather
            # than reach rmtree just because the ownership marker is already gone.
            assert recover_recordings(tmp_path) == ()
            assert victim.is_dir()
            assert _states(_snapshot(tmp_path)) == (
                ("repeated", "repeated", "deleting"),
            )
        finally:
            release.set()
            thread.join(remaining())
            assert not thread.is_alive(), "markerless deletion join deadline"
        if errors:
            raise AssertionError("markerless deletion owner failed") from errors[0]

    assert not victim.exists()
    if owner == "recovery":
        assert results == [()]
        assert _snapshot(tmp_path) == ((), ())
    else:
        assert len(results) == 1
        _verify(*results[0])
        assert _states(_snapshot(tmp_path)) == (("successor", "successor", "complete"),)
    replacement, manifest = _seal(
        tmp_path, "repeated", clock="synthetic-after-markerless-deletion"
    )
    assert manifest.clock_id != old_manifest.clock_id
    _verify(replacement, manifest)
    published = _snapshot(tmp_path)
    for _ in range(2):
        assert recover_recordings(tmp_path) == ()
        assert _snapshot(tmp_path) == published
    _verify(replacement, manifest)


def test_pending_quarantine_cannot_overwrite_reused_session_id(tmp_path, monkeypatch):
    old = Recorder(tmp_path, session_id="repeated", clock_id="synthetic-old-clock")
    original_marker = recording._capture_marker
    cuts = []

    def fail_before_publication(path, handle=None):
        marker = original_marker(path, handle)
        if handle is old._active:
            # The real public writer has committed its finalized catalog row,
            # but has not published C. No marker or catalog state is fabricated.
            assert _states(_snapshot(tmp_path)) == (
                ("repeated", "repeated", "complete"),
            )
            _assert_exclusive_owner(path / ".active-v3")
            cuts.append(path)
            raise OSError("synthetic catalog-before-publication interruption")
        return marker

    with monkeypatch.context() as patch:
        patch.setattr(recording, "_capture_marker", fail_before_publication)
        failed = asyncio.run(old.finalize())
    assert cuts == [old.path]
    assert not old._thread.is_alive()
    assert not failed.complete
    assert "finalization_failed:OSError" in failed.incomplete_reasons
    assert (old.path / ".active-v3").read_bytes() == b"P"
    old_files = _capture_bytes(old.path)
    old_directory = old.path.stat()
    old_marker = (old.path / ".active-v3").stat()
    old_rows = _rows(tmp_path)

    renamed, release = threading.Event(), threading.Event()
    destinations: list[Path] = []
    results, errors = [], []
    original_replace = os.replace

    def replace(source, destination, *args, **kwargs):
        result = original_replace(source, destination, *args, **kwargs)
        if threading.current_thread() is recovery and Path(source) == old.path:
            destinations.append(Path(destination))
            renamed.set()
            assert release.wait(_DEADLINE), "quarantine catalog release deadline"
        return result

    def run():
        try:
            results.append(recover_recordings(tmp_path))
        except BaseException as exc:
            errors.append(exc)

    recovery = threading.Thread(target=run, name="synthetic-quarantine-R", daemon=True)
    replacement = None
    with monkeypatch.context() as patch:
        patch.setattr(recording.os, "replace", replace)
        recovery.start()
        try:
            assert renamed.wait(_DEADLINE), "real quarantine rename deadline"
            (quarantine,) = destinations
            assert not old.path.exists()
            assert os.path.samestat(old_directory, quarantine.stat())
            assert os.path.samestat(old_marker, (quarantine / ".active-v3").stat())
            _assert_exclusive_owner(quarantine / ".active-v3")
            assert _capture_bytes(quarantine) == old_files
            assert _rows(tmp_path) == old_rows

            # A second real recovery removes the missing finalized row. The
            # original quarantine owner still holds only the renamed old inode.
            assert recover_recordings(tmp_path) == ()
            assert _snapshot(tmp_path) == ((), (quarantine.name,))
            replacement = Recorder(
                tmp_path,
                session_id="repeated",
                clock_id="synthetic-quarantine-replacement",
            )
            assert not os.path.samestat(old_directory, replacement.path.stat())
            assert not os.path.samestat(
                old_marker, (replacement.path / ".active-v3").stat()
            )
            assert (replacement.path / ".active-v3").read_bytes() == b"P"
            _assert_exclusive_owner(replacement.path / ".active-v3")
            active = _rows(tmp_path)
            assert active == (
                ("repeated", "repeated", "active", str(replacement.created_wall_ns), 0),
            )
            release.set()
            recovery.join(_DEADLINE)
            assert not recovery.is_alive(), "quarantine recovery join deadline"
            assert not errors, errors
            assert results == [(quarantine,)]
            assert _rows(tmp_path) == active, (
                "old quarantine update overwrote the replacement generation"
            )
            assert _capture_bytes(quarantine) == old_files
            _assert_exclusive_owner(replacement.path / ".active-v3")
        finally:
            release.set()
            recovery.join(_DEADLINE)
            if replacement is not None:
                manifest = asyncio.run(replacement.finalize())
                assert not replacement._thread.is_alive(), (
                    "replacement cleanup deadline"
                )
            assert not recovery.is_alive(), "quarantine cleanup join deadline"

    _verify(replacement.path, manifest)
    replacement_files = _capture_bytes(replacement.path)
    published = _snapshot(tmp_path)
    assert published == (
        (
            (
                "repeated",
                "repeated",
                "complete",
                str(manifest.created_wall_ns),
                sum(map(len, replacement_files.values())),
            ),
        ),
        tuple(sorted((quarantine.name, "repeated"))),
    )
    for _ in range(2):
        assert recover_recordings(tmp_path) == ()
        assert _snapshot(tmp_path) == published
        assert _capture_bytes(quarantine) == old_files
        assert _capture_bytes(replacement.path) == replacement_files
    with pytest.raises(FileNotFoundError):
        with RecordingReader(quarantine, verify=True, allow_incomplete=True):
            pass
    _verify(replacement.path, manifest)


def test_constructor_directory_lease_refusal_cleans_new_markerless_directory(
    tmp_path, monkeypatch
):
    victim = tmp_path / "repeated"
    original_mkdir = Path.mkdir
    peers: list[int] = []
    created: list[Recorder] = []

    def mkdir(path, *args, **kwargs):
        result = original_mkdir(path, *args, **kwargs)
        if path == victim:
            # Take a separate, real kernel lease only after this constructor
            # creates its directory. No marker, catalog row or error is faked.
            assert not (victim / ".active-v3").exists()
            descriptor = os.open(victim, os.O_RDONLY)
            peers.append(descriptor)
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return result

    try:
        with monkeypatch.context() as patch:
            patch.setattr(Path, "mkdir", mkdir)
            with pytest.raises(
                RecordingError, match="capture directory ownership changed"
            ):
                created.append(
                    Recorder(
                        tmp_path,
                        session_id="repeated",
                        clock_id="synthetic-contended-creation",
                    )
                )
    finally:
        # The peer stays locked through the actual constructor refusal. Close
        # even on failure; historical code may instead return a live writer.
        for descriptor in peers:
            os.close(descriptor)
        for recorder in created:
            asyncio.run(recorder.finalize())
            assert not recorder._thread.is_alive(), "creation cleanup deadline"

    assert len(peers) == 1
    assert not victim.exists(), "failed admission leaked a markerless directory"
    assert _snapshot(tmp_path) == ((), ()), "failed admission left derived metadata"

    replacement, manifest = _seal(
        tmp_path, "repeated", clock="synthetic-after-contended-creation"
    )
    _verify(replacement, manifest)
    replacement_files = _capture_bytes(replacement)
    published = _snapshot(tmp_path)
    assert _states(published) == (("repeated", "repeated", "complete"),)
    for _ in range(2):
        assert recover_recordings(tmp_path) == ()
        assert _snapshot(tmp_path) == published
        assert _capture_bytes(replacement) == replacement_files
    _verify(replacement, manifest)


def test_constructor_cannot_publish_into_markerless_deletion_lease(
    tmp_path, monkeypatch
):
    victim, old_manifest = _seal(tmp_path, "repeated")
    old_directory = victim.stat()
    old_files = _capture_bytes(victim)
    old_rows = _rows(tmp_path)
    prepared, start_create = threading.Event(), threading.Event()
    constructor_boundary, continue_create = threading.Event(), threading.Event()
    old_removed, finish_old = threading.Event(), threading.Event()
    reconcile_boundary, finish_reconcile = threading.Event(), threading.Event()
    created, rejected, constructor_errors = [], [], []
    retained, retention_errors, reconciled, recovery_errors = [], [], [], []
    markerless: list[os.stat_result] = []
    original_reserve = Recorder._reserve_disk
    original_mkdir = Path.mkdir
    original_rmtree = recording.shutil.rmtree

    def reserve(recorder, amount):
        original_reserve(recorder, amount)
        if threading.current_thread() is constructor:
            prepared.set()
            assert start_create.wait(_DEADLINE), "constructor startup release deadline"

    def mkdir(path, *args, **kwargs):
        result = original_mkdir(path, *args, **kwargs)
        if threading.current_thread() is constructor and path == victim:
            assert not (path / ".active-v3").exists()
            assert not os.path.samestat(old_directory, path.stat())
            assert _states(_snapshot(tmp_path)) == (
                ("repeated", "repeated", "deleting"),
            )
            markerless.append(path.stat())
            constructor_boundary.set()
            assert continue_create.wait(_DEADLINE), "marker creation release deadline"
        return result

    def remove(path, *args, **kwargs):
        if Path(path) == victim and threading.current_thread() is retention:
            assert _capture_bytes(victim) == old_files
            _assert_exclusive_owner(victim)
            _assert_exclusive_owner(victim / ".active-v3")
            result = original_rmtree(path, *args, **kwargs)
            assert not victim.exists()
            assert _rows(tmp_path) == (
                (*old_rows[0][:2], "deleting", *old_rows[0][3:]),
            )
            old_removed.set()
            assert finish_old.wait(_DEADLINE), "old deletion release deadline"
            return result
        if Path(path) == victim and threading.current_thread() is recovery:
            # Entry follows the actual directory flock and exact intent SELECT,
            # not a synthetic lock grant or a stale mocked catalog connection.
            assert markerless
            assert os.path.samestat(markerless[0], victim.stat())
            assert not (victim / ".active-v3").exists()
            assert _states(_snapshot(tmp_path)) == (
                ("repeated", "repeated", "deleting"),
            )
            _assert_exclusive_owner(victim)
            reconcile_boundary.set()
            assert finish_reconcile.wait(_DEADLINE), (
                "new inode deletion release deadline"
            )
        return original_rmtree(path, *args, **kwargs)

    def construct():
        try:
            created.append(
                Recorder(
                    tmp_path,
                    session_id="repeated",
                    clock_id="synthetic-markerless-replacement",
                )
            )
        except RecordingError as exc:
            rejected.append(exc)
        except BaseException as exc:
            constructor_errors.append(exc)
        finally:
            # An ownership check before mkdir can prevent the dangerous
            # directory from existing at all; that is also a valid fence.
            constructor_boundary.set()

    def retain():
        try:
            retained.append(
                _seal(
                    tmp_path,
                    "successor",
                    limits=RecorderLimits(retention_max_sessions=1),
                )
            )
        except BaseException as exc:
            retention_errors.append(exc)
            old_removed.set()

    def reconcile():
        try:
            reconciled.append(recover_recordings(tmp_path))
        except BaseException as exc:
            recovery_errors.append(exc)
        finally:
            reconcile_boundary.set()

    constructor = threading.Thread(
        target=construct, name="synthetic-constructor", daemon=True
    )
    retention = threading.Thread(
        target=retain, name="synthetic-old-retention", daemon=True
    )
    recovery = threading.Thread(
        target=reconcile, name="synthetic-new-inode-recovery", daemon=True
    )
    started = []
    with monkeypatch.context() as patch:
        patch.setattr(Recorder, "_reserve_disk", reserve)
        patch.setattr(Path, "mkdir", mkdir)
        patch.setattr(recording.shutil, "rmtree", remove)
        try:
            constructor.start()
            started.append(constructor)
            assert prepared.wait(_DEADLINE), "constructor startup boundary deadline"
            assert _capture_bytes(victim) == old_files
            retention.start()
            started.append(retention)
            assert old_removed.wait(_DEADLINE), "old directory removal deadline"
            if retention_errors:
                raise AssertionError(
                    "old retention owner failed"
                ) from retention_errors[0]
            start_create.set()
            assert constructor_boundary.wait(_DEADLINE), "constructor handoff deadline"
            assert not constructor_errors, constructor_errors
            if not markerless:
                assert len(rejected) == 1
                assert not victim.exists()
                assert _states(_snapshot(tmp_path)) == (
                    ("repeated", "repeated", "deleting"),
                )

            recovery.start()
            started.append(recovery)
            assert reconcile_boundary.wait(_DEADLINE), (
                "reconciliation boundary deadline"
            )
            assert not recovery_errors, recovery_errors
            finish_old.set()
            retention.join(_DEADLINE)
            assert not retention.is_alive(), "retention completion deadline"
            assert not retention_errors, retention_errors
            assert len(retained) == 1
            _verify(*retained[0])
            assert _states(_snapshot(tmp_path)) == (
                ("successor", "successor", "complete"),
            )

            continue_create.set()
            constructor.join(_DEADLINE)
            assert not constructor.is_alive(), "constructor completion deadline"
            assert not constructor_errors, constructor_errors
            if created:
                # Historical code reaches here with a real live writer, even
                # though reconciliation still exclusively owns its directory.
                assert not rejected
                assert markerless
                assert os.path.samestat(markerless[0], victim.stat())
                _assert_exclusive_owner(victim / ".active-v3")
                live_marker = (victim / ".active-v3").stat()
                live_metadata = (victim / "session.json").read_bytes()
                live_rows = _rows(tmp_path)
            else:
                assert len(rejected) == 1

            finish_reconcile.set()
            recovery.join(_DEADLINE)
            assert not recovery.is_alive(), "reconciliation completion deadline"
            assert not recovery_errors, recovery_errors
            assert reconciled == [()]
            if created:
                assert victim.is_dir(), "old deletion removed the live replacement"
                assert os.path.samestat(live_marker, (victim / ".active-v3").stat())
                assert (victim / "session.json").read_bytes() == live_metadata
                assert _rows(tmp_path) == live_rows
                _assert_exclusive_owner(victim / ".active-v3")
            else:
                assert not victim.exists()
                assert _states(_snapshot(tmp_path)) == (
                    ("successor", "successor", "complete"),
                )
        finally:
            start_create.set()
            continue_create.set()
            finish_old.set()
            finish_reconcile.set()
            for thread in started:
                thread.join(_DEADLINE)
            for recorder in created:
                replacement_manifest = asyncio.run(recorder.finalize())
                assert not recorder._thread.is_alive(), "replacement cleanup deadline"
            assert all(not thread.is_alive() for thread in started), (
                "generation handoff cleanup join deadline"
            )

    if created:
        replacement = created[0].path
        manifest = replacement_manifest
    else:
        replacement, manifest = _seal(
            tmp_path, "repeated", clock="synthetic-after-constructor-fence"
        )
    assert manifest.clock_id != old_manifest.clock_id
    _verify(replacement, manifest)
    replacement_files = _capture_bytes(replacement)
    successor_files = _capture_bytes(retained[0][0])
    published = _snapshot(tmp_path)
    assert published[1] == ("repeated", "successor")
    assert _states(published) == (
        ("repeated", "repeated", "complete"),
        ("successor", "successor", "complete"),
    )
    assert published[0][0] == (
        "repeated",
        "repeated",
        "complete",
        str(manifest.created_wall_ns),
        sum(map(len, replacement_files.values())),
    )
    for _ in range(2):
        assert recover_recordings(tmp_path) == ()
        assert _snapshot(tmp_path) == published
        assert _capture_bytes(replacement) == replacement_files
        assert _capture_bytes(retained[0][0]) == successor_files
    _verify(replacement, manifest)
    _verify(*retained[0])
