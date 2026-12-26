"""ORCH-HANDOVER-PACK: the orchestrator's helper scripts are harmless without arguments and do their sums."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools.orchestrator import golden_from_log, merge_order, union

pytestmark = pytest.mark.tool_nightly

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "tools" / "orchestrator"


def _run(*command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(command), cwd=ROOT, capture_output=True, text=True)


@pytest.mark.parametrize(
    "name",
    ["features_order.py", "golden_from_log.py", "guard.py", "union.py", "vocabulary.py"],
)
def test_python_script_without_arguments_only_prints_help(name: str) -> None:
    result = _run(sys.executable, "-B", str(HERE / name))
    assert result.returncode == 0, result.stderr
    assert "usage:" in result.stdout


def test_merge_order_help() -> None:
    result = _run(sys.executable, "-B", str(HERE / "merge_order.py"), "--help")
    assert result.returncode == 0, result.stderr
    assert "usage:" in result.stdout


def test_shell_scripts_print_usage_for_help() -> None:
    scripts = sorted(path for path in HERE.glob("*.sh") if path.name != "gh_env.sh")
    assert len(scripts) == 6
    for path in scripts:
        assert b"\r" not in path.read_bytes(), path.name
        if os.name == "nt":  # "bash" there may be another system's; the text is checked above
            continue
        result = _run("bash", str(path), "--help")
        assert result.returncode == 0, (path.name, result.stderr)
        assert "usage:" in result.stdout, path.name


def test_push_refuses_main() -> None:
    if os.name == "nt":
        assert "main|master" in (HERE / "push.sh").read_text(encoding="utf-8")
        return
    result = _run("bash", str(HERE / "push.sh"), ".", "main", str(HERE / "push.sh"))
    assert result.returncode == 2


def test_union_keeps_both_sides_and_line_endings() -> None:
    data = b"a\r\n<<<<<<< HEAD\r\nours\r\n=======\r\ntheirs\r\n>>>>>>> main\r\nz\r\n"
    assert union.keep_both(data) == (b"a\r\nours\r\ntheirs\r\nz\r\n", 1)
    with pytest.raises(ValueError):
        union.keep_both(b"Title\n=======\n")


def test_golden_difference_is_applied_once() -> None:
    log = "\n".join(
        f"2026-01-01T00:00:00Z E   {text}"
        for text in ("Skipping 3 identical items", "  {", '-  "a": 1', '+  "a": 2', "  }")
    )
    stored = '{\n "a": 1\n}\n'
    assert golden_from_log.apply(stored, golden_from_log.diff_rows(log)) == '{\n "a": 2\n}\n'


def test_merge_order_names_only_shared_files_and_takes_the_newest_run() -> None:
    assert merge_order.overlap(["b", "a", "c"], ["a", "d", "b"]) == ["a", "b"]
    runs = [{"createdAt": "2026-01-02T00:00:00Z"}, {"createdAt": "2026-01-01T00:00:00Z"}]
    assert merge_order.ci_started(runs) == "2026-01-02T00:00:00Z"
    assert merge_order.ci_started([]) is None
