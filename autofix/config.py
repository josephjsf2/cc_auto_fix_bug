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


def load_settings(path: str | Path) -> Settings:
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
