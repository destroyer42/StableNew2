"""CI-PR-AFFECTED: a pull request runs the always-run list and its affected tests, and every doubt runs everything.

The verdict half drives ``census_shards.py`` as the workflow does, on a small tree. ``test_ci_affected_tests.py`` covers
the selector and ``test_ci_tree_evidence.py`` the rest of the evidence rules.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import affected_tests  # noqa: E402
import census_shards as cs  # noqa: E402
import pr_selection as ps  # noqa: E402
import tree_evidence as te  # noqa: E402
import validation_plan as vp  # noqa: E402

pytestmark = pytest.mark.tool_nightly

WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
ACTIVE = cs.active_test_files(ROOT)
#: Tests that failed on real pull requests and that the affected-test selector alone would not have run.
KNOWN_MISSES = (
    "test_clip_recipe_apply_rc2",
    "test_event_log_append",
    "test_limits_item5_live",
    "test_sync_api",
    "test_triage_housekeeping",
    "test_site_output_library_scan",
    "test_pr_vid_ux_340_comfy_setup",
    "test_review_gateway_rating_ranking",
    "test_long_clip",
    "test_checkpoint_evidence_persistence_145",
    "test_video_adapter_contract",
    "test_ci_affected_tests",
    "test_gui_port_740",
    "test_delete_note_js",
)

#: The change set of #1309: green as a pull request, red on main, because this test file was not selected.
CHANGED_1309 = (
    "src/api/forge_localized_route.py",
    "src/controller/app_controller_services/shutdown_coordinator.py",
    "src/gui/main_window_v2.py",
    "src/image_backends/comfy_image_backend.py",
    "src/main.py",
    "src/pipeline/stages/adetailer.py",
    "src/services/runtime_transition_service.py",
    "src/services/runtime_warm_hold.py",
    "src/video/comfy_workflow_backend.py",
    "tests/api/test_forge_localized_route.py",
    "tests/api/test_webui_process_cleanup.py",
    "tests/app/test_bootstrap_comfy_autostart.py",
    "tests/helpers/comfy_image_fakes.py",
    "tests/integration/test_pr_runtime_100_transition_queue.py",
    "tests/pipeline/test_adetailer_localized_240b.py",
    "tests/queue/test_comfy_forge_coldstart_handoff.py",
    "tests/services/test_runtime_transition_forge.py",
    "tests/services/test_runtime_transition_service.py",
    "tests/services/test_runtime_transition_wait_comfy.py",
    "tests/video/test_comfy_stop_reason.py",
    "tools/ci/controller_surface_baseline.json",
)
MISSED_1309 = "tests/video/test_pr_vid_seq_330_backend.py"


def choose(*changed: str) -> ps.Selection:
    return ps.choose(changed, root=ROOT, active=ACTIVE)


# --- the always-run list -------------------------------------------------------------------------------------------


def test_the_real_list_is_valid_and_holds_every_known_miss() -> None:
    always = ps.always_run_files(ROOT, ACTIVE)
    stems = {Path(path).stem for path in always}
    assert set(KNOWN_MISSES) <= stems
    assert len(always) < len(ACTIVE) / 2


def _listed_tree(tmp_path: Path) -> Path:
    """A repository with an always-run folder (one file), one named file and one other test."""

    for rel in ("tests/queue/test_q.py", "tests/app/test_named.py", "tests/unit/test_other.py"):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def test_x():\n    assert True\n", encoding="utf-8")
    listed = {"folders": ["tests/queue"], "groups": {"data": ["tests/app/test_named.py"]}}
    (tmp_path / "tools" / "ci").mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = []\n', encoding="utf-8"
    )
    (tmp_path / ps.LIST_PATH).write_text(json.dumps(listed), encoding="utf-8")
    return tmp_path


def test_a_new_file_in_an_always_run_folder_joins_and_a_missing_named_file_is_an_error(
    tmp_path: Path,
) -> None:
    root = _listed_tree(tmp_path)
    (root / "tests/queue/test_new.py").write_text("def test_x(): pass\n", encoding="utf-8")
    assert ps.always_run_files(root, cs.active_test_files(root)) == [
        "tests/app/test_named.py",
        "tests/queue/test_new.py",
        "tests/queue/test_q.py",
    ]
    (root / "tests/app/test_named.py").unlink()
    with pytest.raises(ValueError, match="test_named"):
        ps.always_run_files(root, cs.active_test_files(root))


@pytest.mark.parametrize(
    "listed",
    [
        {"folders": [], "groups": {"data": ["tests/app/test_named.py"]}},
        {"folders": ["tests/queue"], "groups": {}},
        {"folders": ["tests/queue"], "groups": {"data": []}},
        {"folders": ["tests/gone"], "groups": {"data": ["tests/app/test_named.py"]}},
    ],
)
def test_an_emptied_list_is_an_error(tmp_path: Path, listed: dict) -> None:
    root = _listed_tree(tmp_path)
    (root / ps.LIST_PATH).write_text(json.dumps(listed), encoding="utf-8")
    with pytest.raises(ValueError):
        ps.always_run_files(root, cs.active_test_files(root))


# --- the choice ----------------------------------------------------------------------------------------------------


def test_a_source_change_runs_the_list_and_what_it_reaches() -> None:
    changed = "src/video/clip_recipe_apply.py"
    selection = choose(changed)
    always = set(ps.always_run_files(ROOT, ACTIVE))
    reached = set(affected_tests.source_wide_triggers([changed], ACTIVE))
    assert selection.scope == ps.AFFECTED, selection.reason
    assert always < set(selection.files) and reached and reached <= set(selection.files)
    assert selection.always_count == len(always)
    assert selection.affected_count == len(selection.files) - len(always)
    assert ps.MIN_SHARDS <= selection.shards < ps.FULL_SHARDS


def test_the_change_set_that_turned_main_red_selects_the_test_that_failed() -> None:
    selection = choose(*CHANGED_1309)
    assert selection.scope == ps.AFFECTED, selection.reason
    assert MISSED_1309 in selection.files
    # The list does not name it: the import graph has to find it.
    assert MISSED_1309 not in ps.always_run_files(ROOT, ACTIVE)


def test_only_ratchet_numbers_are_exempt_from_the_tools_ci_rule() -> None:
    assert choose("tools/ci/ruff_ratchet_baseline.json").scope == ps.AFFECTED
    for path in (
        "tools/ci/census_shards.py",
        "tools/ci/census_timings.json",
        ps.LIST_PATH,
        ".github/workflows/ci.yml",
        "tests/conftest.py",
        "requirements-dev.txt",
    ):
        assert choose("tools/ci/ruff_ratchet_baseline.json", path).scope == ps.FULL, path


@pytest.mark.parametrize(
    "path",
    ["src/brand_new_table.json", "tests/data/" + "nobody_reads" + "_this.json", "newtree/thing.py"],
)
def test_an_unknown_path_runs_everything(path: str) -> None:
    assert choose("src/video/clip_recipe_apply.py", path).scope == ps.FULL


def test_a_data_file_runs_the_test_that_names_it() -> None:
    selection = choose("tests/data/stage_payloads_audit29b.json")
    assert selection.scope == ps.AFFECTED
    assert "tests/pipeline/test_stage_payload_characterization_audit29b.py" in selection.files


@pytest.mark.parametrize("error", [ValueError("x"), OSError("x"), KeyError("x"), SyntaxError("x")])
def test_a_selector_error_runs_everything(monkeypatch, error: Exception) -> None:
    def broken(*args, **kwargs):
        raise error

    monkeypatch.setattr(affected_tests, "shadow_selection", broken)
    selection = choose("src/video/clip_recipe_apply.py")
    assert selection.scope == ps.FULL and "could not be computed" in selection.reason


def test_a_broken_list_or_a_huge_selection_runs_everything(monkeypatch) -> None:
    monkeypatch.setattr(affected_tests, "estimated_seconds", lambda *a, **k: 5000.0)
    assert choose("src/video/clip_recipe_apply.py").scope == ps.FULL
    monkeypatch.undo()
    monkeypatch.setattr(ps, "LIST_PATH", "tools/ci/gone.json")
    assert choose("src/video/clip_recipe_apply.py").scope == ps.FULL


# --- the plan ------------------------------------------------------------------------------------------------------


def _plan(*changed: str) -> vp.ValidationPlan:
    return vp.classify(list(changed), lane_root=ROOT, tests_root=ROOT)


def test_a_one_file_change_outside_the_side_lanes_starts_five_jobs() -> None:
    plan = _plan("tests/pipeline/test_config_merger_v2.py")
    if plan.windows or plan.ffmpeg_lane or plan.phone_e2e:  # pragma: no cover - guards the example
        pytest.fail("pick an example that reaches no side lane")
    assert plan.jobs() == ["required", "pr-tests (0)", "pr-tests (1)", "full-suite", "windows"]


def test_only_a_pull_request_selects_tests(monkeypatch) -> None:
    seen = {}

    def classify(files, **kwargs):
        seen[event] = kwargs["tests_root"]
        return vp.ValidationPlan(False, True, ("x",), tuple(files))

    monkeypatch.setattr(vp, "classify", classify)
    for event in ("pull_request", "push", "schedule", "workflow_dispatch", ""):
        vp.main(["--files", "src/main.py", "--event", event])
    assert seen.pop("pull_request") == vp.ROOT
    assert set(seen.values()) == {None}
    assert vp.ValidationPlan(False, True, ("x",), ("src/main.py",)).all_tests


def test_the_shared_constants_agree() -> None:
    assert vp.FULL_SHARDS == ps.FULL_SHARDS == len(te.FULL_SHARD_JOBS)
    assert vp.BASELINE.pattern == ps.BASELINE.pattern


# --- evidence reuse: a selection never stands in for main's full run ------------------------------------------------


def test_a_selected_run_is_partial_and_the_workflow_records_no_tree_for_it() -> None:
    selection = ps.Selection(ps.AFFECTED, "x", ("tests/a/test_a.py",), 2)
    plan = vp.ValidationPlan(False, True, ("x",), ("src/main.py",), selection=selection)
    assert plan.phone_e2e and plan.ffmpeg_lane and plan.windows
    assert plan.partial  # every lane ran and it is still no evidence
    assert not any(name.startswith("full-suite-shard") for name in plan.jobs())

    record = WORKFLOW[WORKFLOW.index("    - name: Name the tree this run tests") :]
    name, upload = record.split("    - name: ")[1:3]
    assert "&& steps.plan.outputs.partial != 'true'" in name
    assert "if: steps.record.outcome == 'success'" in upload and "tested-tree-" in upload


def _green(*names: str) -> list[dict]:
    return [{"name": name, "status": "completed", "conclusion": "success"} for name in names]


def test_evidence_needs_every_full_test_job_by_name() -> None:
    protected = ("required", "full-suite", "windows")
    assert not te.jobs_problem(_green(*protected, *te.FULL_SHARD_JOBS))
    selected = _green(*protected, "pr-tests (0)", "pr-tests (1)")
    assert "full-suite-shard" in te.jobs_problem(selected)
    for missing in te.FULL_SHARD_JOBS:
        names = [name for name in te.FULL_SHARD_JOBS if name != missing]
        assert missing in te.jobs_problem(_green(*protected, *names))

    job = WORKFLOW[WORKFLOW.index("  full-suite-shard:") : WORKFLOW.index("  full-suite:")]
    assert re.search(
        r"^    name: \$\{\{ needs\.required\.outputs\.all_tests == 'true' && 'full-suite-shard' "
        r"\|\| 'pr-tests' \}\} \(\$\{\{ matrix\.shard \}\}\)$",
        job,
        flags=re.MULTILINE,
    )


# --- the verdict ---------------------------------------------------------------------------------------------------


class Run:
    """The two workflow commands on a small repository: ``run-shard`` for every shard, then ``verify``."""

    def __init__(self, root: Path, monkeypatch) -> None:
        self.root, self.results = root, root / "results"
        self.results.mkdir()
        self.plan = root / "plan.json"
        monkeypatch.setattr(cs, "ROOT", root)
        run_shard, active = cs.run_shard, cs.active_test_files
        monkeypatch.setattr(cs, "run_shard", lambda *a, **k: run_shard(*a, **k, root=root))
        monkeypatch.setattr(cs, "active_test_files", lambda where=root: active(where))
        verify = cs.verify_results
        monkeypatch.setattr(cs, "verify_results", lambda *a, **k: verify(*a, **k, root=root))
        self.write("tests/queue/test_q.py", "tests/app/test_named.py")

    def write(self, *files: str, scope: str = ps.AFFECTED, shards: int = 2) -> None:
        selection = ps.Selection(scope, "x", files, shards)
        record = {"changed_files": ["src/main.py"], "tests": selection.as_dict()}
        self.plan.write_text(json.dumps(record), encoding="utf-8")

    def shard(self, index: int, shards: int = 2) -> int:
        return cs.main(
            ["run-shard", "--shards", str(shards), "--index", str(index)]
            + ["--out-dir", str(self.results), "--plan", str(self.plan)]
        )

    def verify(self, event: str = "pull_request", shards: int = 2) -> int:
        return cs.main(
            ["verify", "--shards", str(shards), "--results-dir", str(self.results)]
            + ["--plan", str(self.plan), "--event", event]
        )


@pytest.fixture
def run(tmp_path: Path, monkeypatch) -> Run:
    return Run(_listed_tree(tmp_path), monkeypatch)


def test_the_verdict_is_green_only_for_a_pull_request_with_every_result(run: Run, capsys) -> None:
    assert [run.shard(0), run.shard(1)] == [0, 0]
    assert run.verify() == 0
    assert "Pull request tests" in capsys.readouterr().out
    for event in ("push", "schedule", "workflow_dispatch", ""):
        assert run.verify(event) != 0, event

    run.write("tests/queue/test_q.py")  # the plan forgot a file of the always-run list
    assert run.verify() != 0
    assert "always-run files are missing" in capsys.readouterr().out
    run.write(scope=ps.FULL, shards=ps.FULL_SHARDS)  # partial results under a full plan
    assert run.verify(shards=ps.FULL_SHARDS) != 0


def test_a_broken_always_run_test_makes_the_verdict_red(run: Run, capsys) -> None:
    broken = run.root / "tests/queue/test_q.py"
    broken.write_text("def test_x():\n    assert False\n", encoding="utf-8")
    assert sorted([run.shard(0), run.shard(1)]) == [0, 1]
    capsys.readouterr()
    assert run.verify() != 0
    assert "FAIL" in capsys.readouterr().out


def test_a_missing_shard_result_makes_the_verdict_red(run: Run) -> None:
    run.shard(0)
    assert run.verify() != 0


@pytest.mark.parametrize(
    "content",
    [
        None,
        "{",
        "{}",
        '{"tests": {"scope": "affected"}}',
        json.dumps({"tests": ps.Selection(ps.AFFECTED, "x", (), 2).as_dict()}),
        json.dumps({"tests": ps.Selection("some", "x", ("tests/queue/test_q.py",), 2).as_dict()}),
        json.dumps({"tests": ps.Selection(ps.FULL, "x", (), 2).as_dict()}),
        json.dumps({"tests": ps.Selection(ps.AFFECTED, "x", ("tests/no/test_n.py",), 2).as_dict()}),
    ],
)
def test_an_unusable_plan_never_runs_or_passes_less(run: Run, content: str | None) -> None:
    run.shard(0), run.shard(1)
    run.plan.unlink()
    if content is not None:
        run.plan.write_text(content, encoding="utf-8")
    for command in (lambda: run.shard(0), run.verify):
        try:
            code = command()
        except (SystemExit, ValueError, KeyError) as exc:
            code = getattr(exc, "code", 1)
        assert code != 0


def test_a_changed_test_file_must_be_in_the_selection(run: Run) -> None:
    active = cs.active_test_files(run.root)
    selection = ps.read_plan(run.plan)
    changed = ["tests/unit/test_other.py"]
    problems = ps.selection_problems(
        selection, changed, event="pull_request", root=run.root, active=active
    )
    assert len(problems) == 1 and "test_other" in problems[0]


def test_timings_are_never_refreshed_from_a_selection(run: Run) -> None:
    run.shard(0), run.shard(1)
    manifest = json.loads((run.results / "census-shard-0.manifest.json").read_text("utf-8"))
    assert manifest["scope"] == "affected"
    timings, problems = cs.refresh_timings(2, run.results, "x", root=run.root)
    assert timings is None and any("selection" in problem for problem in problems)


def test_the_workflow_hands_the_plan_to_both_commands_and_requires_the_test_jobs() -> None:
    shard = WORKFLOW[WORKFLOW.index("  full-suite-shard:") : WORKFLOW.index("  full-suite:")]
    verdict = WORKFLOW[WORKFLOW.index("  full-suite:") : WORKFLOW.index("  windows-shard:")]
    assert "--plan ${{ runner.temp }}/validation-plan/plan.json" in shard
    assert '--plan census-results/plan.json --event "$EVENT"' in verdict
    assert "EVENT: ${{ github.event_name }}" in verdict
    assert "TEST_JOBS: ${{ needs.full-suite-shard.result }}" in verdict
    assert 'test "$TEST_JOBS" = "success"' in verdict
