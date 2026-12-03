"""Tiny authored fixtures exercise catalog authority, not market coverage."""

from contextlib import contextmanager
from dataclasses import replace
import hashlib
import os
import subprocess
import sys
import textwrap

import pytest

from src.market_intelligence import Catalog, Fact
from src.market_intelligence.catalog import (
    Cancelled,
    CatalogError,
    Conflict,
    IntegrityError,
    LockTimeout,
    Unavailable,
)


@pytest.fixture
def catalog(tmp_path):
    result = Catalog(tmp_path / "catalog")
    result.initialize()
    return result


def publish(catalog, tmp_path, value=b"authored first revision", *, context=None):
    source = tmp_path / "closed-stage"
    source.write_bytes(value)
    with catalog.writer("fixture publication") as writer:
        fact = writer.put(source, {"source": "authored-test-fixture"})
        return writer.publish({"test:fixture": fact}, context or {"fixture": True})


def snapshot(root):
    return {
        str(path.relative_to(root)): (path.stat().st_mtime_ns, path.read_bytes())
        for path in root.rglob("*")
        if path.is_file()
    }


@contextmanager
def child(code, *arguments):
    process = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(code), *map(str, arguments)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        yield process
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)


def test_readonly_absence_does_not_initialize(tmp_path):
    root = tmp_path / "absent"
    catalog = Catalog(root)
    with pytest.raises(Unavailable), catalog.pin():
        pass
    with pytest.raises(Unavailable):
        catalog.history()
    with pytest.raises(Unavailable):
        catalog.attempts()
    assert not root.exists()


def test_readonly_queries_leave_initialized_files_unchanged(catalog, tmp_path):
    bundle = publish(catalog, tmp_path)
    before = snapshot(catalog.root)
    with catalog.pin() as pinned:
        assert pinned == bundle
        assert (
            catalog.path(pinned.facts["test:fixture"]).read_bytes()
            == b"authored first revision"
        )
        assert catalog._first_published_ns(
            pinned, pinned.facts.values(), lambda: None
        ) == {pinned.facts["test:fixture"].sha256: bundle.known_ns}
    assert catalog.history()[0]["id"] == bundle.id
    assert catalog.attempts()[0]["status"] == "completed"
    assert snapshot(catalog.root) == before


def test_missing_readonly_lock_is_not_recreated(catalog, tmp_path):
    publish(catalog, tmp_path)
    lock = catalog.root / "retention.lock"
    lock.unlink()
    before = snapshot(catalog.root)
    with pytest.raises(Unavailable), catalog.pin():
        pass
    assert snapshot(catalog.root) == before
    assert not lock.exists()


def test_unchanged_rerun_preserves_revision_and_original(catalog, tmp_path):
    first = publish(catalog, tmp_path)
    before = snapshot(catalog.root / "objects")
    manifests = snapshot(catalog.root / "manifests")
    again = publish(catalog, tmp_path)
    assert again == first
    assert snapshot(catalog.root / "objects") == before
    assert snapshot(catalog.root / "manifests") == manifests
    assert (tmp_path / "closed-stage").read_bytes() == b"authored first revision"
    assert [attempt["status"] for attempt in catalog.attempts()] == [
        "completed",
        "no-op",
    ]
    assert len(catalog.history()) == 1


def test_old_pin_survives_new_publication_and_blocks_gc(catalog, tmp_path):
    first = publish(catalog, tmp_path)
    with catalog.pin(first.id) as old:
        second = publish(catalog, tmp_path, b"authored correction")
        assert second.id != first.id
        assert (
            catalog.path(old.facts["test:fixture"]).read_bytes()
            == b"authored first revision"
        )
        catalog.expire(first.id, reason="fixture retention")
        with pytest.raises(LockTimeout):
            catalog.gc()
        assert catalog.path(old.facts["test:fixture"]).exists()
    removed = catalog.gc()
    assert removed["objects"] == 1
    assert removed["manifests"] == 1
    with pytest.raises(Unavailable), catalog.pin(first.id):
        pass
    with catalog.pin() as current:
        assert current.id == second.id


