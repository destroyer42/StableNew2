from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _read(rel_path: str) -> str:
    return (ROOT / rel_path).read_text(encoding="utf-8")


def test_ci_workflow_uses_named_required_smoke_script() -> None:
    workflow = _read(".github/workflows/ci.yml")
    assert "python tools/ci/check_repository_completeness.py" in workflow
    assert "python tools/ci/check_controller_surface.py" in workflow
    assert "ruff check ." in workflow
    assert "run_ruff_baseline.py" not in workflow
    assert "python tools/ci/run_collection_gate.py" in workflow
    assert "python tools/ci/run_required_smoke.py" in workflow
    assert "python tools/ci/run_mypy_smoke.py" in workflow
    assert "pip install -r requirements-dev.txt" in workflow  # the pinned tools (ruff, mypy, pytest plugins) live there
    assert "ruff==0.14.9" in _read("requirements-dev.txt")
    assert "ruff check src" not in workflow
    assert "git diff --exit-code" in workflow


def test_census_shards_bound_wall_time_with_a_job_deadline_and_a_per_test_timeout() -> None:
    shards = _ci_section("  full-suite-shard:", "  full-suite:")
    match = re.search(r"^    timeout-minutes: (\d+)$", shards, flags=re.MULTILINE)
    assert match is not None
    assert 5 < int(match.group(1)) <= 30
    assert "--timeout=300" in " ".join(_census_shards_module().PYTEST_ARGS)


def test_pytest_has_one_strict_configuration_authority() -> None:
    pytest_ini = ROOT / "pytest.ini"
    pyproject = _read("pyproject.toml")

    assert not pytest_ini.exists()
    assert "[tool.pytest.ini_options]" in pyproject
    assert '"--strict-config"' in pyproject
    assert '"--strict-markers"' in pyproject
    assert '"--import-mode=importlib"' in pyproject
    for excluded in (
        "tests/legacy",
        "tests/quarantine",
        "tests/scripts",
    ):
        assert f'"--ignore={excluded}"' in pyproject


def test_required_smoke_is_a_positive_architecture_current_list() -> None:
    runner = _read("tools/ci/run_required_smoke.py")

    assert "REQUIRED_SMOKE_TARGETS" in runner
    assert "tests/system/test_repository_completeness_v2.py" in runner
    assert "tests/system/test_architecture_enforcement_v2.py" in runner
    assert "tests/controller/test_core_run_path_v2.py" in runner
    assert "TestQueuedModeExecution" in runner
    assert "TestQueueErrorHandling" in runner
    assert '"tests/",' not in runner
    assert "tests/compat" not in runner
    assert "TestLegacyDirectNormalization" not in runner
    assert "TestDirectQueueParity" not in runner


def test_ruff_gate_is_version_pinned_and_raw_zero() -> None:
    pyproject = _read("pyproject.toml")
    runner = _read("tools/ci/run_pr_gate.py")

    assert '"ruff==0.14.9"' in pyproject
    assert '("Ruff", ("ruff", "check", "."))' in runner
    assert not (ROOT / "tools/ci/run_ruff_baseline.py").exists()
    assert not (ROOT / "tools/ci/ruff_baseline.json").exists()


def test_legacy_journey_lane_is_retired_and_workflows_are_intentional() -> None:
    workflows = {path.name for path in (ROOT / ".github/workflows").glob("*.yml")}

    assert not (ROOT / "tests/journeys").exists()
    assert "journey-tests.yml" not in workflows
    assert "journeys_shutdown.yml" not in workflows
    assert not (ROOT / "scripts/run_journey_tests.ps1").exists()

    shutdown = _read(".github/workflows/shutdown_leak_manual.yml")
    assert "workflow_dispatch" in shutdown
    assert "schedule:" not in shutdown
    assert "STABLENEW_RUN_SHUTDOWN_LEAK_TEST" in shutdown
    assert "tests/system/test_shutdown_no_leaks.py" in shutdown


def test_full_suite_lane_is_the_blocking_merge_gate_and_not_fail_fast() -> None:
    workflow = _read(".github/workflows/ci.yml")
    full_suite = workflow[workflow.index("  full-suite-shard:") :]
    shards = _census_shards_module()

    assert "continue-on-error" not in workflow  # PR-DEVEX-CI-160: the census blocks; no job masks its failure
    assert "--maxfail" not in full_suite and "--maxfail" not in " ".join(shards.PYTEST_ARGS)
    assert "pip install -r requirements-dev.txt" in full_suite
    assert "pytest-timeout==" in _read("requirements-dev.txt")
    assert "--timeout=300" in shards.PYTEST_ARGS


