"""Orchestrator: one poll-process cycle of the 5-stage pipeline."""
from __future__ import annotations

import argparse
import fcntl
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from . import config, fixer, gate, mapping, poller, publisher, shell, state, workspace

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "config"
LOCK_PATH = REPO_ROOT / ".autofix.lock"


def _log(message: str) -> None:
    print(f"[{datetime.now().isoformat(timespec='seconds')}] {message}", flush=True)


def _fail(
    settings: config.Settings,
    issue: poller.Issue,
    reason: str,
    log_path: str | None = None,
) -> None:
    """Mark an issue failed and comment. Best-effort: never raises."""
    try:
        state.mark_failed(settings, issue.number)
        body = f"🤖 自動修復未完成:{reason}"
        if log_path:
            body += f"\n\nLog: `{log_path}`"
        publisher.comment(settings.unified_repo, issue.number, body)
    except Exception as exc:  # noqa: BLE001 - best effort
        _log(f"warning: could not record failure for #{issue.number}: {exc}")


def process_issue(
    issue: poller.Issue,
    settings: config.Settings,
    mapping_table: dict[str, mapping.RepoConfig],
    dry_run: bool,
) -> None:
    """Run the 5-stage pipeline for one candidate issue."""
    _log(f"processing issue #{issue.number}: {issue.title}")
    if dry_run:
        repo_labels = [label for label in issue.labels if label in mapping_table]
        _log(f"[dry-run] would fix #{issue.number} via repo label(s) {repo_labels}")
        return

    state.claim(settings, issue.number)  # Stage 1: Claim
    repo_config = None
    try:
        # Stage 2: Resolve
        repo_labels = [label for label in issue.labels if label in mapping_table]
        if not repo_labels:
            _fail(settings, issue, "issue 無對應的 repo label")
            return
        if len(repo_labels) > 1:
            _fail(settings, issue, f"issue 帶多個 repo label:{repo_labels}")
            return
        repo_config = mapping_table[repo_labels[0]]

        # Stage 3: Fix
        workspace_path, branch = workspace.prepare(repo_config, issue.number)
        fix_result = fixer.fix(issue, repo_config, workspace_path, settings)
        if not fix_result.success:
            _fail(settings, issue, f"修復未完成:{fix_result.summary}", fix_result.log_path)
            return

        # Stage 4: Gate (authoritative)
        gate_result = gate.run_tests(repo_config, workspace_path,
                                     timeout=settings.claude_timeout_seconds)
        if not gate_result.passed:
            _fail(settings, issue, "修復後測試未通過權威關卡", fix_result.log_path)
            return

        # Stage 5: Publish
        pr_url = publisher.publish(issue, repo_config, workspace_path, branch,
                                   fix_result.summary, settings)
        state.mark_done(settings, issue.number)
        publisher.comment(settings.unified_repo, issue.number,
                          f"🤖 已自動修復並開啟 PR:{pr_url}")
        _log(f"issue #{issue.number} done: {pr_url}")

    except shell.TransientError as exc:
        state.release_wip(settings, issue.number)
        _log(f"issue #{issue.number} transient failure, will retry: {exc}")
    except Exception as exc:  # noqa: BLE001 - terminal failure for this issue
        _fail(settings, issue, f"未預期錯誤:{exc}")
    finally:
        if repo_config is not None:
            workspace.cleanup(repo_config)


def run_once(
    settings: config.Settings,
    mapping_table: dict[str, mapping.RepoConfig],
    dry_run: bool = False,
) -> None:
    """One full poll-process cycle."""
    issues = poller.fetch_open_issues(settings.unified_repo)

    for issue in issues:  # stale-wip recovery
        if state.is_stale_wip(issue, settings):
            _log(f"recovering stale wip on issue #{issue.number}")
            if not dry_run:
                state.release_wip(settings, issue.number)

    candidates = poller.find_candidates(issues, settings, mapping_table)
    _log(f"{len(candidates)} candidate issue(s)")
    for issue in candidates:
        # Per-issue isolation (spec §8): one issue must never abort the batch.
        try:
            process_issue(issue, settings, mapping_table, dry_run)
        except Exception as exc:  # noqa: BLE001 - keep processing remaining issues
            _log(f"unexpected error processing issue #{issue.number}: {exc}")


@contextmanager
def _single_instance(lock_path: Path) -> Iterator[None]:
    """Prevent overlapping runs."""
    handle = open(lock_path, "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        # A concurrent run is normal for overlapping launchd ticks — not an error.
        _log("another auto-fix run is in progress; exiting.")
        raise SystemExit(0)
    try:
        yield
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="auto-fix daemon: one poll-process cycle")
    parser.add_argument("--dry-run", action="store_true",
                        help="poll and resolve only; do not clone, fix, or open PRs")
    parser.add_argument("--config-dir", default=str(CONFIG_DIR),
                        help="directory holding settings.yml and repos.yml")
    args = parser.parse_args()

    config_dir = Path(args.config_dir)
    settings = config.load_settings(config_dir / "settings.yml")
    mapping_table = mapping.load_mapping(config_dir / "repos.yml")

    with _single_instance(LOCK_PATH):
        _log(f"auto-fix run start (dry_run={args.dry_run})")
        run_once(settings, mapping_table, dry_run=args.dry_run)
        _log("auto-fix run complete")


if __name__ == "__main__":
    main()
