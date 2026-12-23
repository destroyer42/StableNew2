"""TEST-TOOLS-NIGHTLY: marked tool tests run nightly and when a change can reach them; a left-out file never passes."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import census_shards as cs  # noqa: E402
import nightly_policy as np  # noqa: E402
import pr_selection as ps  # noqa: E402
import validation_plan as vp  # noqa: E402

pytestmark = pytest.mark.tool_nightly

ACTIVE = cs.active_test_files(ROOT)
MARKED = set(np.marked(ACTIVE, root=ROOT))
USAGE = "tests/tools/test_usage_report.py"
UNRELATED = "src/utils/a_file_no_test_knows_9137.py"


def runs(*changed: str, event: str = "pull_request") -> set[str]:
    return MARKED - set(np.left_out(changed, ACTIVE, event=event, root=ROOT))


def test_the_marked_files_are_tool_tests_and_none_is_on_the_always_run_list() -> None:
    assert USAGE in MARKED
    assert all(path.startswith("tests/tools/") for path in MARKED)
    assert not MARKED & set(ps.always_run_files(ROOT, ACTIVE))
    assert np.refused(MARKED, ACTIVE, root=ROOT) == []


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
def test_nightly_and_manual_runs_leave_nothing_out(event: str) -> None:
    assert runs(UNRELATED, event=event) == MARKED


def test_a_push_to_main_leaves_every_marked_file_out() -> None:
    assert runs("tools/usage_report.py", event="push") == set()


def test_a_pull_request_runs_a_tool_test_only_when_its_change_reaches_it() -> None:
    assert USAGE not in runs(UNRELATED)
    assert USAGE in runs("tools/usage_report.py")
    assert USAGE in runs(USAGE)
    assert runs("pyproject.toml") == MARKED


@pytest.mark.parametrize("path", ["tools/ci/census_weights.py", ".github/workflows/ci.yml"])
def test_the_ci_tooling_tests_run_when_the_tooling_or_a_workflow_changes(path: str) -> None:
    tooling = {test for test in MARKED if test.startswith(np.CI_TEST_PREFIX)}
    assert tooling and tooling <= runs(path)
    assert not tooling <= runs("tools/ci/ruff_ratchet_baseline.json")


def test_the_plan_adds_reached_tool_tests_to_a_selection() -> None:
    plan = vp.classify(["tools/usage_report.py"], tests_root=ROOT)
    out = vp.leave_to_nightly(plan, "pull_request", ROOT)
    assert USAGE not in out.nightly_skip
    assert out.selection is not None
    if out.selection.scope == ps.AFFECTED:
        assert USAGE in out.selection.files
    assert set(vp.leave_to_nightly(plan, "push", ROOT).nightly_skip) == MARKED


def test_left_out_files_are_listed_and_not_counted_as_run(tmp_path: Path) -> None:
    active = [USAGE, "tests/tools/test_ci_affected_tests.py"]
    problems, evidence = cs.verify_results(
        1, tmp_path, root=ROOT, active=active + ps.always_run_files(ROOT, ACTIVE), nightly=[USAGE]
    )
    assert evidence["left_to_nightly"] == [USAGE]
    assert not any("must run" in problem for problem in problems)
    assert "left_to_nightly: 1 tool test files not run here" in cs.render_aggregate([], evidence)


def test_the_verdict_refuses_to_leave_out_a_file_that_must_run(tmp_path: Path) -> None:
    always = "tests/tools/test_ci_affected_tests.py"
    problems, _ = cs.verify_results(1, tmp_path, root=ROOT, active=ACTIVE, nightly=[always])
    assert any("must run" in problem and always in problem for problem in problems)