def test_the_run_summary_says_which_tests_run_and_never_controls_execution() -> None:
    workflow = _read(".github/workflows/ci.yml")
    reports = re.findall(
        r"    - name: (?:Say which tests run|Report what a selection would)[^\n]*\n"
        r"      if: ([^\n]+)\n      run: ([^\n]+)",
        workflow,
    )
    assert (
        len(reports) == 2
    )  # required says what runs; a full run adds what a selection would have missed
    assert reports[0][0] == "always()"
    assert reports[1][0] == "always() && needs.required.outputs.all_tests == 'true'"
    for _, command in reports:
        assert "affected_shadow.py --plan" in command and command.endswith("|| true")
        assert '>> "$GITHUB_STEP_SUMMARY"' in command
    assert 'pattern: "{census-shard-*,validation-plan}"' in workflow
    assert "--results-dir census-results --shards 5" in workflow
    for line in workflow.splitlines():
        if "census_shards.py run-shard" in line or "census_shards.py verify" in line:
            assert "shadow" not in line and "--skip-harness" not in line


def test_xvfb_action_commands_start_with_the_executable_not_a_comment() -> None:
    """xvfb-action hands the first `run:` line to xvfb-run; a leading comment exits 127."""
    workflow = _read(".github/workflows/ci.yml")
    blocks = re.findall(
        r"uses: GabrielBB/xvfb-action@[0-9a-f]{40}[^\n]*\n\s+with:\n\s+run: \|\n((?:\s{10,}.*\n?)+)", workflow
    )
    assert len(blocks) >= 1
    for block in blocks:
        first = next(line.strip() for line in block.splitlines() if line.strip())
        assert first.startswith("python "), first


def _ci_section(start: str, end: str | None = None) -> str:
    workflow = _read(".github/workflows/ci.yml")
    begin = workflow.index(start)
    return workflow[begin : workflow.index(end, begin) if end else None]


def test_ci_is_python_312_only_with_no_version_matrix() -> None:
    workflow = _read(".github/workflows/ci.yml")

    # The only matrices are shard indexes: the census (PR-DEVEX-CENSUS-140), the Windows lane (CI-SPEED) and the phone
    # journeys (CI-PHONE-E2E-TIME); there is never an interpreter matrix.
    assert len(re.findall(r"^ +matrix:$", workflow, flags=re.MULTILINE)) == 3
    assert "shard: [0, 1, 2]" in workflow
    assert "python-version: [" not in workflow
    assert "3.11" not in workflow
    assert "3.12" not in workflow and "3.13" not in workflow
    assert workflow.count('python-version: "3.14"') == 6  # required + full-suite-shard + full-suite + windows-shard + ffmpeg-lane + phone-e2e


def test_census_shard_count_is_consistent_between_the_matrix_and_every_command() -> None:
    section = _ci_section("  full-suite-shard:")

    # CI-PR-AFFECTED: the plan's count drives the matrix and both commands (test_ci_pr_selection.py: five for a full run).
    assert "shard: ${{ fromJSON(needs.required.outputs.shard_matrix) }}" in section
    assert "run-shard --shards ${{ needs.required.outputs.test_shards }}" in section
    assert "SHARDS: ${{ needs.required.outputs.test_shards }}" in _ci_section("  full-suite:")
    assert 'verify --shards "$SHARDS"' in _ci_section("  full-suite:")
    assert "census_shards.py run-shard" in section and "census_shards.py verify" in _ci_section("  full-suite:")


def test_ci_runs_once_per_pull_request_head_including_stacked_prs() -> None:
    triggers = _ci_section("\non:", "\nconcurrency:")

    assert "pull_request:" in triggers
    assert 'branches: [ "**" ]' in triggers  # stacked PRs may target a feature branch
    assert "workflow_dispatch:" in triggers
    assert "push:\n    branches: [ main ]" in triggers  # only pushes to main (a commit that bypasses a PR); feature-branch pushes would duplicate PR runs


def test_superseded_ci_runs_are_cancelled_per_pull_request() -> None:
    concurrency = _ci_section("\nconcurrency:", "\njobs:")

    assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in concurrency
    assert "github.event.pull_request.number" in concurrency