def test_rollback_is_new_knowledge_event_and_cannot_leak_future(
    catalog, tmp_path, monkeypatch
):
    monkeypatch.setattr("src.market_intelligence.catalog.time.time_ns", lambda: 100)
    first = publish(catalog, tmp_path)
    second = publish(catalog, tmp_path, b"authored correction")
    rolled = catalog.rollback(first.id, reason="reject correction")
    assert (first.known_ns, second.known_ns, rolled.known_ns) == (100, 101, 102)
    assert len({first.id, second.id, rolled.id}) == 3
    assert rolled.facts == first.facts
    assert rolled.context == first.context
    assert catalog.history()[-1]["parent"] == second.id
    assert catalog.history()[-1]["kind"] == "rollback"
    with catalog.pin(known_ns=second.known_ns) as historical:
        assert historical.id == second.id
    with catalog.pin(known_ns=rolled.known_ns) as current:
        assert current.id == rolled.id
    with pytest.raises(Unavailable), catalog.pin(rolled.id, known_ns=second.known_ns):
        pass
    with pytest.raises(Unavailable), catalog.pin(second.id, known_ns=first.known_ns):
        pass
    with pytest.raises(Unavailable), catalog.pin(known_ns=99):
        pass


def test_content_frontier_survives_reselection_rollback_and_collected_history(
    catalog, tmp_path, monkeypatch
):
    monkeypatch.setattr("src.market_intelligence.catalog.time.time_ns", lambda: 100)
    first = publish(catalog, tmp_path)
    original = first.facts["test:fixture"]
    with catalog.writer("unrelated context") as writer:
        retained = writer.publish(first.facts, {"different_context": True})
    revised = publish(catalog, tmp_path, b"new revision")
    correction = revised.facts["test:fixture"]
    restored = catalog.rollback(first.id, reason="restore original content")
    assert restored.known_ns > revised.known_ns > retained.known_ns > first.known_ns
    for bundle, fact, expected in (
        (first, original, first.known_ns),
        (retained, original, first.known_ns),
        (revised, correction, revised.known_ns),
        (restored, original, first.known_ns),
    ):
        with catalog.pin(bundle.id) as pinned:
            assert catalog._first_published_ns(pinned, (fact,), lambda: None) == {
                fact.sha256: expected
            }
    with catalog.pin(first.id) as pinned:
        with pytest.raises(Unavailable):
            catalog._first_published_ns(pinned, (correction,), lambda: None)
    catalog.expire(first.id, reason="expire original manifest only")
    catalog.gc()
    with catalog.pin(restored.id) as pinned:
        assert catalog._first_published_ns(pinned, (original,), lambda: None) == {
            original.sha256: first.known_ns
        }
        catalog.revoke(restored.id, reason="withdraw restored bytes")
        with pytest.raises(Unavailable):
            catalog._first_published_ns(pinned, (original,), lambda: None)


@pytest.mark.parametrize("cut", [-1, True, 1.5, "123", 2**63])
def test_invalid_knowledge_cut_is_rejected_without_writes(catalog, cut):
    before = snapshot(catalog.root)
    with pytest.raises(CatalogError), catalog.pin(known_ns=cut):
        pass
    assert snapshot(catalog.root) == before


def test_expected_parent_and_calendar_dates_are_checked(catalog, tmp_path):
    first = publish(catalog, tmp_path)
    with pytest.raises(Conflict), catalog.writer("stale parent") as writer:
        writer.publish(first.facts, first.context, expected_parent=None)
    for metadata in (
        {"period": "2025-02-29"},
        {"period": "2025-13"},
        {"period": "../../elsewhere"},
        {"start_ns": 2, "end_ns": 1},
    ):
        with pytest.raises(CatalogError), catalog.writer("bad metadata") as writer:
            writer.put(tmp_path / "closed-stage", metadata)
    with catalog.pin() as current:
        assert current.id == first.id
    assert all(item["status"] == "failed" for item in catalog.attempts()[1:])


