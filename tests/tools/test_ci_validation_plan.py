"""PR-DEVEX-CI-160: the repository-owned validation policy (docs-only vs full census) and the workflow that consumes it."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.tools.ci_parse_cache import shared_parses  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "ci"))

import validation_plan as vp  # noqa: E402

# Every plan here only reads the checkout, so the module shares one parse of each file (``ci_parse_cache``).
pytestmark = [pytest.mark.tool_nightly, pytest.mark.usefixtures("shared_parses")]

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


# --- classifier -------------------------------------------------------------------------------------------------


def test_docs_only_diff_is_docs_only_and_schedules_no_census() -> None:
    plan = vp.classify(
        [
            "docs/Subsystems/Image/PR-X.md",
            "STATUS.md",
            "docs/StableNew Roadmap v2.6.md",
            ".github/pull_request_template.md",
            "docs/doc_budget.json",  # the documents' sizes, which the docs-only checks read
        ]
    )
    assert (
        plan.docs_only
        and plan.cheap_path
        and not plan.full_census
        and plan.full_census_reasons == ()
    )


@pytest.mark.parametrize(
    "path",
    [
        "src/pipeline/executor.py",
        "tests/pipeline/test_pipeline_runner.py",
        "tools/ci/validation_plan.py",
        ".github/workflows/ci.yml",
        "pyproject.toml",
        "requirements.txt",
        "constraints/windows-py314-cu130.txt",
        "scripts/bootstrap_windows.ps1",
        "config/managed_forge_runtime.json",
        "docs/schemas/stablenew.review-gateway-sync.v1.json",
        "src/prompting/notes.md",  # a .md under src/ is data consumed by code, never documentation
        "tools/ci/notes.txt",
    ],
)
def test_executable_or_configuration_files_are_never_docs_only_and_always_run_the_census(
    path: str,
) -> None:
    plan = vp.classify([path])
    assert (
        not plan.docs_only and plan.full_census and plan.full_census_reasons == (vp.CENSUS_REASON,)
    )


def test_executable_source_plus_docs_stays_executable() -> None:
    plan = vp.classify(["docs/x.md", "src/queue/job_queue.py"])
    assert not plan.docs_only and plan.full_census


def test_an_empty_change_set_is_docs_only() -> None:
    assert vp.classify([]).docs_only


def test_the_plan_has_no_lane_routing_left_to_rot() -> None:
    source = (ROOT / "tools" / "ci" / "validation_plan.py").read_text(encoding="utf-8")
    for removed in ("LANE_RULES", "DOMAIN_TARGETS", "affected_targets", "run_affected"):
        assert removed not in source


# --- CLI ----------------------------------------------------------------------------------------------------------


def _outputs(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line)


def _plan_in_process(tmp_path: Path, *args: str) -> dict[str, str]:
    """The CLI's own ``main``; ``..._records_shadow_...`` below runs the script as a real child process."""

    out = tmp_path / "out.txt"
    out.unlink(missing_ok=True)  # main appends, as it does to the workflow's file
    assert vp.main([*args, "--github-output", str(out)]) == 0
    return _outputs(out)


def test_the_plan_cli_writes_github_outputs_for_the_workflow(tmp_path: Path) -> None:
    values = _plan_in_process(tmp_path, "--files", "src/queue/job_queue.py")
    assert values == {
        "docs_only": "false",
        "cheap_path": "false",
        "reuse_previous_evidence": "false",
        "reuse_tested_tree": "false",
        "full_census": "true",
        "phone_e2e": "false",  # src never reaches the gateway
        "phone_unsteady": "false",
        "ffmpeg_lane": "true",
        "windows_lane": "true",
        "partial": "true",
        "all_tests": "false",
        "test_shards": "3",
        "shard_matrix": "[0, 1, 2]",
    }


