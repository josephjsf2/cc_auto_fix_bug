# tests/test_gate.py
from __future__ import annotations

from pathlib import Path

from autofix import gate, shell
from autofix.mapping import RepoConfig


def _repo() -> RepoConfig:
    return RepoConfig("project-a", "https://github.com/org/project-a.git", "main", "npm test")


def test_run_tests_passes_when_command_succeeds(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "run", lambda *a, **k: shell.ShellResult(0, "all green", ""))
    result = gate.run_tests(_repo(), tmp_path)
    assert result.passed is True
    assert "all green" in result.output


def test_run_tests_fails_when_command_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "run", lambda *a, **k: shell.ShellResult(1, "", "2 failures"))
    result = gate.run_tests(_repo(), tmp_path)
    assert result.passed is False
    assert "2 failures" in result.output


def test_run_tests_invokes_the_repo_test_command(tmp_path, monkeypatch):
    captured: dict[str, object] = {}

    def fake_run(
        args: list[str],
        cwd: Path | str | None = None,
        timeout: int | None = None,
    ) -> shell.ShellResult:
        captured["args"] = args
        captured["cwd"] = cwd
        captured["timeout"] = timeout
        return shell.ShellResult(0, "", "")

    monkeypatch.setattr(shell, "run", fake_run)
    gate.run_tests(_repo(), tmp_path, timeout=600)
    assert captured["args"] == ["bash", "-c", "npm test"]
    assert captured["cwd"] == tmp_path
    assert captured["timeout"] == 600


def test_run_tests_treats_timeout_as_failure(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise shell.ShellTimeout("timed out after 1s")

    monkeypatch.setattr(shell, "run", boom)
    result = gate.run_tests(_repo(), tmp_path, timeout=1)
    assert result.passed is False
    assert "timed out" in result.output
