# tests/test_main.py
from __future__ import annotations

import pytest

from autofix import main, state, workspace, fixer, gate, publisher, poller, shell
from autofix.poller import Issue
from autofix.mapping import RepoConfig
from autofix.config import Settings
from autofix.fixer import FixResult
from autofix.gate import GateResult


def _settings() -> Settings:
    return Settings(
        unified_repo="org/issues", bug_label="bug",
        poll_interval_seconds=300, claude_timeout_seconds=1200,
        stale_wip_minutes=60, label_wip="auto-fix:wip",
        label_done="auto-fix:done", label_failed="auto-fix:failed",
    )


def _mapping() -> dict[str, RepoConfig]:
    return {"project-a": RepoConfig("project-a", "https://github.com/org/project-a.git", "main", "npm test")}


def _issue(labels: tuple[str, ...] = ("bug", "project-a")) -> Issue:
    return Issue(1, "boom", "trace", labels, "2026-05-20T00:00:00Z")


def _patch_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    events: list,
    *,
    fix_success: bool = True,
    gate_pass: bool = True,
) -> None:
    monkeypatch.setattr(state, "claim", lambda s, n: events.append(("claim", n)))
    monkeypatch.setattr(state, "mark_done", lambda s, n: events.append(("done", n)))
    monkeypatch.setattr(state, "mark_failed", lambda s, n: events.append(("failed", n)))
    monkeypatch.setattr(state, "release_wip", lambda s, n: events.append(("release", n)))
    monkeypatch.setattr(workspace, "prepare", lambda r, n, **k: ("/ws", "auto-fix/issue-1"))
    monkeypatch.setattr(workspace, "cleanup", lambda r, **k: events.append(("cleanup", r.label)))
    monkeypatch.setattr(fixer, "fix",
                        lambda *a, **k: FixResult(fix_success, "summary", "/log"))
    monkeypatch.setattr(gate, "run_tests",
                        lambda *a, **k: GateResult(gate_pass, "output"))
    monkeypatch.setattr(publisher, "publish", lambda *a, **k: "https://pr/1")
    monkeypatch.setattr(publisher, "comment", lambda *a, **k: events.append(("comment",)))


def test_process_issue_happy_path(monkeypatch):
    events: list = []
    _patch_pipeline(monkeypatch, events)
    main.process_issue(_issue(), _settings(), _mapping(), dry_run=False)
    assert ("claim", 1) in events
    assert ("done", 1) in events
    assert ("failed", 1) not in events
    assert ("cleanup", "project-a") in events  # workspace always cleaned up


def test_process_issue_marks_failed_when_gate_fails(monkeypatch):
    events: list = []
    _patch_pipeline(monkeypatch, events, gate_pass=False)
    main.process_issue(_issue(), _settings(), _mapping(), dry_run=False)
    assert ("failed", 1) in events
    assert ("done", 1) not in events


def test_process_issue_marks_failed_on_multiple_repo_labels(monkeypatch):
    events: list = []
    _patch_pipeline(monkeypatch, events)
    mapping_table = {
        "project-a": RepoConfig("project-a", "https://github.com/org/project-a.git", "main", "npm test"),
        "project-b": RepoConfig("project-b", "https://github.com/org/project-b.git", "main", "npm test"),
    }
    main.process_issue(_issue(("bug", "project-a", "project-b")), _settings(), mapping_table, dry_run=False)
    assert ("failed", 1) in events


def test_process_issue_releases_wip_on_transient_error(monkeypatch):
    events: list = []
    _patch_pipeline(monkeypatch, events)

    def boom(*a, **k):
        raise shell.TransientError("clone rate limited")

    monkeypatch.setattr(workspace, "prepare", boom)
    main.process_issue(_issue(), _settings(), _mapping(), dry_run=False)
    assert ("claim", 1) in events
    assert ("release", 1) in events
    assert ("failed", 1) not in events
    assert ("done", 1) not in events
    assert ("cleanup", "project-a") in events  # cleanup runs even on failure


def test_process_issue_dry_run_makes_no_mutations(monkeypatch):
    events: list = []
    _patch_pipeline(monkeypatch, events)
    main.process_issue(_issue(), _settings(), _mapping(), dry_run=True)
    assert events == []


def test_run_once_recovers_stale_wip(monkeypatch):
    events: list = []
    stale = Issue(2, "old", "b", ("auto-fix:wip",), "2026-05-20T00:00:00Z")
    monkeypatch.setattr(poller, "fetch_open_issues", lambda repo: [stale])
    monkeypatch.setattr(poller, "find_candidates", lambda i, s, m: [])
    monkeypatch.setattr(state, "is_stale_wip", lambda issue, s, **k: True)
    monkeypatch.setattr(state, "release_wip", lambda s, n: events.append(("release", n)))
    main.run_once(_settings(), _mapping(), dry_run=False)
    assert ("release", 2) in events
