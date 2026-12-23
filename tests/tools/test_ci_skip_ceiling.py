"""AUDIT-05: the skip ceilings fail the census verdict, and the FFmpeg lane covers what the census skips."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from xml.sax.saxutils import quoteattr

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import census_shards as cs  # noqa: E402
import ffmpeg_lane  # noqa: E402
import skip_ceiling  # noqa: E402

pytestmark = pytest.mark.tool_nightly

NO_TOOL = "FFmpeg is not installed"


def _junit(path: Path, cases: dict[str, str | None]) -> Path:
    body = "".join(
        f'<testcase classname="tests.test_a" name="{name}">'
        + ("" if reason is None else f"<skipped message={quoteattr(reason)}/>")
        + "</testcase>"
        for name, reason in cases.items()
    )
    path.write_text(f"<testsuites><testsuite>{body}</testsuite></testsuites>", encoding="utf-8")
    return path


def test_a_count_may_fall_but_not_rise_and_a_new_reason_has_no_room() -> None:
    groups = skip_ceiling.load()
    ceiling = next(g.ceiling for g in groups if g.name == "ffmpeg")

    assert skip_ceiling.ceiling_problems([(NO_TOOL, ceiling - 1)], groups) == []
    assert skip_ceiling.ceiling_problems([(NO_TOOL, ceiling)], groups) == []
    (over,) = skip_ceiling.ceiling_problems([(NO_TOOL, ceiling + 1)], groups)
    assert f"ceiling {ceiling}" in over and NO_TOOL in over
    (unlisted,) = skip_ceiling.ceiling_problems([("no display name and no $DISPLAY", 1)], groups)
    assert skip_ceiling.UNLISTED in unlisted


def test_every_census_ffmpeg_skip_must_have_run_in_the_lane(tmp_path: Path) -> None:
    groups = skip_ceiling.load()
    census = _junit(
        tmp_path / "census.xml", {"one": NO_TOOL, "two": NO_TOOL, "other": "Windows job objects"}
    )

    ran = _junit(tmp_path / "ran.xml", {"one": None, "two": "Windows job objects"})
    assert skip_ceiling.lane_problems(census, ran, groups) == []
    for cases in ({"one": None}, {"one": None, "two": NO_TOOL}):
        (problem,) = skip_ceiling.lane_problems(census, _junit(tmp_path / "bad.xml", cases), groups)
        assert "tests.test_a::two" in problem
    assert skip_ceiling.lane_problems(census, tmp_path / "absent.xml", groups)


def test_the_census_verdict_fails_over_a_ceiling(tmp_path: Path) -> None:
    out = tmp_path / "results"
    out.mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text(
        "import pytest\n\n@pytest.mark.skip(reason='a broken display')\ndef test_x():\n    pass\n",
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    assert cs.run_shard(1, 0, out, root=tmp_path) == 0

    problems, _ = cs.verify_results(1, out, root=tmp_path, timings=None)
    assert problems == []
    problems, _ = cs.verify_results(
        1, out, root=tmp_path, timings=None, skip_baseline=skip_ceiling.BASELINE
    )
    assert any("skip ceiling" in p and "a broken display" in p for p in problems)


@pytest.mark.parametrize(
    ("app", "tool", "problem"),
    [
        (2, 0, ""),  # main: no tool tests
        (2, 1, ""),  # a pull request that also runs the tool tests
        (3, 0, "3 skipped in group 'ffmpeg', ceiling 2"),  # hidden under one shared limit of 3
        (1, 2, "2 skipped in group 'ffmpeg', tool_ceiling 1"),
    ],
)
def test_tool_tests_have_their_own_ceiling_so_a_new_skip_cannot_hide(
    tmp_path: Path, app: int, tool: int, problem: str
) -> None:
    baseline = tmp_path / "skip_baseline.json"
    group = {"name": "ffmpeg", "ceiling": 2, "tool_ceiling": 1, "pattern": "ffmpeg"}
    baseline.write_text(json.dumps({"groups": [group]}), encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\nmarkers = ['tool_nightly: x']\n", encoding="utf-8"
    )
    (tmp_path / "tests").mkdir()
    mark = "pytestmark = pytest.mark.tool_nightly\n"
    for name, head, count in (("app", "", app), ("tool", mark, tool)):
        body = "".join(
            f"\n@pytest.mark.skip(reason='{NO_TOOL}')\ndef test_{i}():\n    pass\n"
            for i in range(count)
        )
        if count:
            text = f"import pytest\n\n{head}{body}"
            (tmp_path / "tests" / f"test_{name}.py").write_text(text, encoding="utf-8")
    out = tmp_path / "results"
    out.mkdir()
    assert cs.run_shard(1, 0, out, root=tmp_path) == 0

    problems, _ = cs.verify_results(1, out, root=tmp_path, timings=None, skip_baseline=baseline)

    assert len(problems) == bool(problem), problems
    assert all(problem in found for found in problems)


def test_the_lane_selects_guarded_files_and_ci_passes_both_checks() -> None:
    selected = set(ffmpeg_lane.lane_files())
    assert {
        "tests/review/test_clip_frame_keep.py",
        "tests/pipeline/test_video.py",
        "tests/app/test_review_gateway_video_privacy.py",
        "tests/tools/test_vid192_qualification.py",
    } <= selected

    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "--skip-baseline tools/ci/skip_baseline.json" in workflow
    assert "--ffmpeg-lane ffmpeg-lane-results/ffmpeg-lane.xml" in workflow
    assert 'test "$FFMPEG_LANE" = "success"' in workflow


def test_prs_and_main_use_the_same_commands_and_skip_ceilings() -> None:
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "--skip-harness" not in workflow
    assert "validation_plan.py --harness" not in workflow
    shard = workflow[workflow.index("  full-suite-shard:") : workflow.index("  full-suite:")]
    aggregate = workflow[workflow.index("  full-suite:") : workflow.index("  windows-shard:")]
    # The event only tells the verdict that a selection is allowed (test_ci_pr_selection.py).
    assert "github.event_name" not in shard
    # The timing report of nightly and manual runs is the one other step that reads it; it cannot change the verdict.
    start = aggregate.index("    - name: Report the census timings")
    report = aggregate[start : aggregate.index("    - name: ", start + 1)]
    assert "census_shards.py report-timings" in report
    assert report.count("run:") == 1 and report.rstrip().endswith("|| true")
    assert aggregate.replace(report, "").count("github.event_name") == 1
    assert "EVENT: ${{ github.event_name }}" in aggregate
    assert "census_shards.py run-shard --shards" in shard
    assert "census_shards.py verify --shards" in aggregate
    assert "--skip-baseline tools/ci/skip_baseline.json" in aggregate
