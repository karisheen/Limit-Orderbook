"""Output-root safety checks without running the recording experiment."""

import json
import os
from pathlib import Path
import runpy
import stat
import sys

import pytest

from tools import benchmark_engine


@pytest.fixture
def isolated_paths(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    home = tmp_path / "home"
    cwd = tmp_path / "cwd"
    home.mkdir()
    cwd.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(cwd)
    return home, cwd


def test_output_root_expands_home_and_stays_anchored(isolated_paths, monkeypatch):
    home, cwd = isolated_paths
    root = benchmark_engine._create_output_root(Path("~/experiment"))

    assert root == home.resolve() / "experiment"
    assert root.is_dir()
    assert stat.S_IMODE(root.stat().st_mode) & 0o077 == 0
    assert not (cwd / "~").exists()

    monkeypatch.chdir(home)
    assert root == root.resolve(strict=True)
    assert (root / "store").expanduser() == home / "experiment" / "store"


def test_output_root_preserves_symlink_parent_traversal(isolated_paths):
    home, cwd = isolated_paths
    nested = home / "nested"
    nested.mkdir()
    (cwd / "alias").symlink_to(nested, target_is_directory=True)

    root = benchmark_engine._create_output_root(Path("alias/../experiment"))

    assert root == home.resolve() / "experiment"
    assert root.is_dir()
    assert not (cwd / "experiment").exists()


@pytest.mark.parametrize("kind", ["directory", "file", "symlink", "dangling"])
def test_output_root_rejects_existing_leaf(isolated_paths, kind):
    home, cwd = isolated_paths
    leaf = cwd / "experiment"
    target = home / "target"
    if kind == "directory":
        leaf.mkdir()
    elif kind == "file":
        leaf.write_text("keep", encoding="utf-8")
    else:
        if kind == "symlink":
            target.mkdir()
            (target / "keep").write_text("untouched", encoding="utf-8")
        leaf.symlink_to(target, target_is_directory=True)

    with pytest.raises(FileExistsError):
        benchmark_engine._create_output_root(leaf)

    if kind in {"symlink", "dangling"}:
        assert leaf.is_symlink()
        assert leaf.readlink() == target
        if kind == "symlink":
            assert (target / "keep").read_text(encoding="utf-8") == "untouched"
            assert set(target.iterdir()) == {target / "keep"}
        else:
            assert not target.exists()
    elif kind == "file":
        assert leaf.read_text(encoding="utf-8") == "keep"
    else:
        assert list(leaf.iterdir()) == []


@pytest.fixture
def permissive_umask():
    set_umask = os.umask
    previous = set_umask(0)
    try:
        yield
    finally:
        set_umask(previous)


def test_report_uses_expanded_root_without_changing_umask(
    isolated_paths, permissive_umask, monkeypatch
):
    home, cwd = isolated_paths

    def forbidden_umask_change(*args):
        pytest.fail("benchmark must preserve the process umask")

    monkeypatch.setattr(benchmark_engine.os, "umask", forbidden_umask_change)
    # Stop before input generation, recording, or any measured operation.
    monkeypatch.setattr(benchmark_engine.tracemalloc, "is_tracing", lambda: True)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "benchmark_engine",
            "--workload",
            "startup",
            "--output-root",
            "~/experiment",
        ],
    )

    assert benchmark_engine.main() == 1

    report_path = home / "experiment" / "report.json"
    assert stat.S_IMODE(report_path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(report_path.stat().st_mode) == 0o600
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["error"] == {
        "type": "ValueError",
        "message": "timing under tracing is forbidden",
    }
    assert set((home / "experiment").iterdir()) == {report_path}
    assert list(cwd.iterdir()) == []


def test_cli_keeps_descendant_files_private(
    isolated_paths, permissive_umask, monkeypatch
):
    home, _ = isolated_paths
    script = Path(benchmark_engine.__file__).resolve()
    root = home / "experiment"
    descendant = root / "store" / "capture"

    def stop_before_benchmark():
        descendant.parent.mkdir()
        descendant.write_text("private", encoding="utf-8")
        return True

    monkeypatch.setattr(
        benchmark_engine.tracemalloc, "is_tracing", stop_before_benchmark
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(script),
            "--workload",
            "startup",
            "--output-root",
            "~/experiment",
        ],
    )

    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(str(script), run_name="__main__")

    assert stopped.value.code == 1
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE(descendant.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(descendant.stat().st_mode) == 0o600
    assert stat.S_IMODE((root / "report.json").stat().st_mode) == 0o600