def test_ci_has_one_required_job_a_sharded_blocking_census_a_windows_lane_ffmpeg_and_phone_e2e() -> None:
    jobs = _ci_section("\njobs:")

    assert re.findall(r"^  ([a-z][a-z0-9-]*):\s*$", jobs, flags=re.MULTILINE) == [
        "required",
        "full-suite-shard",
        "full-suite",
        "windows-shard",
        "windows",
        "ffmpeg-lane",
        "phone-e2e",
    ]
    required = _ci_section("  required:", "  full-suite-shard:")
    assert "continue-on-error" not in required  # the required gate is never masked


def test_full_suite_reports_a_quiet_summary_with_failure_diagnostics() -> None:
    flags = list(_census_shards_module().PYTEST_ARGS)  # the one place the census pytest flags live

    assert "-q" in flags  # concise green result
    assert not {"-v", "-vv", "-vvv", "--verbose"} & set(flags)  # no per-test success logging
    assert "-rfE" in flags  # failures and errors stay summarized
    assert "--tb=short" in flags
    assert "--timeout=300" in flags
    assert "junit_duration_report=total" in flags
    source = _read("tools/ci/census_shards.py")
    assert "/dev/null" not in source and "capture_output" not in source  # no hidden diagnostics


def test_pytest_gates_share_one_quiet_runner_authority() -> None:
    collection = _read("tools/ci/run_collection_gate.py")
    smoke = _read("tools/ci/run_required_smoke.py")

    assert "capture_output=True" in collection
    assert "from run_collection_gate import" in smoke and "run_pytest_gate" in smoke
    assert "subprocess" not in smoke  # smoke must not grow a second pytest runner


def test_python_314_is_the_sole_runtime_contract_across_current_authorities() -> None:
    pyproject = _read("pyproject.toml")
    pre_commit = _read(".pre-commit-config.yaml")
    bootstrap = _read("scripts/bootstrap_windows.ps1")
    readiness = _read("src/services/operator_readiness_service.py")

    assert 'requires-python = ">=3.14,<3.15"' in pyproject
    assert 'python_version = "3.14"' in pyproject
    assert 'target-version = "py314"' in pyproject
    assert "py311" not in pyproject and "py312" not in pyproject
    assert "python3.11" not in pre_commit and "python3.12" not in pre_commit
    assert "'^3\\.14\\.'" in bootstrap  # rejects every other minor, including 3.11 and 3.13+
    assert 'foreach ($requested in @("3.14"))' in bootstrap
    assert "Py_GIL_DISABLED" in bootstrap  # the free-threaded build is rejected
    assert "_jit" in bootstrap and "PYTHON_JIT" in bootstrap  # an enabled JIT is rejected
    assert "3.11" not in bootstrap and "3.12" not in bootstrap
    assert "SUPPORTED_PYTHON_MINOR = (3, 14)" in readiness
    for workflow in (ROOT / ".github/workflows").glob("*.yml"):
        text = workflow.read_text(encoding="utf-8")
        assert "3.11" not in text and "3.12" not in text, workflow.name


