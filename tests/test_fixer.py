# tests/test_fixer.py
from __future__ import annotations

import pytest
from autofix import fixer, shell
from autofix.poller import Issue
from autofix.mapping import RepoConfig
from autofix.config import Settings


def _issue() -> Issue:
    return Issue(5, "login crashes", "NPE on submit", ("bug", "project-a"), "2026-05-20T00:00:00Z")


def _repo() -> RepoConfig:
    return RepoConfig("project-a", "https://github.com/org/project-a.git", "main", "npm test")


def _settings() -> Settings:
    return Settings(
        unified_repo="org/issues", bug_label="bug",
        poll_interval_seconds=300, claude_timeout_seconds=1200,
        stale_wip_minutes=60, label_wip="auto-fix:wip",
        label_done="auto-fix:done", label_failed="auto-fix:failed",
    )


def test_build_prompt_includes_issue_and_test_command():
    prompt = fixer.build_prompt(_issue(), _repo())
    assert "login crashes" in prompt
    assert "NPE on submit" in prompt
    assert "npm test" in prompt


def test_fix_success_parses_summary(tmp_path, monkeypatch):
    out = "did things\nFIX-SUMMARY: guarded the null user object\n"
    monkeypatch.setattr(shell, "run", lambda *a, **k: shell.ShellResult(0, out, ""))
    result = fixer.fix(_issue(), _repo(), tmp_path, _settings(), logs_dir=tmp_path)
    assert result.success is True
    assert result.summary == "guarded the null user object"


def test_fix_reports_failure_when_claude_says_failed(tmp_path, monkeypatch):
    out = "tried\nFIX-FAILED: could not reproduce\n"
    monkeypatch.setattr(shell, "run", lambda *a, **k: shell.ShellResult(0, out, ""))
    result = fixer.fix(_issue(), _repo(), tmp_path, _settings(), logs_dir=tmp_path)
    assert result.success is False
    assert "could not reproduce" in result.summary


def test_fix_reports_failure_on_timeout(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise shell.ShellTimeout("timed out")

    monkeypatch.setattr(shell, "run", boom)
    result = fixer.fix(_issue(), _repo(), tmp_path, _settings(), logs_dir=tmp_path)
    assert result.success is False
    assert "timed out" in result.summary


def test_fix_raises_transient_on_quota_exhaustion(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "run",
                        lambda *a, **k: shell.ShellResult(1, "usage limit reached", ""))
    with pytest.raises(shell.TransientError):
        fixer.fix(_issue(), _repo(), tmp_path, _settings(), logs_dir=tmp_path)


def test_fix_reports_failure_when_no_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "run", lambda *a, **k: shell.ShellResult(0, "some output\n", ""))
    result = fixer.fix(_issue(), _repo(), tmp_path, _settings(), logs_dir=tmp_path)
    assert result.success is False
    assert "did not report" in result.summary
