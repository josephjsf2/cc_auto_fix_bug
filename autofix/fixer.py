"""Stage 3: invoke headless `claude` to fix the bug inside the workspace."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import shell
from .config import Settings
from .mapping import RepoConfig
from .poller import Issue

LOGS_DIR = Path(__file__).resolve().parent.parent / "logs"

# Markers in claude output that mean "retry later", not "this issue is unfixable".
QUOTA_MARKERS = ("usage limit", "rate limit", "quota", "try again later")

PROMPT_TEMPLATE = """\
You are fixing a bug in the repository at the current working directory.

## Bug report (GitHub issue #{number})

Title: {title}

{body}

## Your task

1. Reproduce and locate the bug.
2. Implement a minimal, correct fix. Do not make unrelated changes.
3. Run the test suite with: {test_command}
4. Iterate until the tests pass.
5. Self-review: confirm the change addresses the issue, introduces no obvious
   regression, and follows the repository's existing conventions.

When done, output a final line starting with `FIX-SUMMARY:` followed by a
one-line description of what you changed. If you cannot produce a working fix,
output a line starting with `FIX-FAILED:` followed by the reason.
"""


@dataclass(frozen=True)
class FixResult:
    success: bool
    summary: str
    log_path: str


def build_prompt(issue: Issue, repo_config: RepoConfig) -> str:
    return PROMPT_TEMPLATE.format(
        number=issue.number,
        title=issue.title,
        body=issue.body or "(no description provided)",
        test_command=repo_config.test_command,
    )


def _allowed_tools(repo_config: RepoConfig) -> list[str]:
    # NOTE: tuning point (spec §13). Widen Bash scope if claude needs build/install
    # steps beyond the test command.
    return [
        "Edit", "Read", "Grep", "Glob",
        f"Bash({repo_config.test_command}:*)",
        "Bash(git status:*)", "Bash(git diff:*)", "Bash(git log:*)",
    ]


def fix(
    issue: Issue,
    repo_config: RepoConfig,
    workspace_path: Path,
    settings: Settings,
    logs_dir: Path = LOGS_DIR,
) -> FixResult:
    """Run claude headlessly. Returns FixResult; raises TransientError on quota exhaustion."""
    logs_dir = Path(logs_dir)
    logs_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = logs_dir / f"issue-{issue.number}-{stamp}.log"

    prompt = build_prompt(issue, repo_config)
    args = [
        "claude", "-p", prompt,
        "--permission-mode", "acceptEdits",
        "--allowed-tools", *_allowed_tools(repo_config),
    ]

    try:
        result = shell.run(args, cwd=workspace_path,
                           timeout=settings.claude_timeout_seconds)
    except shell.ShellTimeout as exc:
        log_path.write_text(f"TIMEOUT: {exc}\n")
        return FixResult(False, f"claude timed out: {exc}", str(log_path))

    log_path.write_text(f"{result.stdout}\n--- stderr ---\n{result.stderr}")

    combined = (result.stdout + result.stderr).lower()
    if not result.ok and any(marker in combined for marker in QUOTA_MARKERS):
        raise shell.TransientError("claude usage limit reached; will retry")
    if not result.ok:
        return FixResult(False, f"claude exited {result.returncode}", str(log_path))

    summary_line = _extract_summary(result.stdout)
    if summary_line.startswith("FIX-FAILED:"):
        return FixResult(False, summary_line[len("FIX-FAILED:"):].strip(), str(log_path))
    if summary_line.startswith("FIX-SUMMARY:"):
        return FixResult(True, summary_line[len("FIX-SUMMARY:"):].strip(), str(log_path))
    return FixResult(False, "claude did not report a fix summary", str(log_path))


def _extract_summary(output: str) -> str:
    for line in reversed(output.splitlines()):
        line = line.strip()
        if line.startswith("FIX-SUMMARY:") or line.startswith("FIX-FAILED:"):
            return line
    return ""
