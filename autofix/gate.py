"""Stage 4: the authoritative quality gate — the orchestrator runs tests itself."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import shell
from .mapping import RepoConfig


@dataclass(frozen=True)
class GateResult:
    passed: bool
    output: str


def run_tests(
    repo_config: RepoConfig,
    workspace_path: Path,
    timeout: int | None = None,
) -> GateResult:
    """Run the repo's test command independently of claude. This result is authoritative.

    A ``timeout`` (seconds) caps a hanging test suite; on expiry shell.run raises
    ShellTimeout, which the orchestrator treats as a terminal failure for the issue.
    """
    result = shell.run(
        ["bash", "-c", repo_config.test_command],
        cwd=workspace_path,
        timeout=timeout,
    )
    output = f"{result.stdout}\n{result.stderr}".strip()
    return GateResult(passed=result.ok, output=output)
