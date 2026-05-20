#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PLIST_LABEL="com.joseph.autofix"
PLIST_NAME="$PLIST_LABEL.plist"
TARGET="$HOME/Library/LaunchAgents/$PLIST_NAME"
DOMAIN="gui/$(id -u)"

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
# Modern per-user agent API (launchctl load/unload is deprecated on macOS 13+).
launchctl bootout "$DOMAIN/$PLIST_LABEL" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$TARGET"

echo "==> done. The daemon runs every 5 minutes as your user."
echo "    First run may show a one-time macOS keychain prompt — approve it."
echo "    Tail logs with: tail -f logs/launchd.out.log"
