# tests/test_state.py
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from autofix import state, shell
from autofix.poller import Issue
from autofix.config import Settings


def _settings() -> Settings:
    return Settings(
        unified_repo="org/issues", bug_label="bug",
        poll_interval_seconds=300, claude_timeout_seconds=1200,
        stale_wip_minutes=60, label_wip="auto-fix:wip",
        label_done="auto-fix:done", label_failed="auto-fix:failed",
    )


def _record(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_run(
        args: list[str],
        cwd: str | None = None,
        timeout: int | None = None,
    ) -> shell.ShellResult:
        calls.append(args)
        return shell.ShellResult(0, "", "")

    monkeypatch.setattr(shell, "run", fake_run)
    return calls


def test_claim_adds_wip_label(monkeypatch):
    calls = _record(monkeypatch)
    state.claim(_settings(), 9)
    assert calls == [[
        "gh", "issue", "edit", "9", "--repo", "org/issues",
        "--add-label", "auto-fix:wip",
    ]]


def test_mark_done_removes_wip_and_adds_done(monkeypatch):
    calls = _record(monkeypatch)
    state.mark_done(_settings(), 9)
    assert ["gh", "issue", "edit", "9", "--repo", "org/issues",
            "--remove-label", "auto-fix:wip"] in calls
    assert ["gh", "issue", "edit", "9", "--repo", "org/issues",
            "--add-label", "auto-fix:done"] in calls


def test_mark_failed_removes_wip_and_adds_failed(monkeypatch):
    calls = _record(monkeypatch)
    state.mark_failed(_settings(), 9)
    assert ["gh", "issue", "edit", "9", "--repo", "org/issues",
            "--remove-label", "auto-fix:wip"] in calls
    assert ["gh", "issue", "edit", "9", "--repo", "org/issues",
            "--add-label", "auto-fix:failed"] in calls


def test_release_wip_removes_wip_label(monkeypatch):
    calls = _record(monkeypatch)
    state.release_wip(_settings(), 9)
    assert calls == [[
        "gh", "issue", "edit", "9", "--repo", "org/issues",
        "--remove-label", "auto-fix:wip",
    ]]


def test_is_stale_wip_true_for_old_wip():
    issue = Issue(1, "t", "b", ("auto-fix:wip",), "2026-05-20T00:00:00Z")
    now = datetime(2026, 5, 20, 2, 0, 0, tzinfo=timezone.utc)
    assert state.is_stale_wip(issue, _settings(), now=now) is True


def test_is_stale_wip_true_at_exact_boundary():
    issue = Issue(1, "t", "b", ("auto-fix:wip",), "2026-05-20T01:00:00Z")
    now = datetime(2026, 5, 20, 2, 0, 0, tzinfo=timezone.utc)
    assert state.is_stale_wip(issue, _settings(), now=now) is True


def test_is_stale_wip_false_for_recent_wip():
    issue = Issue(1, "t", "b", ("auto-fix:wip",), "2026-05-20T01:30:00Z")
    now = datetime(2026, 5, 20, 2, 0, 0, tzinfo=timezone.utc)
    assert state.is_stale_wip(issue, _settings(), now=now) is False


def test_is_stale_wip_false_without_wip_label():
    issue = Issue(1, "t", "b", ("bug",), "2020-01-01T00:00:00Z")
    assert state.is_stale_wip(issue, _settings()) is False
