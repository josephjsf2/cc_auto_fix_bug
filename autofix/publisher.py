"""Stage 5: commit the fix, push the branch, open the PR, comment on the issue."""
from __future__ import annotations

from pathlib import Path

from . import shell
from .config import Settings
from .mapping import RepoConfig
from .poller import Issue

# Wall-clock cap for git/gh network operations so a hung push or API call
# (e.g. a stuck credential prompt) cannot block the daemon indefinitely.
NETWORK_TIMEOUT_SECONDS = 120


def publish(
    issue: Issue,
    repo_config: RepoConfig,
    workspace_path: Path,
    branch: str,
    fix_summary: str,
    settings: Settings,
) -> str:
    """Commit, push, and open a PR. Returns the PR URL."""
    issue_ref = f"{settings.unified_repo}#{issue.number}"
    commit_message = (
        f"fix: {issue.title}\n\n"
        f"{fix_summary}\n\n"
        f"Fixes {issue_ref}"
    )

    for args in (
        ["git", "add", "-A"],
        ["git", "commit", "-m", commit_message],
        ["git", "push", "-u", "origin", branch],
    ):
        result = shell.run(args, cwd=workspace_path, timeout=NETWORK_TIMEOUT_SECONDS)
        if not result.ok:
            raise RuntimeError(f"{' '.join(args[:2])} failed: {result.stderr.strip()}")

    pr_body = (
        f"Automated fix for {issue_ref}.\n\n"
        f"{fix_summary}\n\n"
        f"Fixes {issue_ref}"
    )
    pr = shell.run([
        "gh", "pr", "create",
        "--base", repo_config.default_branch,
        "--head", branch,
        "--title", f"fix: {issue.title}",
        "--body", pr_body,
    ], cwd=workspace_path, timeout=NETWORK_TIMEOUT_SECONDS)
    if not pr.ok:
        raise RuntimeError(f"gh pr create failed: {pr.stderr.strip()}")
    return pr.stdout.strip()


def comment(repo: str, issue_number: int, body: str) -> None:
    """Post a comment on an issue in the given repo."""
    shell.check(
        shell.run([
            "gh", "issue", "comment", str(issue_number),
            "--repo", repo, "--body", body,
        ]),
        "gh issue comment",
    )
