# Auto-Fix Daemon Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a local macOS background daemon that detects qualifying bug issues in a unified GitHub repo, fixes the matching code repo via headless `claude`, and opens a PR once tests pass.

**Architecture:** A Python package (`autofix/`) run once per invocation by a macOS LaunchAgent every 5 minutes. Each invocation polls open issues, recovers stale work, and runs a 5-stage pipeline (Claim → Resolve → Fix → Gate → Publish) per candidate issue. Issue labels are the cross-run state machine. All external commands (`gh`, `git`, `claude`) go through one `shell.py` wrapper so they can be stubbed in tests.

**Tech Stack:** Python 3.9+, `pyyaml`, `pytest`, `gh` CLI, `git`, `claude` CLI (subscription login), macOS `launchctl`.

**Source spec:** `docs/superpowers/specs/2026-05-20-auto-fix-daemon-design.md`

---

## File Structure

```
auto-fix/
├── autofix/                  # Python package
│   ├── __init__.py
│   ├── shell.py              # subprocess wrapper + error types (stub seam)
│   ├── config.py             # Settings dataclass + loader
│   ├── mapping.py            # RepoConfig + repos.yml loader/resolver
│   ├── poller.py             # Issue dataclass + fetch + candidate filter
│   ├── state.py              # issue-label state machine (claim/done/failed)
│   ├── workspace.py          # isolated clone dir prepare/cleanup
│   ├── fixer.py              # prompt builder + headless claude invocation
│   ├── gate.py               # authoritative test run
│   ├── publisher.py          # commit/push/PR + issue comment
│   └── main.py               # pipeline orchestration, lock, CLI entry
├── config/
│   ├── settings.yml          # daemon settings
│   └── repos.yml             # label → repo mapping table
├── tests/                    # pytest unit tests, one file per module
├── deploy/
│   ├── com.joseph.autofix.plist  # LaunchAgent definition
│   └── install.sh            # venv + launchctl install script
├── workspaces/               # per-repo isolated clones (gitignored)
├── logs/                     # run + per-issue claude logs (gitignored)
├── pyproject.toml
├── .gitignore
└── README.md
```

**Shared types** (each defined in its producing module, imported elsewhere):
`ShellResult` (shell), `Settings` (config), `RepoConfig` (mapping), `Issue` (poller), `FixResult` (fixer), `GateResult` (gate).

**Spec reconciliation:** spec §7 describes a candidate as having "exactly one repo label" while spec §6 stage 2 handles "multiple repo labels → failed". This plan resolves it so multiple-repo-label issues still become candidates and are surfaced to a human via `auto-fix:failed` + comment (rather than silently skipped). Candidate filter = has bug label + ≥1 repo label + no `auto-fix:*` label.

---

## Task 1: Project scaffold

**Files:**
- Create: `pyproject.toml`
- Modify: `.gitignore`
- Create: `autofix/__init__.py`
- Create: `config/settings.yml`
- Create: `config/repos.yml`

- [ ] **Step 1: Create `pyproject.toml`**

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "auto-fix"
version = "0.1.0"
requires-python = ">=3.9"
dependencies = ["pyyaml>=6.0"]

[project.optional-dependencies]
dev = ["pytest>=8.0"]

[tool.setuptools]
packages = ["autofix"]

[tool.pytest.ini_options]
pythonpath = ["."]
testpaths = ["tests"]
```

- [ ] **Step 2: Replace `.gitignore`**

```
workspaces/
logs/
.venv/
__pycache__/
.pytest_cache/
*.pyc
.autofix.lock
```

- [ ] **Step 3: Create `autofix/__init__.py`** (empty file)

```python
```

- [ ] **Step 4: Create `config/settings.yml`**

```yaml
unified_repo: org/issues
bug_label: bug
poll_interval_seconds: 300
claude_timeout_seconds: 1200
stale_wip_minutes: 60
labels:
  wip: auto-fix:wip
  done: auto-fix:done
  failed: auto-fix:failed
```

- [ ] **Step 5: Create `config/repos.yml`**

```yaml
repos:
  project-a:
    clone_url: https://github.com/org/project-a.git
    default_branch: main
    test_command: "npm test"
  project-b:
    clone_url: https://github.com/org/project-b.git
    default_branch: develop
    test_command: "./gradlew test"
```

- [ ] **Step 6: Create the venv and verify pytest runs**

Run:
```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]" && .venv/bin/pytest -q
```
Expected: pytest runs and reports `no tests ran` (exit 5) — confirms the project is importable.

- [ ] **Step 7: Commit**

```bash
git add pyproject.toml .gitignore autofix/__init__.py config/settings.yml config/repos.yml
git commit -m "chore: scaffold auto-fix python project"
```

---

## Task 2: shell.py — subprocess wrapper

**Files:**
- Create: `autofix/shell.py`
- Test: `tests/test_shell.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_shell.py
import pytest
from autofix import shell


def test_run_captures_output_and_returncode():
    result = shell.run(["python3", "-c", "print('hello')"])
    assert result.returncode == 0
    assert result.ok is True
    assert result.stdout.strip() == "hello"


def test_run_reports_failure():
    result = shell.run(["python3", "-c", "import sys; sys.exit(3)"])
    assert result.returncode == 3
    assert result.ok is False