def test_fact_and_manifest_checksums_are_enforced(catalog, tmp_path):
    bundle = publish(catalog, tmp_path)
    fact = bundle.facts["test:fixture"]
    path = catalog.path(fact)
    path.write_bytes(b"x" * fact.size)
    with pytest.raises(IntegrityError), catalog.pin():
        pass
    with pytest.raises(IntegrityError):
        catalog.path(fact)
    with pytest.raises(IntegrityError), catalog.writer("wrong bytes") as writer:
        writer.publish(bundle.facts, bundle.context)
    path.write_bytes(b"authored first revision")
    manifest = catalog.root / "manifests" / (bundle.id + ".json")
    manifest.write_bytes(manifest.read_bytes() + b" ")
    with pytest.raises(IntegrityError), catalog.pin():
        pass


def test_repeated_pins_reuse_verified_file_identity(catalog, tmp_path, monkeypatch):
    bundle = publish(catalog, tmp_path)
    reader = Catalog(catalog.root)
    original = hashlib.sha256
    scans = 0

    def counting_sha256(data=b""):
        nonlocal scans
        if not data:
            scans += 1
        return original(data)

    monkeypatch.setattr(hashlib, "sha256", counting_sha256)
    for _ in range(3):
        with reader.pin(bundle.id) as pinned:
            assert (
                reader.path(pinned.facts["test:fixture"]).read_bytes()
                == b"authored first revision"
            )
    assert scans == 1
    with Catalog(catalog.root).pin(bundle.id) as pinned:
        assert pinned == bundle
    assert scans == 2


@pytest.mark.parametrize("replacement", [False, True])
def test_cached_identity_rejects_same_size_corruption_with_restored_mtime(
    catalog, tmp_path, replacement
):
    bundle = publish(catalog, tmp_path)
    fact = bundle.facts["test:fixture"]
    path = catalog.path(fact)
    before = path.stat()
    if replacement:
        candidate = tmp_path / "replacement"
        candidate.write_bytes(b"x" * fact.size)
        os.utime(candidate, ns=(before.st_atime_ns, before.st_mtime_ns))
        os.replace(candidate, path)
    else:
        path.write_bytes(b"x" * fact.size)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(IntegrityError):
        catalog.path(fact)
    with pytest.raises(IntegrityError), catalog.pin(bundle.id):
        pass


def test_valid_replacement_is_reverified(catalog, tmp_path, monkeypatch):
    bundle = publish(catalog, tmp_path)
    fact = bundle.facts["test:fixture"]
    path = catalog.path(fact)
    candidate = tmp_path / "replacement"
    candidate.write_bytes(path.read_bytes())
    os.replace(candidate, path)
    original = hashlib.sha256
    scans = 0

    def counting_sha256(data=b""):
        nonlocal scans
        if not data:
            scans += 1
        return original(data)

    monkeypatch.setattr(hashlib, "sha256", counting_sha256)
    with catalog.pin(bundle.id) as pinned:
        assert catalog.path(pinned.facts["test:fixture"]).read_bytes() == (
            b"authored first revision"
        )
    assert scans == 1


def test_replacement_during_hash_is_not_verified(catalog, tmp_path, monkeypatch):
    bundle = publish(catalog, tmp_path)
    fact = bundle.facts["test:fixture"]
    path = catalog.path(fact)
    candidate = tmp_path / "replacement"
    candidate.write_bytes(b"x" * fact.size)
    original = hashlib.sha256

    class ReplacingHash:
        def __init__(self):
            self.digest = original()

        def update(self, block):
            self.digest.update(block)
            os.replace(candidate, path)

        def hexdigest(self):
            return self.digest.hexdigest()

    monkeypatch.setattr(hashlib, "sha256", ReplacingHash)
    with pytest.raises(IntegrityError):
        Catalog(catalog.root).path(fact)
    monkeypatch.setattr(hashlib, "sha256", original)
    with pytest.raises(IntegrityError):
        catalog.path(fact)


