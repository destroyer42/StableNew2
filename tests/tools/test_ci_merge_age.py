"""PR-RUN-OLD-MAIN: a pull request run says how old its test merge is, and never fails for it."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import merge_age  # noqa: E402

pytestmark = pytest.mark.tool_nightly


def _git(root: Path, *args: str) -> None:
    command = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args]
    subprocess.run(command, cwd=root, check=True, capture_output=True)


def _commit(root: Path, message: str) -> None:
    _git(root, "commit", "-q", "--allow-empty", "-m", message)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A test merge of ``work`` checked out, built on the present tip of ``main``."""

    _git(tmp_path, "init", "-q", "-b", "main")
    _commit(tmp_path, "base")
    _git(tmp_path, "checkout", "-q", "-b", "work")
    _commit(tmp_path, "change")
    _git(tmp_path, "checkout", "-q", "--detach", "main")
    _git(tmp_path, "merge", "-q", "--no-ff", "-m", "test merge", "work")
    return tmp_path


def test_a_fresh_merge_says_so(repo: Path) -> None:
    assert "built on the newest main" in merge_age.line("main", root=repo)


def test_an_old_merge_names_the_distance_in_merges_and_what_a_rerun_does(repo: Path) -> None:
    _git(repo, "tag", "tested")
    _git(repo, "checkout", "-q", "main")
    for number in (1, 2):  # each merge brings two commits: the merges are counted, not the commits
        _git(repo, "checkout", "-q", "-b", f"other{number}")
        _commit(repo, "one")
        _commit(repo, "two")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--no-ff", "-m", "merged", f"other{number}")
    _git(repo, "checkout", "-q", "--detach", "tested")

    text = merge_age.line("main", root=repo)

    assert "2 merge(s) behind" in text and "Rerunning failed jobs keeps this old merge" in text
    assert "\n" not in text


def test_what_it_cannot_tell_is_said_and_never_fails(repo: Path) -> None:
    assert "unknown" in merge_age.line("origin/absent", root=repo)
    _git(repo, "checkout", "-q", "main")
    assert "not a merge" in merge_age.line("main", root=repo)
    assert merge_age.main(["--base", "origin/absent"]) == 0


def test_the_first_job_reports_it_on_pull_requests_only() -> None:
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    first = workflow[workflow.index("  required:\n") : workflow.index("  full-suite-shard:\n")]
    start = first.index("    - name: How old the test merge is")
    step = first[start : first.index("    - name: ", start + 1)]
    assert "if: github.event_name == 'pull_request'" in step
    assert "merge_age.py" in step and '"$GITHUB_STEP_SUMMARY" || true' in step