def test_run_raises_on_timeout():
    with pytest.raises(shell.ShellTimeout):
        shell.run(["python3", "-c", "import time; time.sleep(5)"], timeout=1)


def test_check_passes_ok_result_through():
    ok = shell.ShellResult(0, "out", "")
    assert shell.check(ok, "noop") is ok


def test_check_raises_transient_on_rate_limit():
    rl = shell.ShellResult(1, "", "API rate limit exceeded")
    with pytest.raises(shell.TransientError):
        shell.check(rl, "gh call")


def test_check_raises_runtime_on_other_failure():
    bad = shell.ShellResult(1, "", "something broke")
    with pytest.raises(RuntimeError):
        shell.check(bad, "gh call")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_shell.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'autofix.shell'`

- [ ] **Step 3: Write `autofix/shell.py`**

```python
"""Thin subprocess wrapper. The single seam for stubbing external commands."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass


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


def run(args, cwd=None, timeout=None) -> ShellResult:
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
            f"command timed out after {timeout}s: {' '.join(args)}"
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_shell.py -v`
Expected: PASS (6 passed)

- [ ] **Step 5: Commit**

```bash
git add autofix/shell.py tests/test_shell.py
git commit -m "feat: add shell subprocess wrapper with error types"
```

---

## Task 3: config.py — settings loader

**Files:**
- Create: `autofix/config.py`
- Test: `tests/test_config.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_config.py
from autofix.config import load_settings


def test_load_settings_reads_all_fields(tmp_path):
    cfg = tmp_path / "settings.yml"
    cfg.write_text(
        "unified_repo: org/issues\n"
        "bug_label: bug\n"
        "poll_interval_seconds: 300\n"
        "claude_timeout_seconds: 1200\n"
        "stale_wip_minutes: 60\n"
        "labels:\n"
        "  wip: auto-fix:wip\n"
        "  done: auto-fix:done\n"
        "  failed: auto-fix:failed\n"
    )
    settings = load_settings(cfg)
    assert settings.unified_repo == "org/issues"
    assert settings.bug_label == "bug"
    assert settings.claude_timeout_seconds == 1200
    assert settings.stale_wip_minutes == 60
    assert settings.label_wip == "auto-fix:wip"
    assert settings.label_done == "auto-fix:done"
    assert settings.label_failed == "auto-fix:failed"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_config.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'autofix.config'`

- [ ] **Step 3: Write `autofix/config.py`**

```python
"""Daemon settings loaded from config/settings.yml."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Settings:
    unified_repo: str
    bug_label: str
    poll_interval_seconds: int
    claude_timeout_seconds: int
    stale_wip_minutes: int
    label_wip: str
    label_done: str
    label_failed: str