@pytest.mark.parametrize("symlink", [False, True])
def test_cached_identity_cannot_hide_missing_or_symlink_object(
    catalog, tmp_path, symlink
):
    bundle = publish(catalog, tmp_path)
    fact = bundle.facts["test:fixture"]
    path = catalog.path(fact)
    path.unlink()
    if symlink:
        path.symlink_to(tmp_path / "closed-stage")
    with pytest.raises(Unavailable):
        catalog.path(fact)


def test_manifest_only_pin_defers_unselected_bytes_but_not_selected_verification(
    catalog, tmp_path
):
    selected = tmp_path / "selected"
    unselected = tmp_path / "unselected"
    selected.write_bytes(b"selected authored fixture")
    unselected.write_bytes(b"unselected authored fixture")
    with catalog.writer("two partitions") as writer:
        bundle = writer.publish(
            {
                "selected": writer.put(selected, {"period": "2024-01"}),
                "unselected": writer.put(unselected, {"period": "2024-02"}),
            },
            {},
        )
    corrupt = bundle.facts["unselected"]
    catalog.path(corrupt).write_bytes(b"x" * corrupt.size)
    reader = Catalog(catalog.root)
    with pytest.raises(IntegrityError), reader.pin(bundle.id):
        pass
    with reader.pin(bundle.id, verify_all=False) as pinned:
        assert reader.path(pinned.facts["selected"]).read_bytes() == (
            b"selected authored fixture"
        )
        with pytest.raises(IntegrityError):
            reader.path(pinned.facts["unselected"])
        with pytest.raises(LockTimeout):
            catalog.gc()


@pytest.mark.parametrize("revoked", [False, True])
def test_manifest_only_pin_still_enforces_manifest_and_revocation(
    catalog, tmp_path, revoked
):
    bundle = publish(catalog, tmp_path)
    if revoked:
        catalog.revoke(bundle.id, reason="fixture rights withdrawal")
        expected = Unavailable
    else:
        manifest = catalog.root / "manifests" / (bundle.id + ".json")
        manifest.write_bytes(manifest.read_bytes() + b" ")
        expected = IntegrityError
    with pytest.raises(expected), catalog.pin(bundle.id, verify_all=False):
        pass


@pytest.mark.parametrize("warm", [False, True])
def test_selected_path_obeys_cancellation_and_deadline(catalog, tmp_path, warm):
    bundle = publish(catalog, tmp_path)
    reader = catalog if warm else Catalog(catalog.root)
    with reader.pin(bundle.id, verify_all=False) as pinned:
        fact = pinned.facts["test:fixture"]
        with pytest.raises(Cancelled):
            reader.path(fact, cancel=lambda: True)
        with pytest.raises(LockTimeout):
            reader.path(fact, timeout=0)
        assert reader.path(fact).read_bytes() == b"authored first revision"


@pytest.mark.parametrize("kind", ["manifest", "attempt"])
def test_oversized_catalog_metadata_is_rejected_before_decode(
    catalog, tmp_path, monkeypatch, kind
):
    bundle = publish(catalog, tmp_path)
    if kind == "manifest":
        path = catalog.root / "manifests" / (bundle.id + ".json")
    else:
        path = next((catalog.root / "attempts").glob("*.json"))
    path.write_bytes(b"x" * 65)
    monkeypatch.setattr("src.market_intelligence.catalog._MAX_METADATA_BYTES", 64)
    with pytest.raises(IntegrityError, match="metadata exceeds byte limit"):
        if kind == "manifest":
            with catalog.pin(bundle.id, verify_all=False):
                pass
        else:
            catalog.attempts()


def test_oversized_manifest_cannot_replace_current_publication(
    catalog, tmp_path, monkeypatch
):
    bundle = publish(catalog, tmp_path)
    monkeypatch.setattr("src.market_intelligence.catalog._MAX_METADATA_BYTES", 1024)
    with pytest.raises(CatalogError, match="metadata exceeds byte limit"):
        with catalog.writer("oversized metadata") as writer:
            writer.publish(bundle.facts, {"oversized": "x" * 2048})
    with catalog.pin() as pinned:
        assert pinned == bundle
    assert catalog.attempts()[-1]["status"] == "failed"


