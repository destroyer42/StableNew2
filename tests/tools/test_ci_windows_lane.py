"""The Windows platform-contract lane (audit P1-3): a positive target list that stays valid, a sharded workflow, and an aggregate that cannot mask."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import census_shards  # noqa: E402
import census_weights  # noqa: E402
import run_collection_gate as gate  # noqa: E402
import run_windows_lane as lane  # noqa: E402

pytestmark = pytest.mark.tool_nightly

WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def _shard_job() -> str:
    return WORKFLOW[WORKFLOW.index("\n  windows-shard:") : WORKFLOW.index("\n  windows:")]


def _windows_job() -> str:
    """The aggregate job that keeps the required ``windows`` check name."""

    return WORKFLOW[WORKFLOW.index("\n  windows:") : WORKFLOW.index("\n  # The phone review page")]


def _ci_shard_count() -> int:
    match = re.search(r"shard: \[([0-9, ]+)\]", _shard_job())
    assert match, "windows-shard needs a literal shard matrix"
    return len(match.group(1).split(","))


def test_every_lane_target_still_exists() -> None:
    missing = [
        target
        for target in lane.WINDOWS_LANE_TARGETS
        if not (ROOT / target.partition("::")[0]).exists()
    ]
    assert missing == []


def test_the_lane_covers_each_platform_contract_it_exists_for() -> None:
    targets = " ".join(lane.WINDOWS_LANE_TARGETS)
    for contract, marker in {
        "process containment": "test_job_object_isolation",
        "fail-closed child containment": "test_process_containment_failsafe",
        "fail-closed managed WebUI containment": "test_webui_containment_failsafe",
        "atomic replacement": "test_atomic_io",
        "windows path escaping": "test_diagnose_asset_registry_cache_145",
        "sqlite persistence": "test_job_repository_sqlite",
        "production wiring": "test_production_wiring_startup_gate",
        "photo optimize windows migration": "tests/photo_optimize",
        "tk construction": "test_p0_6_silent_failure_regressions",
        "desktop pixel and DPI geometry": "test_workspace_layout_resilience_v2",
    }.items():
        assert marker in targets, contract


def test_the_lane_uses_the_isolated_pollution_detecting_runner_with_a_per_test_timeout() -> None:
    source = (ROOT / "tools" / "ci" / "run_windows_lane.py").read_text(encoding="utf-8")
    assert "run_pytest_gate" in source and "subprocess" not in source  # no second pytest runner
    runner = (ROOT / "tools" / "ci" / "run_collection_gate.py").read_text(encoding="utf-8")
    assert (
        "ignore_cleanup_errors=True" in runner
    )  # Windows long/locked test paths must not fail a green gate on cleanup
    command = lane.build_command()
    assert "--timeout=300" in command and "-x" not in command  # runs to completion, like the census


def test_the_shard_job_runs_on_windows_with_the_pinned_tools_and_never_masks_a_failure() -> None:
    job = _shard_job()
    assert "runs-on: windows-latest" in job
    # CI-SPEED-2: the shards run only when the plan picks the Windows lane; windows_lane already includes full_census
    assert "needs: required" in job and "needs.required.outputs.windows_lane == 'true'" in job
    assert "pip install -r requirements.txt -r requirements-dev.txt" in job
    assert "timeout-minutes: 20" in job
    assert "continue-on-error" not in job
    assert "fail-fast: false" in job  # one red shard must not cancel the others' evidence


def test_the_workflow_matrix_length_matches_the_shards_flag() -> None:
    job = _shard_job()
    count = _ci_shard_count()
    assert count > 1
    assert f"shard: [{', '.join(str(i) for i in range(count))}]" in job
    command = (
        f"python tools/ci/run_windows_lane.py --shards {count} --index ${{{{ matrix.shard }}}}"
    )
    assert command in job


def test_the_windows_job_aggregates_every_shard_and_keeps_the_required_check_name() -> None:
    job = _windows_job()
    assert job.startswith("\n  windows:")  # the name branch protection requires
    assert "needs: [required, windows-shard]" in job
    # same gating as the census aggregate: a docs-only run (full_census false) skips it, and a skipped check passes
    assert "needs.required.outputs.full_census == 'true'" in job
    assert (
        "needs.required.result == 'success'" in job and "always()" in job
    )  # runs when a shard failed
    # needs.<matrix job>.result is success only if every shard succeeded; failed, cancelled and timed out all differ
    assert "needs.windows-shard.result" in job
    assert 'test "$WINDOWS_SHARDS" = "success"' in job
    assert "continue-on-error" not in job and "runs-on: ubuntu-latest" in job


def test_every_shard_selection_is_disjoint_and_their_union_is_the_whole_lane() -> None:
    count = _ci_shard_count()
    whole = lane.lane_files()
    shards = [lane.shard_files(count, index) for index in range(count)]
    assert whole and all(shards)  # no shard is empty
    assert (
        census_shards.partition_problems(whole, shards) == []
    )  # complete, disjoint, nothing extra
    assert sorted(f for shard in shards for f in shard) == whole


def test_the_lane_files_are_exactly_what_the_targets_select() -> None:
    whole = set(lane.lane_files())
    for target in lane.WINDOWS_LANE_TARGETS:
        path = target.partition("::")[0]
        if (ROOT / path).is_file():
            assert path in whole
        else:
            assert any(f.startswith(path + "/") for f in whole), target
    assert all((ROOT / f).is_file() and f.startswith("tests/") for f in whole)
    assert not [f for f in whole if "/archive/" in f or "/ARCHIVE/" in f]  # pytest's norecursedirs


def test_shards_reuse_the_census_partition_and_weights() -> None:
    count = _ci_shard_count()
    timings = census_weights.load_timings(census_shards.timings_path(ROOT))
    expected = census_shards.partition(lane.lane_files(), count, timings)
    assert [lane.shard_files(count, i) for i in range(count)] == expected
    source = (ROOT / "tools" / "ci" / "run_windows_lane.py").read_text(encoding="utf-8")
    assert (
        "census_weights" in source and "census_shards" in source and "def partition" not in source
    )


def test_shards_are_balanced_under_the_recorded_timings() -> None:
    count = _ci_shard_count()
    timings = census_weights.load_timings(census_shards.timings_path(ROOT))
    weights = census_weights.weigh(lane.lane_files(), timings).weights
    loads = census_weights.shard_loads([lane.shard_files(count, i) for i in range(count)], weights)
    assert max(loads) <= 1.1 * min(loads)  # a skewed plan would put the critical path back


def test_with_no_arguments_the_lane_still_runs_every_target_and_reports_durations() -> None:
    whole = lane.build_command()
    assert whole == lane.build_command(1, 0)
    assert "--durations=15" in whole  # a future slowdown shows in the log
    assert [a for a in whole if a.startswith("--")] == [
        "--tb=short",
        "--timeout=300",
        "--durations=15",
    ]
    assert whole[-len(lane.WINDOWS_LANE_TARGETS) :] == [
        gate.repository_test_target(t) for t in lane.WINDOWS_LANE_TARGETS
    ]
    sharded = lane.build_command(3, 1)
    assert "--durations=15" in sharded and "--timeout=300" in sharded


def test_a_nonsensical_shard_selection_fails_closed() -> None:
    for shards, index in ((0, 0), (3, 3), (3, -1)):
        with pytest.raises(ValueError):
            lane.build_command(shards, index)
    with pytest.raises(SystemExit):
        lane.main(["--shards", "3", "--index", "9"])


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only expectations")
def test_on_windows_the_lane_targets_are_collectable() -> None:
    import subprocess

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
            *lane.WINDOWS_LANE_TARGETS,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout[-800:]
    collected = {line.split("::")[0] for line in result.stdout.splitlines() if "::" in line}
    assert collected == set(lane.lane_files())  # the sharded file list is what the targets collect


def test_a_failing_runs_output_reaches_a_cp1252_console() -> None:
    # A failing lane echoes pytest's output; a character cp1252 cannot encode must not hide the failures.
    import io

    raw = io.BytesIO()
    console = io.TextIOWrapper(raw, encoding="cp1252", errors="strict", newline="\n")

    gate.echo(console, "FAILED tests/app/x.py - café � → done\n")
    console.flush()

    assert raw.getvalue().decode("cp1252") == "FAILED tests/app/x.py - café ? ? done\n"