def test_plan_cli_records_shadow_without_changing_execution_or_adding_routing_outputs(
    tmp_path: Path,
) -> None:
    out = tmp_path / "outputs"
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools/ci/validation_plan.py"),
            "--files",
            "tools/ci/validation_plan.py",
            "--github-output",
            str(out),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    plan = json.loads(completed.stdout)
    shadow = plan["affected_shadow"]
    assert shadow["full_count"] > 0
    assert shadow["selected_count"] == len(shadow["selected_files"]) == shadow["full_count"]
    assert "tools/ci/validation_plan.py" in shadow["fallback_reason"]
    assert plan["full_census"] and not plan["cheap_path"] and plan["harness_skip"] == []
    assert "shadow" not in out.read_text(encoding="utf-8")


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
def test_periodic_and_manual_events_are_always_a_full_census(tmp_path: Path, event: str) -> None:
    values = _plan_in_process(tmp_path, "--event", event, "--files", "docs/x.md")
    assert values["full_census"] == "true" and values["cheap_path"] == "false"


def test_docs_only_main_push_is_cheap(tmp_path: Path) -> None:
    values = _plan_in_process(tmp_path, "--event", "push", "--files", "STATUS.md", "docs/x.md")
    assert values["full_census"] == "false" and values["cheap_path"] == "true"


def test_push_with_unavailable_history_fails_closed_to_full_census(tmp_path: Path) -> None:
    values = _plan_in_process(tmp_path, "--event", "push", "--before", "0" * 40, "--head", "HEAD")
    assert values["full_census"] == "true" and values["cheap_path"] == "false"


def test_main_push_compares_actual_before_to_after_without_merge_base(monkeypatch, capsys) -> None:
    calls = []
    monkeypatch.setattr(
        vp,
        "changed_files_direct",
        lambda before, head: calls.append((before, head)) or ["STATUS.md"],
    )
    assert vp.main(["--event", "push", "--before", "old", "--head", "new"]) == 0
    assert calls == [("old", "new")]
    assert '"cheap_path": true' in capsys.readouterr().out


# --- the workflow consumes the plan and keeps its operational contracts ---------------------------------------------


def test_the_workflow_consumes_the_repository_owned_plan_rather_than_embedding_policy() -> None:
    assert "tools/ci/validation_plan.py" in WORKFLOW
    for output in ("docs_only", "cheap_path", "full_census"):
        assert f"steps.plan.outputs.{output}" in WORKFLOW
    assert (
        "paths-filter" not in WORKFLOW and "dorny/" not in WORKFLOW
    )  # no third-party path-filter action


def test_docs_only_runs_no_python_environment_or_tests() -> None:
    required = WORKFLOW[WORKFLOW.index("  required:") : WORKFLOW.index("  full-suite-shard:")]
    for marker in (
        "Set up Python 3.14",
        "Install pip tools",
        "Lint (Ruff)",
        "Run mypy smoke gate",
        "Run required positive-list gate",
    ):
        step = required[required.index(marker) - 200 : required.index(marker) + 120]
        assert "steps.plan.outputs.cheap_path != 'true'" in step, marker
    cheap = required[
        required.index("Cheap documentation checks") : required.index("Set up Python 3.14")
    ]
    assert (
        "git diff --check" in cheap and "python3 tools/ci/check_repository_completeness.py" in cheap
    )


def test_the_census_is_the_blocking_merge_gate_and_waits_for_the_required_gate() -> None:
    full = WORKFLOW[
        WORKFLOW.index("  full-suite-shard:") : WORKFLOW.index("\n  # Windows platform contract")
    ]
    assert "continue-on-error" not in WORKFLOW  # nothing is informational any more
    assert "affected:" not in WORKFLOW
    assert (
        full.count("needs: ") == 2
        and full.count("needs.required.outputs.full_census == 'true'") == 2
    )


def test_every_job_has_a_timeout_so_a_hang_cannot_hold_a_runner_for_hours() -> None:
    jobs = WORKFLOW[WORKFLOW.index("\njobs:") :]
    assert (
        jobs.count("timeout-minutes:") == 7
    )  # required, full-suite-shard, full-suite, windows-shard, windows, ffmpeg-lane, phone-e2e


def test_third_party_actions_are_pinned_to_full_commit_shas() -> None:
    workflows = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
    assert workflows
    for workflow in workflows:
        for ref in re.findall(r"uses: (\S+)", workflow.read_text(encoding="utf-8-sig")):
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", ref), f"{workflow.name}: {ref}"


