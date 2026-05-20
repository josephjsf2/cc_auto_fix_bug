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
        if ":" in s:  # drop scheme (https://) or SSH host (git@host:)
            s = s.split(":", 1)[1]
        parts = s.split("/")
        return f"{parts[-2]}/{parts[-1]}"


class UnknownRepoLabel(Exception):
    """No mapping exists for the given label."""


def load_mapping(path: str | Path) -> dict[str, RepoConfig]:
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


def resolve(repo_label: str, mapping: dict[str, RepoConfig]) -> RepoConfig:
    if repo_label not in mapping:
        raise UnknownRepoLabel(f"no repo mapping for label: {repo_label}")
    return mapping[repo_label]