def test_invalid_digest_size_and_symlink_cannot_escape_managed_paths(catalog, tmp_path):
    bundle = publish(catalog, tmp_path)
    fact = bundle.facts["test:fixture"]
    for forged in (
        replace(fact, sha256="../outside"),
        replace(fact, size=True),
        replace(fact, size=-1),
        replace(fact, size=fact.size + 1),
    ):
        with pytest.raises(IntegrityError):
            catalog.path(forged)
    external = tmp_path / "external"
    external.write_bytes(b"outside")
    identity = hashlib.sha256(b"outside").hexdigest()
    (catalog.root / "objects" / identity).symlink_to(external)
    with pytest.raises(Unavailable):
        catalog.path(Fact(identity, 7, {}))
    with pytest.raises(Unavailable), catalog.writer("symlink stage") as writer:
        writer.put(catalog.root / "objects" / identity, {})
    assert external.read_bytes() == b"outside"


def test_mutating_returned_metadata_cannot_rewrite_published_evidence(
    catalog, tmp_path
):
    bundle = publish(catalog, tmp_path)
    identity = bundle.id
    bundle.context["fixture"] = False
    bundle.facts["test:fixture"].meta["source"] = "forged"
    with catalog.pin(identity) as intact:
        assert intact.context == {"fixture": True}
        assert intact.facts["test:fixture"].meta == {"source": "authored-test-fixture"}
    with catalog.writer("detached current") as writer:
        current = writer.current
        current.facts.clear()
        assert writer.current.facts


def test_failed_cancelled_and_noop_attempts_are_persistent(catalog):
    with pytest.raises(RuntimeError), catalog.writer("failed"):
        raise RuntimeError("fixture failure")
    with pytest.raises(Cancelled), catalog.writer("cancelled", cancel=lambda: True):
        pass
    with catalog.writer("unchanged"):
        pass
    reopened = Catalog(catalog.root)
    attempts = reopened.attempts()
    assert [item["status"] for item in attempts] == ["failed", "cancelled", "no-op"]
    assert all(item["finished_ns"] is not None for item in attempts)


def test_live_writer_attempt_and_lock_timeout_are_recorded(catalog):
    with catalog.writer("owner"):
        assert catalog.attempts()[-1]["status"] == "running"
        with pytest.raises(LockTimeout), catalog.writer("blocked", timeout=0):
            pass
    statuses = {item["operation"]: item["status"] for item in catalog.attempts()}
    assert statuses == {"owner": "no-op", "blocked": "failed"}


@pytest.mark.parametrize("boundary", ["before", "after"])
def test_real_process_exit_at_sqlite_commit_preserves_visibility(
    catalog, tmp_path, boundary
):
    first = publish(catalog, tmp_path)
    source = tmp_path / "crash-stage"
    source.write_bytes(b"authored crash candidate")
    code = r"""
        import os, sqlite3, sys
        from pathlib import Path
        from src.market_intelligence.catalog import Catalog
        root, source, boundary = sys.argv[1:]
        original = sqlite3.connect
        class CrashConnection(sqlite3.Connection):
            def commit(self):
                publishing = self.in_transaction and self.execute(
                    "SELECT count(*) FROM publications").fetchone()[0] == 2
                if publishing and boundary == "before":
                    os._exit(77)
                super().commit()
                if publishing and boundary == "after":
                    os._exit(78)
        def connect(*args, **kwargs):
            return original(*args, factory=CrashConnection, **kwargs)
        sqlite3.connect = connect
        catalog = Catalog(Path(root))
        with catalog.writer("crash candidate") as writer:
            fact = writer.put(Path(source), {"source": "authored-test-fixture"})
            writer.publish({"test:fixture": fact}, {"fixture": True})
    """
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            textwrap.dedent(code),
            str(catalog.root),
            str(source),
            boundary,
        ],
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode == (77 if boundary == "before" else 78), result.stderr
    with catalog.writer("recover interrupted journal"):
        pass
    attempt = next(
        item for item in catalog.attempts() if item["operation"] == "crash candidate"
    )
    assert attempt["status"] == ("interrupted" if boundary == "before" else "completed")
    with catalog.pin() as current:
        if boundary == "before":
            assert current.id == first.id
        else:
            assert current.id != first.id
            assert attempt["published_id"] == current.id
            assert (
                catalog.path(current.facts["test:fixture"]).read_bytes()
                == source.read_bytes()
            )
    removed = catalog.gc()
    assert removed["objects"] == (1 if boundary == "before" else 0)
    assert removed["manifests"] == (1 if boundary == "before" else 0)