def load_settings(path) -> Settings:
    data = yaml.safe_load(Path(path).read_text())
    labels = data["labels"]
    return Settings(
        unified_repo=data["unified_repo"],
        bug_label=data["bug_label"],
        poll_interval_seconds=int(data["poll_interval_seconds"]),
        claude_timeout_seconds=int(data["claude_timeout_seconds"]),
        stale_wip_minutes=int(data["stale_wip_minutes"]),
        label_wip=labels["wip"],
        label_done=labels["done"],
        label_failed=labels["failed"],
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_config.py -v`
Expected: PASS (1 passed)

- [ ] **Step 5: Commit**

```bash
git add autofix/config.py tests/test_config.py
git commit -m "feat: add settings loader"
```

---

## Task 4: mapping.py — repo mapping table

**Files:**
- Create: `autofix/mapping.py`
- Test: `tests/test_mapping.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_mapping.py
import pytest
from autofix.mapping import load_mapping, resolve, RepoConfig, UnknownRepoLabel


def _write(tmp_path):
    cfg = tmp_path / "repos.yml"
    cfg.write_text(
        "repos:\n"
        "  project-a:\n"
        "    clone_url: https://github.com/org/project-a.git\n"
        "    default_branch: main\n"
        "    test_command: npm test\n"
    )
    return cfg


def test_load_mapping_builds_repo_config(tmp_path):
    mapping = load_mapping(_write(tmp_path))
    repo = mapping["project-a"]
    assert repo.label == "project-a"
    assert repo.default_branch == "main"
    assert repo.test_command == "npm test"


def test_repo_config_slug_strips_url(tmp_path):
    mapping = load_mapping(_write(tmp_path))
    assert mapping["project-a"].slug == "org/project-a"


def test_resolve_returns_config(tmp_path):
    mapping = load_mapping(_write(tmp_path))
    assert resolve("project-a", mapping).label == "project-a"


def test_resolve_unknown_label_raises(tmp_path):
    mapping = load_mapping(_write(tmp_path))
    with pytest.raises(UnknownRepoLabel):
        resolve("missing", mapping)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_mapping.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'autofix.mapping'`

- [ ] **Step 3: Write `autofix/mapping.py`**

```python
"""The label → repo mapping table (config/repos.yml)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class RepoConfig:
    label: str
    clone_url: str
    default_branch: str
    test_command: str

    @property
    def slug(self) -> str:
        """Derive owner/name from the clone URL, e.g. org/project-a."""
        s = self.clone_url.rstrip("/")
        if s.endswith(".git"):
            s = s[:-4]
        parts = s.split("/")
        return f"{parts[-2]}/{parts[-1]}"


class UnknownRepoLabel(Exception):
    """No mapping exists for the given label."""


def load_mapping(path):
    data = yaml.safe_load(Path(path).read_text())
    mapping = {}
    for label, info in data["repos"].items():
        mapping[label] = RepoConfig(
            label=label,
            clone_url=info["clone_url"],
            default_branch=info["default_branch"],
            test_command=info["test_command"],
        )
    return mapping


def resolve(repo_label: str, mapping) -> RepoConfig:
    if repo_label not in mapping:
        raise UnknownRepoLabel(f"no repo mapping for label: {repo_label}")
    return mapping[repo_label]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_mapping.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add autofix/mapping.py tests/test_mapping.py
git commit -m "feat: add repo mapping table"
```

---

## Task 5: poller.py — issue fetch and candidate filter

**Files:**
- Create: `autofix/poller.py`
- Test: `tests/test_poller.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_poller.py
import json

from autofix import poller, shell
from autofix.poller import Issue
from autofix.config import Settings
from autofix.mapping import RepoConfig


def _settings():
    return Settings(
        unified_repo="org/issues", bug_label="bug",
        poll_interval_seconds=300, claude_timeout_seconds=1200,
        stale_wip_minutes=60, label_wip="auto-fix:wip",
        label_done="auto-fix:done", label_failed="auto-fix:failed",
    )


def _mapping():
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_poller.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'autofix.poller'`

- [ ] **Step 3: Write `autofix/poller.py`**

```python
"""Fetch issues from the unified repo and filter to fixable candidates."""
from __future__ import annotations

import json
from dataclasses import dataclass

from . import shell


@dataclass(frozen=True)
class Issue:
    number: int
    title: str
    body: str
    labels: tuple
    updated_at: str  # ISO-8601 string from GitHub (e.g. 2026-05-20T10:00:00Z)


def fetch_open_issues(unified_repo: str):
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


def find_candidates(issues, settings, mapping):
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_poller.py -v`
Expected: PASS (5 passed)

- [ ] **Step 5: Commit**

```bash
git add autofix/poller.py tests/test_poller.py
git commit -m "feat: add issue poller and candidate filter"
```

---

## Task 6: state.py — issue-label state machine

**Files:**
- Create: `autofix/state.py`
- Test: `tests/test_state.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_state.py
from autofix import state, shell
from autofix.poller import Issue
from autofix.config import Settings


def _settings():
    return Settings(
        unified_repo="org/issues", bug_label="bug",
        poll_interval_seconds=300, claude_timeout_seconds=1200,
        stale_wip_minutes=60, label_wip="auto-fix:wip",
        label_done="auto-fix:done", label_failed="auto-fix:failed",
    )


def _record(monkeypatch):
    calls = []

    def fake_run(args, cwd=None, timeout=None):
        calls.append(args)
        return shell.ShellResult(0, "", "")

    monkeypatch.setattr(shell, "run", fake_run)
    return calls


def test_claim_adds_wip_label(monkeypatch):
    calls = _record(monkeypatch)
    state.claim(_settings(), 9)
    assert calls == [[
        "gh", "issue", "edit", "9", "--repo", "org/issues",
        "--add-label", "auto-fix:wip",
    ]]


def test_mark_done_removes_wip_and_adds_done(monkeypatch):
    calls = _record(monkeypatch)
    state.mark_done(_settings(), 9)
    assert ["gh", "issue", "edit", "9", "--repo", "org/issues",
            "--remove-label", "auto-fix:wip"] in calls
    assert ["gh", "issue", "edit", "9", "--repo", "org/issues",
            "--add-label", "auto-fix:done"] in calls


def test_is_stale_wip_true_for_old_wip():
    issue = Issue(1, "t", "b", ("auto-fix:wip",), "2026-05-20T00:00:00Z")
    now = __import__("datetime").datetime(2026, 5, 20, 2, 0, 0,
                                          tzinfo=__import__("datetime").timezone.utc)
    assert state.is_stale_wip(issue, _settings(), now=now) is True


def test_is_stale_wip_false_for_recent_wip():
    issue = Issue(1, "t", "b", ("auto-fix:wip",), "2026-05-20T01:30:00Z")
    now = __import__("datetime").datetime(2026, 5, 20, 2, 0, 0,
                                          tzinfo=__import__("datetime").timezone.utc)
    assert state.is_stale_wip(issue, _settings(), now=now) is False


def test_is_stale_wip_false_without_wip_label():
    issue = Issue(1, "t", "b", ("bug",), "2020-01-01T00:00:00Z")
    assert state.is_stale_wip(issue, _settings()) is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_state.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'autofix.state'`

- [ ] **Step 3: Write `autofix/state.py`**

```python
"""Issue-label state machine. Labels are the single source of truth across runs."""
from __future__ import annotations

from datetime import datetime, timezone

from . import shell


def _edit_label(settings, issue_number: int, action: str, label: str) -> None:
    """action is 'add' or 'remove'."""
    shell.check(
        shell.run([
            "gh", "issue", "edit", str(issue_number),
            "--repo", settings.unified_repo,
            f"--{action}-label", label,
        ]),
        f"gh issue edit --{action}-label",
    )


def claim(settings, issue_number: int) -> None:
    """Stage 1: mark the issue as in-progress so the next run skips it."""
    _edit_label(settings, issue_number, "add", settings.label_wip)


def mark_done(settings, issue_number: int) -> None:
    _edit_label(settings, issue_number, "remove", settings.label_wip)
    _edit_label(settings, issue_number, "add", settings.label_done)


def mark_failed(settings, issue_number: int) -> None:
    _edit_label(settings, issue_number, "remove", settings.label_wip)
    _edit_label(settings, issue_number, "add", settings.label_failed)


def release_wip(settings, issue_number: int) -> None:
    """Transient failure: drop wip so the issue is retried on the next run."""
    _edit_label(settings, issue_number, "remove", settings.label_wip)


def is_stale_wip(issue, settings, now=None) -> bool:
    """True if the issue carries the wip label and has been untouched too long."""
    if settings.label_wip not in issue.labels:
        return False
    now = now or datetime.now(timezone.utc)
    updated = datetime.fromisoformat(issue.updated_at.replace("Z", "+00:00"))
    age_minutes = (now - updated).total_seconds() / 60
    return age_minutes >= settings.stale_wip_minutes
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_state.py -v`
Expected: PASS (5 passed)

- [ ] **Step 5: Commit**

```bash
git add autofix/state.py tests/test_state.py
git commit -m "feat: add issue-label state machine"
```

---

## Task 7: workspace.py — isolated clone directory

**Files:**
- Create: `autofix/workspace.py`
- Test: `tests/test_workspace.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_workspace.py
import pytest
from autofix import workspace, shell
from autofix.mapping import RepoConfig


def _repo():
    return RepoConfig("project-a", "https://github.com/org/project-a.git", "main", "npm test")


def test_prepare_clones_and_branches(tmp_path, monkeypatch):
    calls = []

    def fake_run(args, cwd=None, timeout=None):
        calls.append(args)
        return shell.ShellResult(0, "", "")

    monkeypatch.setattr(shell, "run", fake_run)
    path, branch = workspace.prepare(_repo(), 42, base_dir=tmp_path)

    assert branch == "auto-fix/issue-42"
    assert path == tmp_path / "project-a"
    assert calls[0][:3] == ["gh", "repo", "clone"]
    assert "org/project-a" in calls[0]
    assert ["git", "checkout", "-b", "auto-fix/issue-42"] == calls[1]


def test_prepare_raises_transient_on_clone_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "run",
                        lambda *a, **k: shell.ShellResult(1, "", "network unreachable"))
    with pytest.raises(shell.TransientError):
        workspace.prepare(_repo(), 42, base_dir=tmp_path)


def test_cleanup_removes_directory(tmp_path):
    target = tmp_path / "project-a"
    target.mkdir()
    (target / "file.txt").write_text("x")
    workspace.cleanup(_repo(), base_dir=tmp_path)
    assert not target.exists()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_workspace.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'autofix.workspace'`

- [ ] **Step 3: Write `autofix/workspace.py`**

```python
"""Manage per-repo isolated clone directories under workspaces/."""
from __future__ import annotations

import shutil
from pathlib import Path

from . import shell

WORKSPACES_DIR = Path(__file__).resolve().parent.parent / "workspaces"


def prepare(repo_config, issue_number: int, base_dir=WORKSPACES_DIR):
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

    clone = shell.run([
        "gh", "repo", "clone", repo_config.slug, str(path),
        "--", "--branch", repo_config.default_branch, "--depth", "50",
    ])
    if not clone.ok:
        raise shell.TransientError(
            f"clone of {repo_config.slug} failed: {clone.stderr.strip()}"
        )

    checkout = shell.run(["git", "checkout", "-b", branch], cwd=path)
    if not checkout.ok:
        raise RuntimeError(f"git checkout failed: {checkout.stderr.strip()}")

    return path, branch


def cleanup(repo_config, base_dir=WORKSPACES_DIR) -> None:
    """Remove the repo's workspace directory."""
    path = Path(base_dir) / repo_config.label
    if path.exists():
        shutil.rmtree(path)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_workspace.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add autofix/workspace.py tests/test_workspace.py
git commit -m "feat: add isolated workspace management"
```

---

## Task 8: fixer.py — headless claude invocation

**Files:**
- Create: `autofix/fixer.py`
- Test: `tests/test_fixer.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_fixer.py
import pytest
from autofix import fixer, shell
from autofix.poller import Issue
from autofix.mapping import RepoConfig
from autofix.config import Settings


def _issue():
    return Issue(5, "login crashes", "NPE on submit", ("bug", "project-a"), "2026-05-20T00:00:00Z")


def _repo():
    return RepoConfig("project-a", "https://github.com/org/project-a.git", "main", "npm test")


def _settings():
    return Settings(
        unified_repo="org/issues", bug_label="bug",
        poll_interval_seconds=300, claude_timeout_seconds=1200,
        stale_wip_minutes=60, label_wip="auto-fix:wip",
        label_done="auto-fix:done", label_failed="auto-fix:failed",
    )


def test_build_prompt_includes_issue_and_test_command():
    prompt = fixer.build_prompt(_issue(), _repo())
    assert "login crashes" in prompt
    assert "NPE on submit" in prompt
    assert "npm test" in prompt


def test_fix_success_parses_summary(tmp_path, monkeypatch):
    out = "did things\nFIX-SUMMARY: guarded the null user object\n"
    monkeypatch.setattr(shell, "run", lambda *a, **k: shell.ShellResult(0, out, ""))
    result = fixer.fix(_issue(), _repo(), tmp_path, _settings(), logs_dir=tmp_path)
    assert result.success is True
    assert result.summary == "guarded the null user object"


def test_fix_reports_failure_when_claude_says_failed(tmp_path, monkeypatch):
    out = "tried\nFIX-FAILED: could not reproduce\n"
    monkeypatch.setattr(shell, "run", lambda *a, **k: shell.ShellResult(0, out, ""))
    result = fixer.fix(_issue(), _repo(), tmp_path, _settings(), logs_dir=tmp_path)
    assert result.success is False
    assert "could not reproduce" in result.summary


def test_fix_reports_failure_on_timeout(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise shell.ShellTimeout("timed out")

    monkeypatch.setattr(shell, "run", boom)
    result = fixer.fix(_issue(), _repo(), tmp_path, _settings(), logs_dir=tmp_path)
    assert result.success is False
    assert "timed out" in result.summary


def test_fix_raises_transient_on_quota_exhaustion(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "run",
                        lambda *a, **k: shell.ShellResult(1, "usage limit reached", ""))
    with pytest.raises(shell.TransientError):
        fixer.fix(_issue(), _repo(), tmp_path, _settings(), logs_dir=tmp_path)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_fixer.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'autofix.fixer'`

- [ ] **Step 3: Write `autofix/fixer.py`**

```python
"""Stage 3: invoke headless `claude` to fix the bug inside the workspace."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import shell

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


def build_prompt(issue, repo_config) -> str:
    return PROMPT_TEMPLATE.format(
        number=issue.number,
        title=issue.title,
        body=issue.body or "(no description provided)",
        test_command=repo_config.test_command,
    )


def _allowed_tools(repo_config):
    # NOTE: tuning point (spec §13). Widen Bash scope if claude needs build/install
    # steps beyond the test command.
    return [
        "Edit", "Read", "Grep", "Glob",
        f"Bash({repo_config.test_command}:*)",
        "Bash(git status:*)", "Bash(git diff:*)", "Bash(git log:*)",
    ]


def fix(issue, repo_config, workspace_path, settings, logs_dir=LOGS_DIR) -> FixResult:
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_fixer.py -v`
Expected: PASS (5 passed)

- [ ] **Step 5: Commit**

```bash
git add autofix/fixer.py tests/test_fixer.py
git commit -m "feat: add headless claude fixer"
```

---

## Task 9: gate.py — authoritative test run

**Files:**
- Create: `autofix/gate.py`
- Test: `tests/test_gate.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_gate.py
from autofix import gate, shell
from autofix.mapping import RepoConfig


def _repo():
    return RepoConfig("project-a", "https://github.com/org/project-a.git", "main", "npm test")


def test_run_tests_passes_when_command_succeeds(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "run", lambda *a, **k: shell.ShellResult(0, "all green", ""))
    result = gate.run_tests(_repo(), tmp_path)
    assert result.passed is True
    assert "all green" in result.output


def test_run_tests_fails_when_command_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(shell, "run", lambda *a, **k: shell.ShellResult(1, "", "2 failures"))
    result = gate.run_tests(_repo(), tmp_path)
    assert result.passed is False
    assert "2 failures" in result.output


def test_run_tests_invokes_the_repo_test_command(tmp_path, monkeypatch):
    captured = {}

    def fake_run(args, cwd=None, timeout=None):
        captured["args"] = args
        captured["cwd"] = cwd
        return shell.ShellResult(0, "", "")

    monkeypatch.setattr(shell, "run", fake_run)
    gate.run_tests(_repo(), tmp_path)
    assert captured["args"] == ["bash", "-c", "npm test"]
    assert captured["cwd"] == tmp_path
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_gate.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'autofix.gate'`

- [ ] **Step 3: Write `autofix/gate.py`**

```python
"""Stage 4: the authoritative quality gate — the orchestrator runs tests itself."""
from __future__ import annotations

from dataclasses import dataclass

from . import shell


@dataclass(frozen=True)
class GateResult:
    passed: bool
    output: str


def run_tests(repo_config, workspace_path) -> GateResult:
    """Run the repo's test command independently of claude. This result is authoritative."""
    result = shell.run(["bash", "-c", repo_config.test_command], cwd=workspace_path)
    output = f"{result.stdout}\n{result.stderr}".strip()
    return GateResult(passed=result.ok, output=output)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_gate.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add autofix/gate.py tests/test_gate.py
git commit -m "feat: add authoritative test gate"
```

---

## Task 10: publisher.py — PR creation and issue comments

**Files:**
- Create: `autofix/publisher.py`
- Test: `tests/test_publisher.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_publisher.py
from autofix import publisher, shell
from autofix.poller import Issue
from autofix.mapping import RepoConfig
from autofix.config import Settings


def _issue():
    return Issue(12, "crash on save", "body", ("bug", "project-a"), "2026-05-20T00:00:00Z")


def _repo():
    return RepoConfig("project-a", "https://github.com/org/project-a.git", "main", "npm test")


def _settings():
    return Settings(
        unified_repo="org/issues", bug_label="bug",
        poll_interval_seconds=300, claude_timeout_seconds=1200,
        stale_wip_minutes=60, label_wip="auto-fix:wip",
        label_done="auto-fix:done", label_failed="auto-fix:failed",
    )


def test_publish_commits_pushes_and_opens_pr(tmp_path, monkeypatch):
    calls = []

    def fake_run(args, cwd=None, timeout=None):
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
    assert ["git", "push", "-u", "origin", "auto-fix/issue-12"] == calls[2]
    pr_call = calls[3]
    assert pr_call[:3] == ["gh", "pr", "create"]
    # PR body references the unified-repo issue for cross-repo auto-close
    assert any("org/issues#12" in part for part in pr_call)


def test_comment_posts_to_unified_repo(monkeypatch):
    calls = []
    monkeypatch.setattr(shell, "run",
                        lambda args, cwd=None, timeout=None: calls.append(args) or shell.ShellResult(0, "", ""))
    publisher.comment("org/issues", 12, "hello")
    assert calls == [[
        "gh", "issue", "comment", "12", "--repo", "org/issues", "--body", "hello",
    ]]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_publisher.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'autofix.publisher'`

- [ ] **Step 3: Write `autofix/publisher.py`**

```python
"""Stage 5: commit the fix, push the branch, open the PR, comment on the issue."""
from __future__ import annotations

from . import shell


def publish(issue, repo_config, workspace_path, branch, fix_summary, settings) -> str:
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
        result = shell.run(args, cwd=workspace_path)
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
    ], cwd=workspace_path)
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_publisher.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add autofix/publisher.py tests/test_publisher.py
git commit -m "feat: add PR publisher and issue commenter"
```

---

## Task 11: main.py — pipeline orchestration

**Files:**
- Create: `autofix/main.py`
- Test: `tests/test_main.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_main.py
from autofix import main, state, workspace, fixer, gate, publisher, poller
from autofix.poller import Issue
from autofix.mapping import RepoConfig
from autofix.config import Settings
from autofix.fixer import FixResult
from autofix.gate import GateResult


