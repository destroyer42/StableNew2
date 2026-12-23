"""AUDIT-25: the weekly coverage report script on fixture data, and the rules its workflow must keep."""

from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import coverage_report as cr  # noqa: E402

pytestmark = pytest.mark.tool_nightly

WORKFLOW = (ROOT / ".github" / "workflows" / "coverage_weekly.yml").read_text(encoding="utf-8")


def _file(statements: int, covered: int) -> dict:
    return {
        "summary": {
            "num_statements": statements,
            "covered_lines": covered,
            "missing_lines": statements - covered,
        }
    }


def _shard(data_dir: Path, index: int, *, rows: int = 1, empty_file: bool = False) -> None:
    path = data_dir / cr.SHARD_FILE.format(index=index)
    if empty_file:
        path.write_bytes(b"")
        return
    with sqlite3.connect(path) as db:
        db.execute("create table line_bits (file_id integer, context_id integer, numbits blob)")
        for i in range(rows):
            db.execute("insert into line_bits values (?, 1, x'01')", (i,))


def test_package_of_groups_by_top_level_package_under_src() -> None:
    assert cr.package_of("src/gui/views/a.py") == "gui"
    assert cr.package_of("src\\gui\\a.py") == "gui"
    assert cr.package_of("src/main.py") == cr.ROOT_PACKAGE
    assert cr.package_of("tools/ci/x.py") is None


def test_summarize_makes_one_row_per_package_and_a_total() -> None:
    report = {
        "files": {
            "src/gui/a.py": _file(10, 5),
            "src/gui/b.py": _file(10, 10),
            "src/utils/c.py": _file(4, 1),
            "src/main.py": _file(2, 2),
            "tools/outside.py": _file(100, 0),
        }
    }
    rows = cr.summarize(report)
    assert list(rows) == ["(src root)", "gui", "utils", "TOTAL"]
    assert rows["gui"] == {
        "files": 2,
        "statements": 20,
        "covered": 15,
        "missing": 5,
        "percent": 75.0,
    }
    assert rows["TOTAL"]["statements"] == 26 and rows["TOTAL"]["covered"] == 18
    assert rows["TOTAL"]["percent"] == 69.23


def test_render_is_one_table_with_a_row_per_package() -> None:
    text = cr.render(cr.summarize({"files": {"src/gui/a.py": _file(4, 3)}}), 5)
    assert "| `gui` | 1 | 4 | 3 | 1 | 75.00% |" in text
    assert "| **TOTAL** |" in text
    assert "branch coverage off" in text and "5 census shards" in text


def test_a_shard_without_data_is_a_problem_and_no_report_is_written(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    _shard(data, 0)
    _shard(data, 1, empty_file=True)
    _shard(data, 2, rows=0)
    problems = cr.shard_problems(data, 4)
    assert [p.split(":")[0] for p in problems] == ["shard 1", "shard 2", "shard 3"]
    out = tmp_path / "out"
    assert cr.main(["--data-dir", str(data), "--shards", "4", "--out-dir", str(out)]) == 1
    assert not out.exists()


def test_complete_shard_data_passes_the_check(tmp_path: Path) -> None:
    for i in range(5):
        _shard(tmp_path, i)
    assert cr.shard_problems(tmp_path, 5) == []


# --- the workflow rules --------------------------------------------------------------------------------------------


def test_workflow_triggers_weekly_and_on_demand_only_with_read_only_permissions() -> None:
    triggers = WORKFLOW[WORKFLOW.index("\non:") : WORKFLOW.index("\njobs:")]
    assert "workflow_dispatch:" in triggers and "schedule:" in triggers
    assert "pull_request" not in triggers and "push:" not in triggers
    assert re.search(r"^permissions:\n  contents: read\n", WORKFLOW, flags=re.MULTILINE)
    assert "write" not in re.sub(r"#.*", "", WORKFLOW)


def test_workflow_pins_actions_by_sha_sets_timeouts_and_runs_linux_only() -> None:
    uses = re.findall(r"uses: (\S+)", WORKFLOW)
    assert uses and all(re.search(r"@[0-9a-f]{40}$", u) for u in uses)
    assert WORKFLOW.count("timeout-minutes:") == WORKFLOW.count("runs-on:") == 2
    assert "windows" not in WORKFLOW.lower() and "macos" not in WORKFLOW.lower()
    assert WORKFLOW.count("pip install -r requirements-dev.txt") == 2
    assert WORKFLOW.count("cache: pip") == 2
    assert "3.11" not in WORKFLOW and "3.12" not in WORKFLOW


def test_workflow_runs_the_same_five_shards_under_coverage_and_never_gates_or_refreshes_timings() -> (
    None
):
    assert "shard: [0, 1, 2, 3, 4]" in WORKFLOW
    assert (
        "census_shards.py run-shard --shards 5" in WORKFLOW and "-- --cov --cov-report=" in WORKFLOW
    )
    assert "coverage_report.py" in WORKFLOW and "--shards 5" in WORKFLOW
    assert "needs: coverage-shard" in WORKFLOW
    code = re.sub(r"#.*", "", WORKFLOW)
    for forbidden in (
        "refresh-timings",
        "census_timings",
        "continue-on-error",
        "--cov-fail-under",
        "pull-requests",
    ):
        assert forbidden not in code
    assert "if-no-files-found: error" in WORKFLOW


def test_the_ci_workflow_job_list_is_untouched_and_relative_files_is_set() -> None:
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "coverage_report" not in ci
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    run_table = pyproject[
        pyproject.index("[tool.coverage.run]") : pyproject.index("[tool.coverage.report]")
    ]
    assert "relative_files = true" in run_table
    assert "branch" not in run_table


@pytest.mark.parametrize("name", ["import sys"])
def test_the_report_script_uses_the_standard_library_only(name: str) -> None:
    source = (ROOT / "tools" / "ci" / "coverage_report.py").read_text(encoding="utf-8")
    modules = set(re.findall(r"^(?:from|import) (\w+)", source, flags=re.MULTILINE))
    assert modules <= set(sys.stdlib_module_names) | {"__future__"}


def test_workflow_sets_the_coverage_data_file_through_the_step_environment() -> None:
    """The xvfb action runs every line of ``run`` as a bare command, so a ``VAR=value`` prefix exits 127."""

    start = WORKFLOW.index("GabrielBB/xvfb-action")
    step = WORKFLOW[start : WORKFLOW.index("Upload shard coverage data")]
    data_file = "coverage-data/coverage-shard-${{ matrix.shard }}.data"
    assert f"COVERAGE_FILE: {data_file}" in step and f"path: {data_file}" in WORKFLOW
    lines = step[step.index("run: |") :].splitlines()[1:]
    assert not [line for line in lines if re.match(r"\s*[A-Z_]+=", line)]