def test_gc_cannot_delete_uncommitted_writer_candidate(catalog, tmp_path):
    source = tmp_path / "candidate"
    source.write_bytes(b"authored concurrent candidate")
    code = r"""
        import sys
        from pathlib import Path
        from src.market_intelligence.catalog import Catalog
        catalog = Catalog(Path(sys.argv[1]))
        with catalog.writer("concurrent publication") as writer:
            fact = writer.put(Path(sys.argv[2]), {"fixture": True})
            print(fact.sha256, flush=True)
            assert sys.stdin.readline().strip() == "publish"
            bundle = writer.publish({"fixture": fact}, {})
            print(bundle.id, flush=True)
    """
    with child(code, catalog.root, source) as process:
        digest = process.stdout.readline().strip()
        assert len(digest) == 64
        with pytest.raises(LockTimeout):
            catalog.gc()
        assert (catalog.root / "objects" / digest).read_bytes() == source.read_bytes()
        process.stdin.write("publish\n")
        process.stdin.flush()
        identity = process.stdout.readline().strip()
        assert process.wait(timeout=5) == 0
    assert catalog.gc() == {"objects": 0, "manifests": 0, "bytes": 0}
    with catalog.pin(identity) as published:
        assert published.facts["fixture"].sha256 == digest


def test_reader_acquires_retention_lock_before_resolving(catalog, tmp_path):
    first = publish(catalog, tmp_path)
    code = r"""
        import fcntl, sys
        from pathlib import Path
        root = Path(sys.argv[1])
        with (root / "retention.lock").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            print("locked", flush=True)
            assert sys.stdin.readline().strip() == "release"
    """
    with child(code, catalog.root) as process:
        assert process.stdout.readline().strip() == "locked"
        with pytest.raises(LockTimeout), catalog.pin(first.id, timeout=0):
            pass
        with pytest.raises(Cancelled), catalog.pin(first.id, cancel=lambda: True):
            pass
        process.stdin.write("release\n")
        process.stdin.flush()
        assert process.wait(timeout=5) == 0
    with catalog.pin(first.id) as pinned:
        assert pinned.id == first.id


def test_revocation_is_global_and_cannot_resurrect_after_gc(catalog, tmp_path):
    first = publish(catalog, tmp_path)
    second = publish(catalog, tmp_path, context={"fixture": True, "revision": 2})
    fact = first.facts["test:fixture"]
    catalog.revoke(first.id, reason="fixture rights withdrawn")
    for bundle in (first, second):
        with pytest.raises(Unavailable), catalog.pin(bundle.id):
            pass
    with pytest.raises(Unavailable):
        catalog.path(fact)
    with pytest.raises(Unavailable), catalog.pin(known_ns=first.known_ns):
        pass
    removed = catalog.gc()
    assert removed["objects"] == 1
    assert removed["manifests"] == 2
    with pytest.raises(Unavailable), catalog.writer("resurrection") as writer:
        writer.put(tmp_path / "closed-stage", fact.meta)
    with pytest.raises(Unavailable):
        catalog.rollback(first.id, reason="not allowed")
    assert all(not item["available"] for item in catalog.history())


def test_revocation_and_gc_do_not_need_accessible_fact_or_manifest(catalog, tmp_path):
    bundle = publish(catalog, tmp_path)
    fact = bundle.facts["test:fixture"]
    (catalog.root / "objects" / fact.sha256).unlink()
    (catalog.root / "manifests" / (bundle.id + ".json")).unlink()
    catalog.revoke(bundle.id, reason="rights withdrawal after missing storage")
    assert catalog.gc() == {"objects": 0, "manifests": 0, "bytes": 0}
    with (
        pytest.raises(Unavailable),
        catalog.writer("missing object resurrection") as writer,
    ):
        writer.put(tmp_path / "closed-stage", {})


