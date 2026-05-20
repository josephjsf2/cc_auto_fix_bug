# tests/test_mapping.py
from pathlib import Path

import pytest
from autofix.mapping import load_mapping, resolve, RepoConfig, UnknownRepoLabel


def _write(tmp_path: Path) -> Path:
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


def test_repo_config_slug_handles_ssh_url():
    repo = RepoConfig("x", "git@github.com:org/project-a.git", "main", "npm test")
    assert repo.slug == "org/project-a"


def test_resolve_returns_config(tmp_path):
    mapping = load_mapping(_write(tmp_path))
    assert resolve("project-a", mapping).label == "project-a"


def test_resolve_unknown_label_raises(tmp_path):
    mapping = load_mapping(_write(tmp_path))
    with pytest.raises(UnknownRepoLabel):
        resolve("missing", mapping)
