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
