"""Thin subprocess wrapper. The single seam for stubbing external commands."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ShellResult:
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class ShellTimeout(Exception):
    """A command exceeded its timeout."""


class TransientError(Exception):
    """A retryable failure (rate limit, network, quota). Do not mark issue failed."""


RATE_LIMIT_MARKERS = ("rate limit", "submitted too quickly", "try again later")


def run(
    args: list[str],
    cwd: Path | str | None = None,
    timeout: int | None = None,
) -> ShellResult:
    """Run a command, capturing output. Raises ShellTimeout on timeout."""
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            timeout=timeout,
            capture_output=True,
            text=True,
        )
    except subprocess.TimeoutExpired as exc:
        raise ShellTimeout(
            f"command timed out after {timeout}s: "
            f"{' '.join(str(a) for a in args)}"
        ) from exc
    return ShellResult(proc.returncode, proc.stdout, proc.stderr)


def check(result: ShellResult, action: str) -> ShellResult:
    """Return result if ok; else raise TransientError for rate limits, RuntimeError otherwise."""
    if result.ok:
        return result
    stderr = result.stderr.lower()
    if any(marker in stderr for marker in RATE_LIMIT_MARKERS):
        raise TransientError(f"{action}: rate limited — {result.stderr.strip()}")
    raise RuntimeError(f"{action} failed: {result.stderr.strip()}")