def _settings():
    return Settings(
        unified_repo="org/issues", bug_label="bug",
        poll_interval_seconds=300, claude_timeout_seconds=1200,
        stale_wip_minutes=60, label_wip="auto-fix:wip",
        label_done="auto-fix:done", label_failed="auto-fix:failed",
    )


def _mapping():
    return {"project-a": RepoConfig("project-a", "https://github.com/org/project-a.git", "main", "npm test")}


def _issue(labels=("bug", "project-a")):
    return Issue(1, "boom", "trace", labels, "2026-05-20T00:00:00Z")


def _patch_pipeline(monkeypatch, events, *, fix_success=True, gate_pass=True):
    monkeypatch.setattr(state, "claim", lambda s, n: events.append(("claim", n)))
    monkeypatch.setattr(state, "mark_done", lambda s, n: events.append(("done", n)))
    monkeypatch.setattr(state, "mark_failed", lambda s, n: events.append(("failed", n)))
    monkeypatch.setattr(state, "release_wip", lambda s, n: events.append(("release", n)))
    monkeypatch.setattr(workspace, "prepare", lambda r, n, **k: ("/ws", "auto-fix/issue-1"))
    monkeypatch.setattr(workspace, "cleanup", lambda r, **k: events.append(("cleanup", r.label)))
    monkeypatch.setattr(fixer, "fix",
                        lambda *a, **k: FixResult(fix_success, "summary", "/log"))
    monkeypatch.setattr(gate, "run_tests",
                        lambda *a, **k: GateResult(gate_pass, "output"))
    monkeypatch.setattr(publisher, "publish", lambda *a, **k: "https://pr/1")
    monkeypatch.setattr(publisher, "comment", lambda *a, **k: events.append(("comment",)))


