"""Shadow misses are informational and distinguish absent evidence from an observed zero."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.ci import affected_shadow

pytestmark = pytest.mark.tool_nightly


@pytest.fixture
def evidence(tmp_path: Path) -> tuple[Path, Path]:
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "changed_files": [
                    "tests/unit/test_in.py",
                    "tests/unit/test_out.py",
                    "src/other.py",
                ],
                "affected_shadow": {
                    "selected_files": ["tests/unit/test_in.py"],
                    "selected_count": 1,
                    "full_count": 3,
                    "fallback_reason": "",
                },
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "census-shard-0.xml").write_text(
        """<testsuites><testsuite>
        <testcase classname="tests.unit.test_in" name="test_selected"><failure/></testcase>
        <testcase classname="tests.unit.test_out.TestClass" name="test_missed[x]"><failure/></testcase>
        <testcase classname="tests.unit.test_out" name="test_error"><error/></testcase>
        <testcase classname="tests.unit.test_pass" name="test_ok"/>
        <testcase classname="tests.unit.test_skip" name="test_skip"><skipped/></testcase>
        </testsuite></testsuites>""",
        encoding="utf-8",
    )
    return plan, tmp_path


def test_report_lists_only_failed_nodes_and_edited_files_outside_selection(evidence) -> None:
    plan, results = evidence
    text = affected_shadow.report(plan, results, shards=1)
    assert "Selected 1 / 3 census test files" in text
    failures, edits = text.split("### PR-edited test files outside selection")
    assert "test_missed[x]" in failures and "test_error" in failures
    assert (
        "test_selected" not in failures
        and "test_ok" not in failures
        and "test_skip" not in failures
    )
    assert "tests/unit/test_out.py" in edits and "tests/unit/test_in.py" not in edits


def test_partial_or_malformed_shards_keep_observed_misses_and_mark_limits(evidence) -> None:
    plan, results = evidence
    (results / "census-shard-1.xml").write_text("<broken", encoding="utf-8")
    text = affected_shadow.report(plan, results, shards=3)
    assert "test_missed[x]" in text
    assert "Shard 1 unavailable" in text and "Shard 2 unavailable" in text


def test_required_job_without_shards_still_reports_edited_misses(evidence) -> None:
    plan, _ = evidence
    text = affected_shadow.report(plan)
    assert "Shard results unavailable" in text and "tests/unit/test_out.py" in text


def test_full_fallback_has_no_misses_and_names_its_reason(evidence) -> None:
    plan, results = evidence
    data = json.loads(plan.read_text(encoding="utf-8"))
    data["affected_shadow"].update(
        selected_files=["tests/unit/test_in.py", "tests/unit/test_out.py"],
        selected_count=2,
        fallback_reason="workflow change",
    )
    plan.write_text(json.dumps(data), encoding="utf-8")
    text = affected_shadow.report(plan, results, shards=1)
    assert "workflow change" in text and "test_missed" not in text
    assert "None observed" in text


@pytest.mark.parametrize("content", [None, "{", "{}", '{"affected_shadow": null}'])
def test_missing_or_bad_plan_never_fails(tmp_path, content, capsys) -> None:
    plan = tmp_path / "plan.json"
    if content is not None:
        plan.write_text(content, encoding="utf-8")
    assert affected_shadow.main(["--plan", str(plan)]) == 0
    assert "Report unavailable" in capsys.readouterr().out


def test_report_escapes_untrusted_text(evidence) -> None:
    plan, _ = evidence
    data = json.loads(plan.read_text(encoding="utf-8"))
    data["affected_shadow"]["fallback_reason"] = "<script>bad</script>\n# heading"
    plan.write_text(json.dumps(data), encoding="utf-8")
    text = affected_shadow.report(plan)
    assert "<script>" not in text and "&lt;script&gt;" in text


def test_the_summary_says_which_tests_run_and_why(tmp_path: Path) -> None:
    plan = {
        "cheap_path": False,
        "jobs": ["required", "pr-tests (0)", "pr-tests (1)", "full-suite", "windows"],
        "tests": {
            "scope": "affected",
            "reason": "x",
            "always_run_count": 2,
            "affected_count": 1,
            "files": ["tests/a/test_a.py", "tests/b/test_b.py", "tests/c/test_c.py"],
        },
    }
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    text = affected_shadow.report(path, tmp_path, shards=2)
    assert "3 test files run: 2 on the always-run list and 1 more" in text
    assert "5 jobs: required, pr-tests (0)" in text and len(text.splitlines()) < 8

    plan["tests"] = {"scope": "full", "reason": "tools/ci/x.py can affect the full census"}
    lines = "\n".join(affected_shadow.scope_lines(plan))
    assert "Every test runs" in lines and "tools/ci/x.py can affect" in lines
