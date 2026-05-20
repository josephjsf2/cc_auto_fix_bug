"""Fetch issues from the unified repo and filter to fixable candidates."""
from __future__ import annotations

import json
from dataclasses import dataclass

from . import shell
from .config import Settings
from .mapping import RepoConfig


@dataclass(frozen=True)
class Issue:
    number: int
    title: str
    body: str
    labels: tuple[str, ...]
    updated_at: str  # ISO-8601 string from GitHub (e.g. 2026-05-20T10:00:00Z)


def fetch_open_issues(unified_repo: str) -> list[Issue]:
    """Return all open issues in the unified repo."""
    result = shell.check(
        shell.run([
            "gh", "issue", "list",
            "--repo", unified_repo,
            "--state", "open",
            "--json", "number,title,body,labels,updatedAt",
            "--limit", "200",
        ]),
        "gh issue list",
    )
    issues = []
    for item in json.loads(result.stdout):
        labels = tuple(label["name"] for label in item["labels"])
        issues.append(Issue(
            number=item["number"],
            title=item["title"],
            body=item["body"] or "",
            labels=labels,
            updated_at=item["updatedAt"],
        ))
    return issues


def find_candidates(
    issues: list[Issue],
    settings: Settings,
    mapping: dict[str, RepoConfig],
) -> list[Issue]:
    """Filter: has bug label + >=1 repo label + no auto-fix:* label."""
    autofix_labels = {settings.label_wip, settings.label_done, settings.label_failed}
    candidates = []
    for issue in issues:
        label_set = set(issue.labels)
        if settings.bug_label not in label_set:
            continue
        if autofix_labels & label_set:
            continue
        if not any(label in mapping for label in issue.labels):
            continue
        candidates.append(issue)
    return candidates