def test_no_workflow_runs_fork_code_from_a_comment_trigger() -> None:
    """issue_comment/pull_request_target workflows run with base-repository secrets and tokens; PR code must never run there."""

    for workflow in (ROOT / ".github" / "workflows").glob("*.yml"):
        text = workflow.read_text(encoding="utf-8-sig")
        assert "issue_comment" not in text and "pull_request_target" not in text, workflow.name


def test_main_has_a_periodic_census_post_merge_runs_manual_dispatch_and_one_workflow_per_pr_head() -> (
    None
):
    triggers = WORKFLOW[WORKFLOW.index("\non:") : WORKFLOW.index("\nconcurrency:")]
    assert 'cron: "0 7 * * *"' in triggers  # daily
    assert "workflow_dispatch:" in triggers
    assert (
        "push:\n    branches: [ main ]" in triggers
    )  # a commit that bypasses a PR is still tested; other pushes are not


def test_superseded_pull_request_heads_are_cancelled_but_main_runs_are_not() -> None:
    concurrency = WORKFLOW[WORKFLOW.index("\nconcurrency:") : WORKFLOW.index("\njobs:")]
    assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in concurrency
    assert "github.event.pull_request.number" in concurrency


def test_the_required_check_identity_is_preserved_and_never_masked() -> None:
    assert "\n  required:\n" in WORKFLOW
    assert (
        "\n  full-suite:\n" in WORKFLOW
    )  # the census verdict is the second branch-protection identity
    required = WORKFLOW[WORKFLOW.index("  required:") : WORKFLOW.index("  full-suite-shard:")]
    assert "continue-on-error" not in required


def test_the_plan_artifact_stays_outside_the_checkout_so_the_clean_tree_check_holds() -> None:
    assert '"$RUNNER_TEMP/plan.json"' in WORKFLOW and "runner.temp" in WORKFLOW


# --- docs-only follow-ups reuse green evidence instead of re-earning it ---------------------------------------------


def _executable_plan() -> vp.ValidationPlan:
    return vp.classify([".github/workflows/ci.yml", "tools/ci/validation_plan.py"])


def test_a_docs_only_delta_over_green_evidence_takes_the_cheap_path_without_downgrading_the_classification() -> (
    None
):
    plan = vp.apply_evidence_reuse(
        _executable_plan(), ["docs/Subsystems/Testing/PR-X.md", "STATUS.md"], previous_green=True
    )
    assert plan.reuse_previous_evidence and plan.cheap_path
    assert not plan.docs_only and plan.full_census  # the base-to-head classification is unchanged


@pytest.mark.parametrize(
    ("delta", "green"),
    [
        (
            ["docs/x.md"],
            False,
        ),  # previous head not green (failed, in flight or never validated): full validation
        (["src/video/svd_native.py"], True),  # the delta is executable
        (["docs/x.md", "tools/ci/validation_plan.py"], True),  # a mixed delta is executable
        ([], True),
    ],
)
def test_evidence_is_never_reused_unless_the_delta_is_docs_only_over_green_evidence(
    delta: list[str], green: bool
) -> None:
    plan = vp.apply_evidence_reuse(_executable_plan(), delta, previous_green=green)
    assert not plan.reuse_previous_evidence and not plan.cheap_path


def test_a_pure_docs_pr_needs_no_reuse_and_the_workflow_reads_the_previous_head_checks() -> None:
    docs = vp.classify(["docs/x.md"])
    assert vp.apply_evidence_reuse(docs, ["docs/x.md"], previous_green=True) is docs
    assert "github.event.before" in WORKFLOW and "--previous-green" in WORKFLOW
    assert (
        "tools/ci/previous_evidence.py" in WORKFLOW
    )  # the policy is a tested helper, not jq in YAML


# --- CI-SPEED-2: per-lane routing ---------------------------------------------------------------------------------

ALL = {"phone_e2e": True, "ffmpeg_lane": True, "windows": True}
NONE = {"phone_e2e": False, "ffmpeg_lane": False, "windows": False}