def test_process_issue_happy_path(monkeypatch):
    events = []
    _patch_pipeline(monkeypatch, events)
    main.process_issue(_issue(), _settings(), _mapping(), dry_run=False)
    assert ("claim", 1) in events
    assert ("done", 1) in events
    assert ("failed", 1) not in events


def test_process_issue_marks_failed_when_gate_fails(monkeypatch):
    events = []
    _patch_pipeline(monkeypatch, events, gate_pass=False)
    main.process_issue(_issue(), _settings(), _mapping(), dry_run=False)
    assert ("failed", 1) in events
    assert ("done", 1) not in events


def test_process_issue_marks_failed_on_multiple_repo_labels(monkeypatch):
    events = []
    _patch_pipeline(monkeypatch, events)
    mapping = {
        "project-a": RepoConfig("project-a", "https://github.com/org/project-a.git", "main", "npm test"),
        "project-b": RepoConfig("project-b", "https://github.com/org/project-b.git", "main", "npm test"),
    }
    main.process_issue(_issue(("bug", "project-a", "project-b")), _settings(), mapping, dry_run=False)
    assert ("failed", 1) in events


def test_run_once_recovers_stale_wip(monkeypatch):
    events = []
    stale = Issue(2, "old", "b", ("auto-fix:wip",), "2026-05-20T00:00:00Z")
    monkeypatch.setattr(poller, "fetch_open_issues", lambda repo: [stale])
    monkeypatch.setattr(poller, "find_candidates", lambda i, s, m: [])
    monkeypatch.setattr(state, "is_stale_wip", lambda issue, s, **k: True)
    monkeypatch.setattr(state, "release_wip", lambda s, n: events.append(("release", n)))
    main.run_once(_settings(), _mapping(), dry_run=False)
    assert ("release", 2) in events
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_main.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'autofix.main'`

- [ ] **Step 3: Write `autofix/main.py`**

```python
"""Orchestrator: one poll-process cycle of the 5-stage pipeline."""
from __future__ import annotations