def _census_shards_module():
    import importlib.util
    import sys

    tools_ci = str(ROOT / "tools" / "ci")
    if tools_ci not in sys.path:
        sys.path.insert(0, tools_ci)
    spec = importlib.util.spec_from_file_location("census_shards_authority", ROOT / "tools" / "ci" / "census_shards.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _truth_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("ci_truth_authority", ROOT / "tools" / "ci" / "ci_truth.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_testing_authority_defines_the_three_validation_levels() -> None:
    """The rules live in tools/ci/ci_truth.py (stdlib, also run by the docs-only cheap path); pytest binds to the same authority."""

    problems = _truth_module().docs_truth_problems(ROOT)
    assert [p for p in problems if "Level" in p or "Python 3." in p] == []
    coding = _read("docs/StableNew_Coding_and_Testing_v2.6.md")
    for heading in ("Level 1", "Level 2", "Level 3"):
        assert heading in coding


def test_shutdown_leak_process_test_is_explicit_opt_in() -> None:
    source = _read("tests/system/test_shutdown_no_leaks.py")

    assert "STABLENEW_RUN_SHUTDOWN_LEAK_TEST" in source
    assert "skipif" in source


def test_ci_docs_point_to_named_required_smoke_script() -> None:
    assert _truth_module().docs_truth_problems(ROOT) == []
    assert "python tools/ci/run_pr_gate.py" in _read("AGENTS.md")


def test_the_cheap_docs_path_enforces_the_same_truth_without_the_application_environment() -> None:
    workflow = _read(".github/workflows/ci.yml")
    cheap = workflow[workflow.index("Cheap documentation checks") : workflow.index("Set up Python 3.14")]
    assert "python3 tools/ci/ci_truth.py" in cheap
    source = _read("tools/ci/ci_truth.py")
    assert "pytest" not in source.replace("pytest truth tests", "") and "import yaml" not in source  # stdlib only


def test_a_docs_edit_that_violates_current_ci_truth_is_detected(tmp_path: Path) -> None:
    import shutil

    for rel in (
        "docs/StableNew_Coding_and_Testing_v2.6.md",
        "AGENTS.md",
        "STATUS.md",
        "docs/CODEX_MAP.md",
        "CLAUDE.md",
        ".github/copilot-instructions.md",
        "docs/AGENT_OPERATING_MODEL.md",
        "docs/AI_MODEL_SELECTION.md",
        ".github/pull_request_template.md",
        "docs/CODEX_WORK_PACKAGE_TEMPLATE.md",
        "tools/ci/mypy_baseline.json",
        "tools/ci/ruff_ratchet_baseline.json",
        "tools/ci/architecture_baseline.json",
    ):
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, target)
    shutil.copytree(ROOT / "docs" / "status", tmp_path / "docs" / "status")
    # STATUS.md and the task map must reference only paths that exist; give the isolated tree empty stand-ins for them.
    import re

    areas = [
        path.relative_to(tmp_path).as_posix()
        for path in (tmp_path / "docs" / "status").glob("*.md")
    ]
    for doc in ("STATUS.md", "docs/CODEX_MAP.md", *areas):
        for reference in re.findall(r"`([^`\s]+)`", (tmp_path / doc).read_text(encoding="utf-8")):
            if (
                reference.startswith(
                    ("docs/", "src/", "tools/", "tests/", "scripts/", "config/", "constraints/")
                )
                and "*" not in reference
            ):
                stand_in = tmp_path / reference.rstrip(".,;:)")
                if reference.endswith("/"):
                    stand_in.mkdir(parents=True, exist_ok=True)
                elif not stand_in.exists():
                    stand_in.parent.mkdir(parents=True, exist_ok=True)
                    stand_in.write_text("", encoding="utf-8")
    truth = _truth_module()
    assert truth.docs_truth_problems(tmp_path) == []
    coding = tmp_path / "docs/StableNew_Coding_and_Testing_v2.6.md"
    coding.write_text(coding.read_text(encoding="utf-8").replace("python tools/ci/run_pr_gate.py", "run the gate"), encoding="utf-8")
    assert any("run_pr_gate" in p for p in truth.docs_truth_problems(tmp_path))
    status = tmp_path / "STATUS.md"
    status.write_text(status.read_text(encoding="utf-8") + "\n(one required gate, one informational full-suite job)\n", encoding="utf-8")
    assert any("pre-CI-110" in p for p in truth.docs_truth_problems(tmp_path))
    result = __import__("subprocess").run([__import__("sys").executable, str(ROOT / "tools" / "ci" / "ci_truth.py")], capture_output=True, text=True)
    assert result.returncode == 0  # the real repository currently satisfies its own truth


def test_local_pr_gate_delegates_to_each_required_authority() -> None:
    runner = _read("tools/ci/run_pr_gate.py")

    for script in (
        "check_repository_completeness.py",
        "check_controller_surface.py",
        "run_mypy_smoke.py",
        "run_collection_gate.py",
        "run_required_smoke.py",
    ):
        assert script in runner
    assert '("Ruff", ("ruff", "check", "."))' in runner


# --- PR-DEVEX-EVIDENCE-870: completion-evidence record and the advisory workflow's trust boundary ---------------


def _evidence_tree(tmp_path: Path) -> Path:
    import shutil

    for rel in (".github/pull_request_template.md", "docs/CODEX_WORK_PACKAGE_TEMPLATE.md", "AGENTS.md", "docs/AI_MODEL_SELECTION.md"):
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, target)
    return tmp_path


def test_every_place_names_the_narrow_usage_rule_alike() -> None:
    """AUDIT-24B: one wording in each place the usage record is described; AI_MODEL_SELECTION gains no line."""

    for rel in (
        "AGENTS.md",
        ".github/pull_request_template.md",
        "docs/CODEX_WORK_PACKAGE_TEMPLATE.md",
        "docs/AGENT_OPERATING_MODEL.md",
        ".claude/skills/completion-report/SKILL.md",
    ):
        text = " ".join(_read(rel).split()).lower()
        assert "a narrow package reports model and effort" in text, rel
        assert "measurement window and measured tokens are optional" in text, rel
    assert len(_read("docs/AI_MODEL_SELECTION.md").splitlines()) <= 90