def test_expired_collected_publication_can_still_be_revoked(catalog, tmp_path):
    bundle = publish(catalog, tmp_path)
    catalog.expire(bundle.id, reason="fixture retention")
    catalog.gc()
    catalog.revoke(bundle.id, reason="subsequent rights withdrawal")
    with (
        pytest.raises(Unavailable),
        catalog.writer("resurrection after expiry") as writer,
    ):
        writer.put(tmp_path / "closed-stage", {})
    assert catalog.history()[0]["reason"] == "subsequent rights withdrawal"


def test_cancellation_before_commit_keeps_previous_selection(catalog, tmp_path):
    first = publish(catalog, tmp_path)
    source = tmp_path / "cancelled-stage"
    source.write_bytes(b"authored cancelled candidate")
    cancelled = False
    with (
        pytest.raises(Cancelled),
        catalog.writer("cancel after staging", cancel=lambda: cancelled) as writer,
    ):
        fact = writer.put(source, {})
        cancelled = True
        writer.publish({"fixture": fact}, {})
    with catalog.pin() as current:
        assert current.id == first.id
    assert catalog.attempts()[-1]["status"] == "cancelled"
    assert catalog.gc()["objects"] == 1
    assert source.read_bytes() == b"authored cancelled candidate"


def test_closed_writer_cannot_publish_or_stage(catalog, tmp_path):
    bundle = publish(catalog, tmp_path)
    with catalog.writer("closed scope") as writer:
        pass
    with pytest.raises(CatalogError):
        writer.publish(bundle.facts, bundle.context)
    with pytest.raises(CatalogError):
        writer.put(tmp_path / "closed-stage", {})


def test_corrupt_attempt_identity_cannot_escape_journal_directory(catalog, tmp_path):
    publish(catalog, tmp_path)
    journal = next((catalog.root / "attempts").glob("*.json"))
    journal.write_text('{"id":"../../escaped","status":"running"}', encoding="utf-8")
    with pytest.raises(IntegrityError), catalog.writer("recover corrupt journal"):
        pass
    assert not (tmp_path / "escaped.json").exists()


@pytest.mark.parametrize("operation", ["verify", "copy"])
def test_growing_file_cannot_exceed_admitted_read_or_copy_size(
    catalog, tmp_path, monkeypatch, operation
):
    import importlib

    storage = importlib.import_module("src.market_intelligence.catalog")
    original = publish(catalog, tmp_path)
    fact = original.facts["test:fixture"]
    path = catalog.path(fact) if operation == "verify" else tmp_path / "closed-stage"
    identity = path.stat().st_ino
    size = path.stat().st_size
    fdopen = os.fdopen
    read_bytes = 0
    grown = False

    class GrowingReader:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            self.stream.__enter__()
            return self

        def __exit__(self, *args):
            return self.stream.__exit__(*args)

        def __getattr__(self, name):
            return getattr(self.stream, name)

        def read(self, count=-1):
            nonlocal read_bytes, grown
            block = self.stream.read(count)
            read_bytes += len(block)
            if not grown:
                grown = True
                with path.open("ab") as output:
                    output.write(b"x" * 100)
            return block

    def growing_open(fd, *args, **kwargs):
        stream = fdopen(fd, *args, **kwargs)
        return GrowingReader(stream) if os.fstat(fd).st_ino == identity else stream

    monkeypatch.setattr(storage, "_CHUNK", 8)
    monkeypatch.setattr(os, "fdopen", growing_open)
    with pytest.raises(IntegrityError):
        if operation == "verify":
            Catalog(catalog.root).path(fact)
        else:
            with catalog.writer("bounded transfer") as writer:
                writer.put(path, {"source": "authored-test-fixture"})
    assert grown and 0 < read_bytes <= size
    assert not tuple((catalog.root / "objects").glob(".tmp-*"))
    assert len(catalog.history()) == 1
