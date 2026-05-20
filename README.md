# auto-fix

A local macOS daemon that detects bug issues in a unified GitHub repo, fixes the
matching code repo with headless `claude`, and opens a PR once tests pass.

See the design spec at `docs/superpowers/specs/2026-05-20-auto-fix-daemon-design.md`.

## Prerequisites

- `gh` CLI logged in (`gh auth status`) with the `repo` scope (add `workflow`
  too only if fixes may touch `.github/workflows/` files)
- `claude` CLI logged in with a Pro/Max subscription (`claude -p "hi"` works)
- Global git identity set (`git config --global user.name` / `user.email`) —
  used to author fix commits
- Python 3.9+

## Configuration

- `config/settings.yml` — unified repo, label names, intervals, timeouts
- `config/repos.yml` — the mapping table: each issue label → code repo

Edit `config/repos.yml` before the first run — see the example entries already
in the file. Each repo needs `clone_url`, `default_branch`, and `test_command`.

The unified repo must have these labels: `bug`, `auto-fix:wip`, `auto-fix:done`,
`auto-fix:failed`, plus one label per code repo matching `repos.yml`.

## Install

```bash
bash deploy/install.sh
```

This creates a venv, installs the package, and loads the LaunchAgent. The daemon
then runs every 5 minutes while you are logged into the Mac.

Monitor it with `tail -f logs/launchd.out.log` (stdout) and `logs/launchd.err.log`
(stderr).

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
