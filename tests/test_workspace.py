# tests/test_workspace.py
from __future__ import annotations

from pathlib import Path

import pytest
from autofix import workspace, shell
from autofix.mapping import RepoConfig


def _repo() -> RepoConfig:
    return RepoConfig("project-a", "https://github.com/org/project-a.git", "main", "npm test")


def test_prepare_clones_and_branches(tmp_path, monkeypatch):
    calls: list[tuple[list[str], Path | str | None]] = []

    def fake_run(
        args: list[str],
        cwd: Path | str | None = None,
        timeout: int | None = None,
    ) -> shell.ShellResult:
        calls.append((args, cwd))
        return shell.ShellResult(0, "", "")

    monkeypatch.setattr(shell, "run", fake_run)
    path, branch = workspace.prepare(_repo(), 42, base_dir=tmp_path)

    assert branch == "auto-fix/issue-42"
    assert path == tmp_path / "project-a"
    assert calls[0][0][:3] == ["gh", "repo", "clone"]
    assert "org/project-a" in calls[0][0]
    # the fix branch must be created inside the cloned repo, not the daemon repo
    assert calls[1] == (["git", "checkout", "-b", "auto-fix/issue-42"], path)


def test_prepare_raises_transient_on_clone_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "run",
                        lambda *a, **k: shell.ShellResult(1, "", "network unreachable"))
    with pytest.raises(shell.TransientError):
        workspace.prepare(_repo(), 42, base_dir=tmp_path)


def test_cleanup_removes_directory(tmp_path):
    target = tmp_path / "project-a"
    target.mkdir()
    (target / "file.txt").write_text("x")
    workspace.cleanup(_repo(), base_dir=tmp_path)
    assert not target.exists()
