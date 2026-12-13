"""The owner's real-PC shutdown check, scripts/run_shutdown_diag.ps1, must be able to run at all."""

from __future__ import annotations

from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "run_shutdown_diag.ps1"


def test_diag_script_closes_its_help_comment_before_its_commands() -> None:
    # An unclosed "<#" turns the whole script into one comment, which PowerShell refuses to parse.
    text = SCRIPT.read_text(encoding="utf-8")

    assert text.count("<#") == 1
    assert text.count("#>") == 1
    commands = text.split("#>", 1)[1]
    assert commands.lstrip().startswith("param(")
    assert "python -m pytest tests/system/test_shutdown_no_leaks.py" in commands
