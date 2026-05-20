"""Manage per-repo isolated clone directories under workspaces/."""
from __future__ import annotations

import shutil
from pathlib import Path

from . import shell
from .mapping import RepoConfig

WORKSPACES_DIR = Path(__file__).resolve().parent.parent / "workspaces"


def prepare(
    repo_config: RepoConfig,
    issue_number: int,
    base_dir: Path = WORKSPACES_DIR,
) -> tuple[Path, str]:
    """Fresh-clone the repo into an isolated dir and create the fix branch.

    Returns (clone_path, branch_name). Raises TransientError if the clone fails
    (clone failures are usually network-related and worth retrying).
    """
    base_dir = Path(base_dir)
    base_dir.mkdir(parents=True, exist_ok=True)
    path = base_dir / repo_config.label
    branch = f"auto-fix/issue-{issue_number}"

    if path.exists():
        shutil.rmtree(path)

    # Full clone (not shallow): a fix branch pushed from a shallow clone can be
    # rejected with "shallow update not allowed" on repos with deep history.
    clone = shell.run([
        "gh", "repo", "clone", repo_config.slug, str(path),
        "--", "--branch", repo_config.default_branch,
    ])
    if not clone.ok:
        raise shell.TransientError(
            f"clone of {repo_config.slug} failed: {clone.stderr.strip()}"
        )

    checkout = shell.run(["git", "checkout", "-b", branch], cwd=path)
    if not checkout.ok:
        raise RuntimeError(f"git checkout failed: {checkout.stderr.strip()}")

    return path, branch


def cleanup(repo_config: RepoConfig, base_dir: Path = WORKSPACES_DIR) -> None:
    """Remove the repo's workspace directory."""
    path = Path(base_dir) / repo_config.label
    if path.exists():
        shutil.rmtree(path)
