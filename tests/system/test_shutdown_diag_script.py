"""The owner's real-PC shutdown check, scripts/run_shutdown_diag.ps1, must be able to run at all."""

from __future__ import annotations

import contextlib
import tempfile
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace

import pytest

from tests.system import test_shutdown_no_leaks as leak_check

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "run_shutdown_diag.ps1"


def test_diag_script_closes_its_help_comment_before_its_commands() -> None:
    # An unclosed "<#" turns the whole script into one comment, which PowerShell refuses to parse.
    text = SCRIPT.read_text(encoding="utf-8")

    assert text.count("<#") == 1
    assert text.count("#>") == 1
    commands = text.split("#>", 1)[1]
    assert commands.lstrip().startswith("param(")
    assert "python -m pytest tests/system/test_shutdown_no_leaks.py" in commands


def test_leak_check_keeps_its_app_logs_outside_the_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The session guard fails the run for any write into the checkout. The leak check itself is opt-in,
    # so run its body here with the app launch and the process inspection stubbed out.
    log_files: list[Path] = []

    def fake_run(*, extra_env: dict[str, str], **_: object) -> CompletedProcess[str]:
        log_files.append(Path(extra_env["STABLENEW_LOG_FILE"]).resolve())
        return CompletedProcess(args=[], returncode=0)

    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(leak_check.journey_harness, "run_app_once", fake_run)
    monkeypatch.setattr(leak_check, "assert_no_stable_new_processes", lambda: None)
    monkeypatch.setattr(leak_check, "assert_no_webui_processes", lambda: None)
    monkeypatch.setenv("STABLENEW_SHUTDOWN_LEAK_ATTEMPTS", "1")

    # The real capsys.disabled() sends the location straight to the terminal; keep it capturable here.
    uncaptured = SimpleNamespace(disabled=contextlib.nullcontext)
    leak_check.test_shutdown_relaunch_leaves_no_processes(uncaptured)

    assert len(log_files) == 1
    assert not log_files[0].is_relative_to(ROOT)
    assert log_files[0].parent.is_dir()
    assert f"App logs: {log_files[0].parent}" in capsys.readouterr().out
