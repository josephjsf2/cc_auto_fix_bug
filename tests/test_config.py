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
    assert settings.poll_interval_seconds == 300
    assert settings.claude_timeout_seconds == 1200
    assert settings.stale_wip_minutes == 60
    assert settings.label_wip == "auto-fix:wip"
    assert settings.label_done == "auto-fix:done"
    assert settings.label_failed == "auto-fix:failed"
