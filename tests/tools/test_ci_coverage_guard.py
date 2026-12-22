"""TEST-OVERHAUL W0: the public-entry manifest and the coverage-diff guard."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import coverage_guard as guard  # noqa: E402

pytestmark = pytest.mark.tool_nightly

MODULE = "src/controller/thing.py"
SOURCE = '''"""Doc."""


def helper():
    """Only a docstring first."""
    return 1


def _private():
    return 2


class Thing:
    def start(self):
        return helper()

    def stop(self):
        return 0

    def stub(self):
        """Nothing to run."""

    def _hidden(self):
        return 3
'''


def test_manifest_covers_what_the_surface_ratchet_governs() -> None:
    entries = guard.manifest(ROOT)
    assert "src/pipeline/executor.py" in entries  # a module ceiling
    assert "JobService.cancel_job" in entries["src/controller/job_service.py"]
    outside = [module for module in entries if not module.startswith("src/controller/")]
    assert outside == ["src/pipeline/executor.py"]


def test_entry_points_are_public_names_with_a_body() -> None:
    assert sorted(guard.entry_points(SOURCE)) == ["Thing.start", "Thing.stop", "helper"]


def test_an_entry_point_is_exercised_only_when_its_body_runs() -> None:
    entries = {MODULE: guard.entry_points(SOURCE)}
    imported_only = {"files": {MODULE.replace("/", "\\"): {"executed_lines": [1, 4, 13, 14, 17]}}}
    assert guard.exercised(entries, imported_only) == set()
    body = entries[MODULE]["Thing.stop"][0][0]
    ran = {"files": {MODULE: {"executed_lines": [body]}}}
    assert guard.exercised(entries, ran) == {f"{MODULE}::Thing.stop"}


def test_undeclared_drops_fail_and_declared_ones_are_listed() -> None:
    entry = f"{MODULE}::Thing.stop"
    report, passed = guard.render({entry}, {entry}, {})
    assert not passed and f"NOT DECLARED: `{entry}`" in report
    for key in (entry, MODULE):
        report, passed = guard.render({entry}, {entry}, {key: "retired"})
        assert passed and f"declared: `{entry}` -- retired" in report


def test_unchanged_tests_are_searched_one_at_a_time_until_nothing_is_lost() -> None:
    entry = f"{MODULE}::Thing.stop"
    seen: list[str] = []

    def measure(test: str, _number: int, _remaining: float) -> set[str]:
        seen.append(test)
        return {entry} if test == "tests/test_1.py" else set()

    tests = [f"tests/test_{i}.py" for i in range(5)]
    assert guard.find_drops({entry}, set(), {entry}, lambda _m: tests, measure) == (set(), 0)
    assert seen == tests[:2]
    # An entry point whose code is gone is not a coverage drop.
    assert guard.find_drops({entry}, set(), set(), lambda _m: tests, measure) == (set(), 0)


def test_the_search_budget_is_checked_before_each_file_and_only_warns() -> None:
    entry = f"{MODULE}::Thing.stop"
    tests = [f"tests/test_{i}.py" for i in range(5)]
    budget = guard.SEARCH_BUDGET_S
    ticks = iter([0.0, 0.0, budget - 1.0, budget + 1.0])  # deadline, then one check per file
    ran: list[tuple[str, float]] = []

    def measure(test: str, _number: int, remaining: float) -> set[str]:
        ran.append((test, remaining))
        return set()

    lost, unchecked = guard.find_drops(
        {entry}, set(), {entry}, lambda _m: tests, measure, clock=lambda: next(ticks)
    )
    assert ran == [(tests[0], budget), (tests[1], 1.0)]
    assert (lost, unchecked) == ({entry}, 3)
    report, passed = guard.render({entry}, lost, {}, unchecked)
    assert passed and "budget exhausted, 3 files not checked" in report and entry in report

    def hang(test: str, _number: int, remaining: float) -> set[str]:
        raise subprocess.TimeoutExpired(test, remaining)

    assert guard.find_drops({entry}, set(), {entry}, lambda _m: tests, hang) == ({entry}, 5)


def test_one_unimportable_file_does_not_hide_what_the_others_cover(
    repo: Path, tmp_path: Path
) -> None:
    (repo / "tests/test_broken.py").write_text("import not_a_module\n", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    ran = guard.measure(repo, ["tests/test_broken.py", "tests/test_stop.py"], work, "x")
    assert ran == {f"{MODULE}::Thing.stop"}


def test_an_unfinished_pytest_run_is_not_counted_as_covering_nothing(
    repo: Path, tmp_path: Path
) -> None:
    interrupt = "def test_interrupt():\n    raise KeyboardInterrupt\n"
    (repo / "tests/test_interrupt.py").write_text(interrupt, encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    with pytest.raises(RuntimeError, match="pytest did not finish"):
        guard.measure(repo, ["tests/test_interrupt.py"], work, "x")


def _git(root: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", *identity, *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    files = {
        "pyproject.toml": '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
        "tools/ci/controller_surface_baseline.json": (
            '{"schema_version": 1, "metric": "physical_lines", "new_controller_limit": 600,'
            ' "ceilings": {}, "module_ceilings": {}}'
        ),
        "src/__init__.py": "",
        "src/controller/__init__.py": "",
        MODULE: SOURCE,
        "tests/__init__.py": "",
        "tests/test_start.py": (
            "from src.controller.thing import Thing\n\n\ndef test_start():\n    Thing().start()\n"
        ),
        "tests/test_stop.py": (
            "from src.controller.thing import Thing\n\n\ndef test_stop():\n    Thing().stop()\n"
        ),
    }
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "branch", "base")
    return root


def test_adding_tests_needs_no_run(repo: Path) -> None:
    (repo / "tests/test_more.py").write_text("def test_more():\n    pass\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "add")
    assert guard.changed_tests("base", "HEAD", root=repo) == ([], ["tests/test_more.py"])


def test_deleting_the_only_test_of_an_entry_point_fails_until_declared(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    (repo / "tests/test_stop.py").unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "drop the stop test")
    assert guard.changed_tests("base", "HEAD", root=repo) == (["tests/test_stop.py"], [])

    assert guard.run("base", "HEAD", root=repo, work=tmp_path / "w1") == 1
    out = capsys.readouterr().out
    assert f"NOT DECLARED: `{MODULE}::Thing.stop`" in out
    assert "Thing.start" not in out

    _git(
        repo, "commit", "-q", "--allow-empty", "-m", f"say so\n\nCoverage-Drop: {MODULE} -- retired"
    )
    assert guard.run("base", "HEAD", root=repo, work=tmp_path / "w2") == 0
    assert "-- retired" in capsys.readouterr().out
    worktrees = subprocess.run(
        ["git", "worktree", "list"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout
    assert len(worktrees.strip().splitlines()) == 1


def test_a_file_that_only_joins_the_nightly_list_needs_no_run(repo: Path) -> None:
    start, stop = repo / "tests/test_start.py", repo / "tests/test_stop.py"
    mark = "pytestmark = pytest.mark.tool_nightly\n"
    start.write_text("import pytest\n" + start.read_text("utf-8") + mark, encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "mark one")
    assert guard.changed_tests("base", "HEAD", root=repo) == ([], [])

    # The marker does not hide another change in the same file.
    body = stop.read_text("utf-8").replace("Thing().stop()", "Thing()")
    stop.write_text("import pytest\n" + body + mark, encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "mark and gut the other")
    assert guard.changed_tests("base", "HEAD", root=repo) == (
        ["tests/test_stop.py"],
        ["tests/test_stop.py"],
    )


def test_only_the_nightly_marker_is_overlooked() -> None:
    plain = guard.without_nightly_mark("pytestmark = pytest.mark.journey\n")
    both = "pytestmark = [pytest.mark.journey, pytest.mark.tool_nightly]\n"
    assert guard.without_nightly_mark(both) == plain
    assert guard.without_nightly_mark("pytestmark = pytest.mark.tool_nightly\n") != plain