def _lanes(*files: str) -> dict[str, bool]:
    plan = vp.classify(list(files), lane_root=ROOT)
    return {"phone_e2e": plan.phone_e2e, "ffmpeg_lane": plan.ffmpeg_lane, "windows": plan.windows}


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        # phone static and phone journeys: the browser lane only (the census still runs)
        (
            ["services/review_gateway/review_gateway/static/core/app.js"],
            {**NONE, "phone_e2e": True},
        ),
        (["tests/phone_e2e/test_about_screen.py"], {**NONE, "phone_e2e": True}),
        (["tests/phone_e2e/requirements-e2e.txt"], {**NONE, "phone_e2e": True}),
        # CI-SPEED-3: a helper joins the lanes that import it
        (["tests/helpers/clip_recipe_cases.py"], {**NONE, "phone_e2e": True}),
        (["tests/helpers/video_tab_driver.py"], {**ALL, "phone_e2e": False}),
        (["tests/helpers/host_isolation.py"], ALL),  # the root conftest loads it
        # data: no import graph describes it; no Windows lane test reads tests/data
        (["tests/data/clip_recipe_apply_cases.json"], {**ALL, "windows": False}),
        (["tests/review_gateway_service/wording_lookups_baseline.json"], NONE),
        (["tests/review_gateway_service/labels_file.py"], {**NONE, "phone_e2e": True}),
        # gateway code is imported by the FFmpeg-guarded tests; main runs the Windows lane for it
        (["services/review_gateway/review_gateway/app.py"], {**ALL, "windows": False}),
        # src and tools: no gateway import, so no browser lane
        (["src/gui/main_window.py"], {**ALL, "phone_e2e": False}),
        # CI-WINDOWS-POSTMERGE: an ordinary src or tools change leaves the Windows lane to main
        (["src/video/clip_recipe_apply.py"], {**NONE, "ffmpeg_lane": True}),
        (["tools/golden_path.py"], {**NONE, "ffmpeg_lane": True}),
        # test files outside the lanes: nothing extra
        (["tests/pipeline/test_pipeline_runner.py"], NONE),
        (
            ["tests/gui_v2/test_a_view_that_is_not_windows_covered.py"],
            {**NONE, "ffmpeg_lane": True},
        ),
        # test files the Windows lane runs
        (["tests/state/test_anything.py"], {**NONE, "windows": True, "ffmpeg_lane": True}),
        (["tests/gui_v2/test_workspace_layout_resilience_v2.py"], {**NONE, "windows": True}),
        # a test file that holds an FFmpeg guard joins the FFmpeg lane
        (["tests/video/test_pr_vid_fun_352.py"], {**NONE, "ffmpeg_lane": True}),
        # mixed: the union
        (["tests/phone_e2e/test_about_screen.py", "src/video/x.py"], ALL),
    ],
)
def test_each_lane_decision(files: list[str], expected: dict[str, bool]) -> None:
    assert _lanes(*files) == expected


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/ci.yml",
        ".github/actions/setup/action.yml",
        "tools/ci/validation_plan.py",
        "tools/ci/census_timings.json",
        "pyproject.toml",
        "pytest.ini",
        "requirements.txt",
        "requirements-dev.txt",
        "constraints/windows-py314-cu130.txt",
        "uv.lock",
        "tests/conftest.py",
        "tests/phone_e2e/conftest.py",
        "tests/video/conftest.py",
        "scripts/bootstrap_windows.ps1",
        "config/managed_forge_runtime.json",
        "some_new_top_level_file.cfg",
        "launch_stablenew.bat",
    ],
)
def test_fail_safe_and_unknown_paths_run_the_linux_lanes_even_beside_a_scoped_change(
    path: str,
) -> None:
    for files in ((path,), ("tests/phone_e2e/test_about_screen.py", path)):
        lanes = _lanes(*files)
        assert lanes["phone_e2e"] and lanes["ffmpeg_lane"], files


