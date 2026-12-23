"""format_changed formats only what a change touched (RUFF-FORMAT-NOISE); temp git repo, no network."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import format_changed as fc  # noqa: E402

pytestmark = pytest.mark.tool_nightly

OLD = "def a( x ):\n    return  x\n\n\ndef b( y ):\n    return  y\n"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "old.py").write_text(OLD, encoding="utf-8")
    (tmp_path / "clean.py").write_text("x = 1\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "branch", "base")
    return tmp_path


def test_parse_ranges_reads_added_and_changed_lines_only() -> None:
    diff = "+++ b/a.py\n@@ -1,0 +2,3 @@\n+x\n@@ -9 +12 @@\n+y\n@@ -5,2 +7,0 @@\n-z\n+++ /dev/null\n"
    assert fc.parse_ranges(diff) == {"a.py": [(2, 4), (12, 12)]}


def test_baselined_file_is_formatted_only_on_changed_lines(repo: Path) -> None:
    (repo / "old.py").write_text(OLD.replace("def b( y ):", "def b( y,z ):"), encoding="utf-8")
    assert fc.run(repo, "base", False, {"old.py"}) == 0
    text = (repo / "old.py").read_text(encoding="utf-8")
    assert "def a( x ):" in text and "return  x" in text  # untouched function stays as it was
    assert "def b(y, z):" in text  # touched line is formatted


def test_formatted_file_and_new_file_are_formatted_whole(repo: Path) -> None:
    (repo / "clean.py").write_text("x  =  1\n", encoding="utf-8")
    (repo / "new.py").write_text("y  =  2\n", encoding="utf-8")
    assert fc.run(repo, "base", False, {"old.py"}) == 0
    assert (repo / "clean.py").read_text(encoding="utf-8") == "x = 1\n"
    assert (repo / "new.py").read_text(encoding="utf-8") == "y = 2\n"
    assert (repo / "old.py").read_text(encoding="utf-8") == OLD  # not changed, not touched


def test_check_mode_writes_nothing_and_fails_when_unformatted(repo: Path) -> None:
    (repo / "clean.py").write_text("x  =  1\n", encoding="utf-8")
    assert fc.run(repo, "base", True, set()) == 1
    assert (repo / "clean.py").read_text(encoding="utf-8") == "x  =  1\n"
    assert fc.run(repo, "base", False, set()) == 0
    assert fc.run(repo, "base", True, set()) == 0


def test_no_changes_is_ok_and_deleted_files_are_skipped(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert fc.run(repo, "base", True, set()) == 0
    (repo / "old.py").unlink()
    assert fc.run(repo, "base", True, set()) == 0
    assert "no changed Python files" in capsys.readouterr().out


def test_hunk_inside_a_body_formats_only_that_statement(repo: Path) -> None:
    body = "def f( a ):\n    x  =  1\n    y  =  2\n    z  =  3\n"
    (repo / "old.py").write_text(body, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "two")
    (repo / "old.py").write_text(body.replace("y  =  2", "y  =  4"), encoding="utf-8")
    assert fc.run(repo, "HEAD", False, {"old.py"}) == 0
    assert (repo / "old.py").read_text(
        encoding="utf-8"
    ) == "def f( a ):\n    x  =  1\n    y = 4\n    z  =  3\n"


def test_change_on_the_last_line_of_the_file(repo: Path) -> None:
    (repo / "old.py").write_text(OLD.replace("return  y", "return  y+1"), encoding="utf-8")
    assert fc.run(repo, "base", False, {"old.py"}) == 0
    assert (repo / "old.py").read_text(encoding="utf-8").endswith("def b( y ):\n    return y + 1\n")