import argparse
import fcntl
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import config, fixer, gate, mapping, poller, publisher, shell, state, workspace

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "config"
LOCK_PATH = REPO_ROOT / ".autofix.lock"


def _log(message: str) -> None:
    print(f"[{datetime.now().isoformat(timespec='seconds')}] {message}", flush=True)


def _fail(settings, issue, reason: str, log_path=None) -> None:
    """Mark an issue failed and comment. Best-effort: never raises."""
    try:
        state.mark_failed(settings, issue.number)
        body = f"🤖 自動修復未完成:{reason}"
        if log_path:
            body += f"\n\nLog: `{log_path}`"
        publisher.comment(settings.unified_repo, issue.number, body)
    except Exception as exc:  # noqa: BLE001 - best effort
        _log(f"warning: could not record failure for #{issue.number}: {exc}")


def process_issue(issue, settings, mapping_table, dry_run: bool) -> None:
    """Run the 5-stage pipeline for one candidate issue."""
    _log(f"processing issue #{issue.number}: {issue.title}")
    if dry_run:
        repo_labels = [l for l in issue.labels if l in mapping_table]
        _log(f"[dry-run] would fix #{issue.number} via repo label(s) {repo_labels}")
        return

    state.claim(settings, issue.number)  # Stage 1: Claim
    repo_config = None
    try:
        # Stage 2: Resolve
        repo_labels = [l for l in issue.labels if l in mapping_table]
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
        gate_result = gate.run_tests(repo_config, workspace_path)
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