@pytest.mark.parametrize(
    "path",
    [
        # the CI files that define the lane, and what its runner installs and configures
        ".github/workflows/ci.yml",
        "tools/ci/validation_plan.py",
        "tools/ci/run_windows_lane.py",
        "requirements.txt",
        "pytest.ini",
        "tests/conftest.py",
        "tests/api/conftest.py",
        # process control, paths, SQLite, Tk start-up
        "src/utils/managed_process.py",
        "src/video/comfy_process_manager.py",
        "src/utils/atomic_io.py",
        "src/state/workspace_paths.py",
        "src/learning/learning_paths.py",
        "src/queue/job_repository.py",
        "src/app/site_library_index.py",
        "src/main.py",
        "src/app/bootstrap.py",
        "scripts/bootstrap_windows.ps1",
        "launch_stablenew.bat",
        # a deleted or unreadable module cannot be ruled out
        "src/video/no_such_module.py",
    ],
)
def test_the_windows_lanes_own_files_run_it_on_a_pull_request(path: str) -> None:
    assert _lanes(path)["windows"]


@pytest.mark.parametrize(
    "path",
    [
        "src/video/clip_recipe_apply.py",
        "tools/golden_path.py",
        "tools/ci/census_timings.json",
        "services/review_gateway/review_gateway/app.py",
        "config/managed_forge_runtime.json",
        "tests/golden/conftest.py",
    ],
)
def test_other_files_leave_the_windows_lane_to_main(path: str) -> None:
    assert not _lanes(path)["windows"]


@pytest.mark.usefixtures("shared_parses")
def test_a_pull_request_with_only_an_ordinary_src_change_skips_the_shards_and_is_partial(
    tmp_path: Path,
) -> None:
    changed = "src/video/clip_recipe_apply.py"
    plan = vp.classify([changed], lane_root=ROOT)
    assert plan.full_census and plan.partial  # partial: main runs the lane for this tree
    assert "windows" in plan.jobs()  # the required check still reports
    assert not [job for job in plan.jobs() if job.startswith("windows-shard")]
    values = _plan_in_process(tmp_path, "--files", changed)
    assert values["full_census"] == "true" and values["windows_lane"] == "false"
    for event in ("push", "schedule", "workflow_dispatch"):
        values = _plan_in_process(tmp_path, "--files", changed, "--event", event)
        assert values["windows_lane"] == "true"


def test_every_single_file_the_windows_lane_names_exists() -> None:
    # pytest.ini and a root conftest.py are named so that adding one runs the lane
    missing = {p for p in vp.WINDOWS_OWN_FILES if not (ROOT / p).is_file()}
    assert missing <= {"conftest.py", "pytest.ini"}
    assert all((ROOT / tree).is_dir() for tree in vp.WINDOWS_OWN_TREES if tree.startswith("src/"))


def test_docs_only_change_is_never_partial() -> None:
    plan = vp.classify(["docs/x.md"], lane_root=ROOT)
    assert plan.docs_only and not plan.partial


@pytest.mark.usefixtures("shared_parses")
def test_only_a_pull_request_scopes_lanes(tmp_path: Path) -> None:
    assert vp.classify(["tests/phone_e2e/test_about_screen.py"]).partial is False  # no lane_root
    for event in ("push", "schedule", "workflow_dispatch"):
        values = _plan_in_process(
            tmp_path, "--files", "tests/phone_e2e/test_about_screen.py", "--event", event
        )
        lanes = (values["phone_e2e"], values["ffmpeg_lane"], values["windows_lane"])
        assert lanes == ("true", "true", "true")
        assert values["partial"] == "false"
    values = _plan_in_process(tmp_path, "--files", "tests/phone_e2e/test_about_screen.py")
    lanes = (values["phone_e2e"], values["ffmpeg_lane"], values["windows_lane"])
    assert lanes == ("true", "false", "false")
    assert values["full_census"] == "true" and values["partial"] == "true"


def test_the_census_is_never_narrowed_by_lane_scope() -> None:
    plan = vp.classify(["services/review_gateway/review_gateway/static/index.html"], lane_root=ROOT)
    assert plan.full_census and not plan.cheap_path and plan.partial


def test_a_docs_only_plan_emits_false_lane_outputs(tmp_path: Path) -> None:
    values = _plan_in_process(tmp_path, "--files", "docs/x.md")
    keys = ("full_census", "phone_e2e", "ffmpeg_lane", "windows_lane", "partial")
    assert {k: values[k] for k in keys} == dict.fromkeys(keys, "false")


