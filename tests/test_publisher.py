# tests/test_publisher.py
from __future__ import annotations

from pathlib import Path

from autofix import publisher, shell
from autofix.poller import Issue
from autofix.mapping import RepoConfig
from autofix.config import Settings


def _issue() -> Issue:
    return Issue(12, "crash on save", "body", ("bug", "project-a"), "2026-05-20T00:00:00Z")


def _repo() -> RepoConfig:
    return RepoConfig("project-a", "https://github.com/org/project-a.git", "main", "npm test")


def _settings() -> Settings:
    return Settings(
        unified_repo="org/issues", bug_label="bug",
        poll_interval_seconds=300, claude_timeout_seconds=1200,
        stale_wip_minutes=60, label_wip="auto-fix:wip",
        label_done="auto-fix:done", label_failed="auto-fix:failed",
    )


def test_publish_commits_pushes_and_opens_pr(tmp_path, monkeypatch):
    calls: list[list[str]] = []

    def fake_run(
        args: list[str],
        cwd: Path | str | None = None,
        timeout: int | None = None,
    ) -> shell.ShellResult:
        calls.append(args)
        if args[:3] == ["gh", "pr", "create"]:
            return shell.ShellResult(0, "https://github.com/org/project-a/pull/3\n", "")
        return shell.ShellResult(0, "", "")

    monkeypatch.setattr(shell, "run", fake_run)
    url = publisher.publish(_issue(), _repo(), tmp_path,
                            "auto-fix/issue-12", "fixed the save path", _settings())

    assert url == "https://github.com/org/project-a/pull/3"
    assert ["git", "add", "-A"] == calls[0]
    assert calls[1][0:2] == ["git", "commit"]
    commit_msg = calls[1][calls[1].index("-m") + 1]
    assert "Fixes org/issues#12" in commit_msg
    assert ["git", "push", "-u", "origin", "auto-fix/issue-12"] == calls[2]
    pr_call = calls[3]
    assert pr_call[:3] == ["gh", "pr", "create"]
    assert any("org/issues#12" in part for part in pr_call)


def test_comment_posts_to_unified_repo(monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(shell, "run",
                        lambda args, cwd=None, timeout=None: calls.append(args) or shell.ShellResult(0, "", ""))
    publisher.comment("org/issues", 12, "hello")
    assert calls == [[
        "gh", "issue", "comment", "12", "--repo", "org/issues", "--body", "hello",
    ]]