def run_once(settings, mapping_table, dry_run: bool = False) -> None:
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
        process_issue(issue, settings, mapping_table, dry_run)


@contextmanager
def _single_instance(lock_path):
    """Prevent overlapping runs."""
    handle = open(lock_path, "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        raise SystemExit("another auto-fix run is in progress; exiting.")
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
```

- [ ] **Step 4: Run the full test suite**

Run: `.venv/bin/pytest -v`
Expected: PASS (all tests across all modules green)

- [ ] **Step 5: Commit**

```bash
git add autofix/main.py tests/test_main.py
git commit -m "feat: add pipeline orchestrator and CLI entry point"
```

---

## Task 12: Deployment — LaunchAgent and install script

**Files:**
- Create: `deploy/com.joseph.autofix.plist`
- Create: `deploy/install.sh`

- [ ] **Step 1: Create `deploy/com.joseph.autofix.plist`**

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.joseph.autofix</string>
    <key>ProgramArguments</key>
    <array>
        <string>/Users/joseph/Workspace/auto-fix/.venv/bin/python</string>
        <string>-m</string>
        <string>autofix.main</string>
    </array>
    <key>WorkingDirectory</key>
    <string>/Users/joseph/Workspace/auto-fix</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/Users/joseph/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    </dict>
    <key>StartInterval</key>
    <integer>300</integer>
    <key>RunAtLoad</key>
    <true/>
    <key>StandardOutPath</key>
    <string>/Users/joseph/Workspace/auto-fix/logs/launchd.out.log</string>
    <key>StandardErrorPath</key>
    <string>/Users/joseph/Workspace/auto-fix/logs/launchd.err.log</string>
</dict>
</plist>
```

Note: this is a **LaunchAgent** (installed under `~/Library/LaunchAgents/`) so it runs as the logged-in user with access to the login keychain where `claude` credentials live (spec §10). The `PATH` must let the daemon find `gh`, `claude`, `git`, and any test-runner executables (`node`, `gradle`, …) — extend it if a repo's test command needs more.

- [ ] **Step 2: Create `deploy/install.sh`**

```bash
#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PLIST_NAME="com.joseph.autofix.plist"
TARGET="$HOME/Library/LaunchAgents/$PLIST_NAME"

cd "$REPO_ROOT"

echo "==> creating venv and installing dependencies"
python3 -m venv .venv
.venv/bin/pip install --quiet -e ".[dev]"

echo "==> ensuring git uses gh for authentication"
gh auth setup-git

echo "==> creating runtime directories"
mkdir -p logs workspaces

echo "==> installing LaunchAgent"
mkdir -p "$HOME/Library/LaunchAgents"
cp "deploy/$PLIST_NAME" "$TARGET"
launchctl unload "$TARGET" 2>/dev/null || true
launchctl load "$TARGET"

echo "==> done. The daemon runs every 5 minutes as your user."
echo "    First run may show a one-time macOS keychain prompt — approve it."
echo "    Tail logs with: tail -f logs/launchd.out.log"
```

- [ ] **Step 3: Make the script executable and verify it parses**

Run:
```bash
chmod +x deploy/install.sh && bash -n deploy/install.sh && echo "syntax ok"
```
Expected: `syntax ok`

- [ ] **Step 4: Commit**

```bash
git add deploy/com.joseph.autofix.plist deploy/install.sh
git commit -m "feat: add LaunchAgent definition and install script"
```

---

## Task 13: README and end-to-end verification

**Files:**
- Create: `README.md`

- [ ] **Step 1: Create `README.md`**

````markdown
# auto-fix

A local macOS daemon that detects bug issues in a unified GitHub repo, fixes the
matching code repo with headless `claude`, and opens a PR once tests pass.

See the design spec at `docs/superpowers/specs/2026-05-20-auto-fix-daemon-design.md`.

## Prerequisites

- `gh` CLI logged in (`gh auth status`) with `repo` + `workflow` scopes
- `claude` CLI logged in with a Pro/Max subscription (`claude -p "hi"` works)
- Global git identity set (`git config --global user.name` / `user.email`) —
  used to author fix commits
- Python 3.9+

## Configuration

- `config/settings.yml` — unified repo, label names, intervals, timeouts
- `config/repos.yml` — the mapping table: each issue label → code repo

The unified repo must have these labels: `bug`, `auto-fix:wip`, `auto-fix:done`,
`auto-fix:failed`, plus one label per code repo matching `repos.yml`.

## Install

```bash
bash deploy/install.sh
```

This creates a venv, installs the package, and loads the LaunchAgent. The daemon
then runs every 5 minutes while you are logged into the Mac.

## How it works

A run polls open issues and, for each issue with a `bug` label + a repo label +
no `auto-fix:*` label, runs: Claim → Resolve → Fix → Gate → Publish. Tests must
pass the orchestrator's own authoritative run before a PR is opened; otherwise
the issue is labelled `auto-fix:failed` with an explanatory comment.

To re-queue a failed issue, remove its `auto-fix:failed` label.

## Manual run

```bash
.venv/bin/python -m autofix.main --dry-run   # poll + resolve only
.venv/bin/python -m autofix.main             # full pipeline, one cycle
```

## Tests

```bash
.venv/bin/pytest
```

## Known limitations

- Subscription quota is shared with interactive `claude` use; exhaustion is
  treated as a transient failure and retried next cycle.
- The `Bash` tool whitelist in `fixer.py` is scoped to the test command; widen
  it if claude needs build/install steps.
- Runs only while you are logged into the Mac (LaunchAgent + login keychain).
````

- [ ] **Step 2: Run the full test suite one final time**

Run: `.venv/bin/pytest -q`
Expected: PASS (all tests green)

- [ ] **Step 3: Dry-run against a real test repo**

Set up a throwaway repo + unified-repo test issue (labelled `bug` + a repo label
present in `repos.yml`), then run:
```bash
.venv/bin/python -m autofix.main --dry-run
```
Expected: log lines showing the issue detected and the repo label it resolved,
with no clone/PR side effects.

- [ ] **Step 4: Full end-to-end run against the test repo**

Run:
```bash
.venv/bin/python -m autofix.main
```
Expected: a branch + PR appear on the test code repo, and the test issue gets an
`auto-fix:done` label plus a comment linking the PR. Verify the one-time keychain
prompt is approved so future launchd-spawned runs are non-interactive.

- [ ] **Step 5: Commit**

```bash
git add README.md
git commit -m "docs: add README and verification checklist"
```

---

## Self-Review

**1. Spec coverage:**
- §3 execution environment → Task 12 (LaunchAgent)
- §3 issue→repo by label → Task 4 (mapping), Task 5 (candidate filter)
- §3 trigger = repo label + bug label → Task 5 `find_candidates`
- §3 quality gate → Task 9 (gate), Task 11 (gate-fail → `_fail`)
- §3 permission isolation → Task 7 (isolated clone), Task 8 (`acceptEdits` + whitelist)
- §6 five-stage pipeline → Task 11 `process_issue`
- §7 state machine + stale-wip recovery → Task 6, Task 11 `run_once`
- §8 transient vs terminal errors → Task 2 (`TransientError`/`check`), Task 7/8/11
- §10 LaunchAgent + keychain + quota note → Task 12, Task 13 README
- §11 config files → Task 1
- §12 testing: unit tests + `shell` stub seam + `--dry-run` → every task + Task 11
- All spec sections map to at least one task.

**2. Placeholder scan:** No TBD/TODO; every code step contains complete code; every test step contains real assertions. Clear.

**3. Type consistency:** `ShellResult`, `Settings`, `RepoConfig` (+`.slug`), `Issue`, `FixResult`, `GateResult` are defined once and used with consistent field names and signatures across tasks. `shell.run(args, cwd, timeout)`, `shell.check(result, action)`, `state.*(settings, issue_number)`, `workspace.prepare(repo_config, issue_number, base_dir)` are consistent everywhere they appear. Consistent.
