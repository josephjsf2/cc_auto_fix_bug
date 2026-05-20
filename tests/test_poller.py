# tests/test_poller.py
import json

from autofix import poller, shell
from autofix.poller import Issue
from autofix.config import Settings
from autofix.mapping import RepoConfig


def _settings() -> Settings:
    return Settings(
        unified_repo="org/issues", bug_label="bug",
        poll_interval_seconds=300, claude_timeout_seconds=1200,
        stale_wip_minutes=60, label_wip="auto-fix:wip",
        label_done="auto-fix:done", label_failed="auto-fix:failed",
    )


def _mapping() -> dict[str, RepoConfig]:
    return {"project-a": RepoConfig("project-a", "https://github.com/org/project-a.git", "main", "npm test")}


def test_fetch_open_issues_parses_gh_json(monkeypatch):
    payload = json.dumps([
        {"number": 7, "title": "boom", "body": "stack trace",
         "labels": [{"name": "bug"}, {"name": "project-a"}],
         "updatedAt": "2026-05-20T10:00:00Z"},
    ])
    monkeypatch.setattr(shell, "run", lambda *a, **k: shell.ShellResult(0, payload, ""))
    issues = poller.fetch_open_issues("org/issues")
    assert issues == [Issue(7, "boom", "stack trace", ("bug", "project-a"), "2026-05-20T10:00:00Z")]


def test_find_candidates_selects_bug_with_repo_label():
    issue = Issue(1, "t", "b", ("bug", "project-a"), "2026-05-20T00:00:00Z")
    assert poller.find_candidates([issue], _settings(), _mapping()) == [issue]


def test_find_candidates_skips_without_bug_label():
    issue = Issue(1, "t", "b", ("project-a",), "2026-05-20T00:00:00Z")
    assert poller.find_candidates([issue], _settings(), _mapping()) == []


def test_find_candidates_skips_when_already_processed():
    issue = Issue(1, "t", "b", ("bug", "project-a", "auto-fix:done"), "2026-05-20T00:00:00Z")
    assert poller.find_candidates([issue], _settings(), _mapping()) == []


def test_find_candidates_skips_without_any_repo_label():
    issue = Issue(1, "t", "b", ("bug",), "2026-05-20T00:00:00Z")
    assert poller.find_candidates([issue], _settings(), _mapping()) == []