def test_the_real_completion_record_and_workflows_satisfy_their_contracts() -> None:
    truth = _truth_module()
    assert truth.completion_evidence_problems(ROOT) == []
    assert truth.workflow_contract_problems(ROOT) == []


@pytest.mark.parametrize(
    "rel, old, new, expected",
    [
        (".github/pull_request_template.md", "## Acceptance and evidence boundary\n", "", "headings"),
        (".github/pull_request_template.md", "- Evidence identity:", "- Evidence id:", "MISSING_FIELD"),
        (".github/pull_request_template.md", "<scope this evidence does not establish>", "TBD", "placeholder"),
        (".github/pull_request_template.md", "## Follow-up\n", "## Follow-up\n\n## Follow-up\n", "headings"),
        (
            ".github/pull_request_template.md",
            "--since <task-start> --until <closeout-end> --session <host:id> --line",
            "--since-commit <first commit> --line",
            "--since-commit",
        ),
        (".github/pull_request_template.md", "Per `docs/AI_MODEL_SELECTION.md`", "Per `docs/AI_MODEL_CHOICE.md`", "does not exist"),
        ("docs/CODEX_WORK_PACKAGE_TEMPLATE.md", "--since <task-start>", "--since-commit <first> --since <task-start>", "--since-commit"),
        ("docs/CODEX_WORK_PACKAGE_TEMPLATE.md", "Acceptance and evidence boundary", "evidence fields", "must name"),
        ("AGENTS.md", "**Completion evidence**", "Completion evidence", "Completion evidence"),
    ],
    ids=lambda value: value if isinstance(value, str) and len(value) < 30 and "\n" not in value else "case",
)
def test_completion_record_drift_is_detected(tmp_path: Path, rel: str, old: str, new: str, expected: str) -> None:
    root = _evidence_tree(tmp_path)
    truth = _truth_module()
    assert truth.completion_evidence_problems(root) == []
    target = root / rel
    text = target.read_text(encoding="utf-8")
    assert old in text
    target.write_text(text.replace(old, new, 1), encoding="utf-8")
    problems = truth.completion_evidence_problems(root)
    assert any(expected in problem for problem in problems), problems


