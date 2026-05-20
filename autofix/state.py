"""Issue-label state machine. Labels are the single source of truth across runs."""
from __future__ import annotations

from datetime import datetime, timezone

from . import shell
from .config import Settings
from .poller import Issue


def _edit_label(settings: Settings, issue_number: int, action: str, label: str) -> None:
    """action is 'add' or 'remove'."""
    shell.check(
        shell.run([
            "gh", "issue", "edit", str(issue_number),
            "--repo", settings.unified_repo,
            f"--{action}-label", label,
        ]),
        f"gh issue edit --{action}-label",
    )


def claim(settings: Settings, issue_number: int) -> None:
    """Stage 1: mark the issue as in-progress so the next run skips it."""
    _edit_label(settings, issue_number, "add", settings.label_wip)


def mark_done(settings: Settings, issue_number: int) -> None:
    _edit_label(settings, issue_number, "remove", settings.label_wip)
    _edit_label(settings, issue_number, "add", settings.label_done)


def mark_failed(settings: Settings, issue_number: int) -> None:
    _edit_label(settings, issue_number, "remove", settings.label_wip)
    _edit_label(settings, issue_number, "add", settings.label_failed)


def release_wip(settings: Settings, issue_number: int) -> None:
    """Transient failure: drop wip so the issue is retried on the next run."""
    _edit_label(settings, issue_number, "remove", settings.label_wip)


def is_stale_wip(issue: Issue, settings: Settings, now: datetime | None = None) -> bool:
    """True if the issue carries the wip label and has been untouched too long."""
    if settings.label_wip not in issue.labels:
        return False
    now = now or datetime.now(timezone.utc)
    updated = datetime.fromisoformat(issue.updated_at.replace("Z", "+00:00"))
    age_minutes = (now - updated).total_seconds() / 60
    return age_minutes >= settings.stale_wip_minutes