def test_the_plan_copies_of_the_windows_and_ffmpeg_lane_definitions_stay_in_step() -> None:
    sys.path.insert(0, str(ROOT / "tools" / "ci"))
    import ffmpeg_lane
    import run_windows_lane

    assert vp.WINDOWS_LANE_TARGETS == run_windows_lane.WINDOWS_LANE_TARGETS
    assert vp.FFMPEG_GUARD == ffmpeg_lane.GUARD.pattern


def test_lane_jobs_run_only_when_the_plan_says_so_and_the_aggregates_fail_closed() -> None:
    for job, output in (
        ("windows-shard", "windows_lane"),
        ("ffmpeg-lane", "ffmpeg_lane"),
        ("phone-e2e", "phone_e2e"),
    ):
        body = WORKFLOW[WORKFLOW.index(f"\n  {job}:") :].split("\n    steps:")[0]
        assert f"if: needs.required.outputs.{output} == 'true'" in body, job
    for key in ("phone_e2e", "ffmpeg_lane", "windows_lane", "partial"):
        assert f"{key}: ${{{{ steps.plan.outputs.{key} }}}}" in WORKFLOW
    # A lane the plan required must be success; one it skipped must be skipped (anything else fails closed).
    for var in ("PHONE_E2E", "FFMPEG_LANE", "WINDOWS_SHARDS"):
        assert WORKFLOW.count(f'test "${var}" = "success"') == 1
        assert WORKFLOW.count(f'test "${var}" = "skipped"') == 1
    assert 'if [ "$FFMPEG_EXPECTED" = "true" ]' in WORKFLOW  # the lane cross-check only when it ran
    assert "$FFMPEG_LANE_ARGS" in WORKFLOW


def test_a_partial_pull_request_run_records_no_tested_tree_evidence() -> None:
    start = WORKFLOW.index("id: record")
    assert "steps.plan.outputs.partial != 'true'" in WORKFLOW[start : start + 700]
    upload = WORKFLOW[WORKFLOW.index("Upload the tested-tree record") :][:300]
    assert (
        "steps.record.outcome == 'success'" in upload
    )  # no record step, no artifact for tree_evidence


# --- PHONE-E2E-STEADY: who runs the unsteady phone tests ----------------------------------------------------------


@pytest.mark.parametrize(
    ("files", "lane", "unsteady"),
    [
        (["services/review_gateway/review_gateway/static/core/main.js"], "true", "true"),
        (["services/review_gateway/review_gateway/app.py"], "true", "true"),
        (["tests/phone_e2e/test_about_screen.py"], "true", "true"),
        (["tests/phone_e2e/requirements-e2e.txt"], "true", "true"),
        (["tools/ci/phone_e2e_shards.py"], "true", "true"),
        # These run the phone lane without touching the phone: the steady tests only.
        ([".github/workflows/ci.yml"], "true", "false"),
        (["requirements.txt"], "true", "false"),
        (["config/a_setting.json"], "true", "false"),
        (["src/queue/job_queue.py"], "false", "false"),
        (["docs/README.md"], "false", "false"),
    ],
)
def test_only_a_change_to_the_phones_own_files_runs_the_unsteady_phone_tests(
    tmp_path: Path, files: list[str], lane: str, unsteady: str
) -> None:
    values = _plan_in_process(tmp_path, "--files", *files)
    assert (values["phone_e2e"], values["phone_unsteady"]) == (lane, unsteady)


@pytest.mark.parametrize(
    ("event", "unsteady"), [("schedule", "true"), ("workflow_dispatch", "false"), ("push", "false")]
)
def test_outside_pull_requests_only_the_nightly_run_has_the_unsteady_phone_tests(
    tmp_path: Path, event: str, unsteady: str
) -> None:
    # A push takes its files from --files here too, so no history is needed.
    values = _plan_in_process(
        tmp_path, "--event", event, "--files", "services/review_gateway/review_gateway/app.py"
    )
    assert (values["phone_e2e"], values["phone_unsteady"]) == ("true", unsteady)