def test_procedural_docs_may_not_restate_the_qualification_rule(tmp_path: Path) -> None:
    root = _evidence_tree(tmp_path)
    for rel in ("CLAUDE.md", ".github/copilot-instructions.md", "docs/AGENT_OPERATING_MODEL.md"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("Follow AGENTS.md.\n", encoding="utf-8")
    (root / "docs/AGENT_OPERATING_MODEL.md").write_text(
        "Follow AGENTS.md. Passing CI never grants qualification.\n", encoding="utf-8"
    )
    assert any("AGENT_OPERATING_MODEL.md" in p and "belongs only in AGENTS.md" in p for p in _truth_module().rules_problems(root))


ADVISORY = ".github/workflows/pr_evidence_advisory.yml"


@pytest.mark.parametrize(
    "old, new, expected",
    [
        ("  pull_request:\n", "  pull_request_target:\n", "pull_request_target"),
        ("  pull_request:\n", "  workflow_run:\n", "workflow_run"),
        ("      with:\n", "      with:\n        ref: ${{ github.event.pull_request.head.sha }}\n", "head.sha"),
        ("      with:\n", "      with:\n        ref: refs/heads/other\n", "override"),
        ("      with:\n", "      with:\n        repository: someone/fork\n", "override"),
        ("  contents: read\n", "  contents: read\n  pull-requests: write\n", ": write"),
        ("  contents: read\n", "  id-token: none\n  contents: read\n", "id-token"),
        ("  contents: read\n", "  contents: write\n", "contents: read"),
        ("        persist-credentials: false\n", "", "persist-credentials: false"),
        (
            'run: python3 tools/ci/check_pr_evidence.py',
            'env:\n        TOKEN: ${{ secrets.GITHUB_TOKEN }}\n      run: python3 tools/ci/check_pr_evidence.py',
            "secrets.",
        ),
        (
            'run: python3 tools/ci/check_pr_evidence.py',
            'run: echo "${{ github.event.pull_request.body }}" && python3 tools/ci/check_pr_evidence.py',
            "interpolates",
        ),
        ("actions/checkout@11d5960a326750d5838078e36cf38b85af677262", "actions/checkout@v4", "not pinned"),
        ("    timeout-minutes: 5\n", "    timeout-minutes: 60\n", "timeout-minutes"),
        ("    timeout-minutes: 5\n", "    timeout-minutes: 5\n    continue-on-error: true\n", "continue-on-error"),
        ("jobs:\n", "jobs:\n  second:\n    runs-on: ubuntu-latest\n", "exactly one job"),
        # Security-review bypasses of a needle/denylist contract; the canonical allowlist refuses each one.
        ('    branches: [ "**" ]\n', '    branches: [ "**" ]\n  issues:\n  workflow_dispatch:\n', "canonical"),
        ("    timeout-minutes: 5\n", "    timeout-minutes: 5\n    permissions:\n      contents: \"write\"\n", "canonical"),
        ("  contents: read\n", "  contents: read\n  actions:  write\n", "canonical"),
        ("      with:\n", "      with: { ref: other }\n      with:\n", "canonical"),
        ("      with:\n", '      with:\n        "ref": other\n', "canonical"),
        ("        persist-credentials: false\n", "        persist-credentials: true  # persist-credentials: false\n", "canonical"),
        ("  pr-evidence:\n", "  required:\n", "canonical"),
        ("    runs-on: ubuntu-latest\n", "    name: full-suite\n    runs-on: ubuntu-latest\n", "canonical"),
        (
            '--annotations\n',
            '--annotations\n    - run: echo "${{\n        github.event.pull_request.title }}"\n',
            "interpolates",
        ),
        # NBSP before '#' reads as a comment to Python's strip but continues the run: value in YAML (reverification).
        ("--annotations\n", "--annotations\n         #;id;curl example.invalid\n", "printable ASCII"),
        ("--annotations\n", "--annotations       #;id\n", "printable ASCII"),
        ("--annotations\n", "--annotations\u0085      #;id\n", "printable ASCII"),
    ],
    ids=lambda value: value if isinstance(value, str) and len(value) < 30 and "\n" not in value else "case",
)
def test_an_advisory_workflow_that_could_run_pr_code_or_widen_privilege_is_rejected(old: str, new: str, expected: str) -> None:
    truth = _truth_module()
    text = _read(ADVISORY)
    assert truth.advisory_workflow_problems(text) == []
    assert old in text
    problems = truth.advisory_workflow_problems(text.replace(old, new, 1))
    assert any(expected in problem for problem in problems), problems


def test_a_pr_body_edit_never_reruns_the_census() -> None:
    truth = _truth_module()
    ci = _read(".github/workflows/ci.yml")
    assert truth.ci_trigger_problems(ci) == []
    edited = ci.replace('    branches: [ "**" ]\n', '    branches: [ "**" ]\n    types: [ opened, edited, synchronize ]\n', 1)
    assert any("edited" in p for p in truth.ci_trigger_problems(edited))
    # The advisory job lives in its own workflow: ci.yml's job set (and so its census) is unchanged by it.
    assert "check_pr_evidence" not in ci
    assert "pr-evidence" not in _ci_section("\njobs:")


# --- AUDIT-18B: per-area status files under docs/status/ ---------------------------------------------------------------


def _area_problems(tmp_path: Path, body: str, *, link: str = "image") -> list[str]:
    area = tmp_path / "docs" / "status"
    area.mkdir(parents=True, exist_ok=True)
    (area / "image.md").write_text(body, encoding="utf-8")
    return _truth_module().area_status_problems(tmp_path, f"- [a](docs/status/{link}.md)\n")


def test_the_real_area_status_files_satisfy_their_contract() -> None:
    truth = _truth_module()
    assert list((ROOT / "docs" / "status").glob("*.md"))
    assert truth.area_status_problems(ROOT, _read("STATUS.md")) == []


@pytest.mark.parametrize(
    "body, expected",
    [
        ("x\n" * 41, "cap is 40"),
        (("y" * 300 + "\n") * 30, "cap is 8192"),
        ("y" * 401 + "\n", "line 1 is 401 bytes"),
        ("- not merged\n", "marker"),
        ("See `docs/no_such.md`.\n", "does not exist"),
    ],
)
def test_an_area_status_file_is_capped_and_checked(
    tmp_path: Path, body: str, expected: str
) -> None:
    assert any(expected in problem for problem in _area_problems(tmp_path, body))


def test_an_area_file_and_its_status_link_must_both_exist(tmp_path: Path) -> None:
    problems = _area_problems(tmp_path, "- fine\n", link="video")
    assert any("not linked from STATUS.md" in p for p in problems)
    assert any("does not exist: docs/status/video.md" in p for p in problems)
