"""TEST-OVERHAUL W1: which harness tests a pull request may skip, and that the census says so."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

from tests.tools.ci_parse_cache import shared_parses  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import census_shards  # noqa: E402
import harness_policy  # noqa: E402
import validation_plan  # noqa: E402

pytestmark = pytest.mark.tool_nightly

HARNESS = "tests/tools/test_alpha_harness.py"
WORKER_HARNESS = "tests/tools/test_beta_harness.py"
HELPER_HARNESS = "tests/tools/test_gamma_harness.py"
INTEGRATION = "tests/integration/test_uses_harness.py"
PRODUCT = "tests/video/test_product.py"


def _tree(root: Path) -> Path:
    files = {
        "pyproject.toml": '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
        "src/__init__.py": "",
        "src/core.py": "",
        "src/video/__init__.py": "",
        "src/video/used.py": "LIMITS = 'limit_records.json'\n",
        "src/video/limit_records.json": "{}",
        "src/gui/__init__.py": "",
        "src/gui/panel.py": "",
        "tools/__init__.py": "",
        "tools/qualification/__init__.py": "",
        "tools/qualification/alpha/__init__.py": "",
        "tools/qualification/alpha/plan.py": "from src.video import used\n",
        "tools/qualification/alpha/probe.ps1": "",
        "tools/qualification/beta/__init__.py": "",
        "tools/qualification/beta/run.py": "WORKER = ['-m', 'tools.qualification.beta.worker']\n",
        "tools/qualification/beta/worker.py": "import src.core\n",
        "tests/__init__.py": "",
        "tests/tools/gamma_support.py": "from tools.qualification.alpha import plan\n",
        HARNESS: "from tools.qualification.alpha import plan\n",
        WORKER_HARNESS: "from tools.qualification.beta import run\n",
        HELPER_HARNESS: "import gamma_support\n",
        INTEGRATION: "from tools.qualification.alpha import plan\n",
        PRODUCT: "from src.gui import panel\n",
    }
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    return _tree(tmp_path)


def _skipped(tree: Path, *changed: str) -> list[str]:
    return harness_policy.skipped_tests(changed, census_shards.active_test_files(tree), root=tree)


ALL_SKIPPABLE = [HARNESS, WORKER_HARNESS, HELPER_HARNESS]


def test_only_harness_importers_are_ever_skippable(tree: Path) -> None:
    active = census_shards.active_test_files(tree)
    assert harness_policy.skippable(active, root=tree) == ALL_SKIPPABLE


def test_an_unrelated_change_skips_every_harness_test(tree: Path) -> None:
    assert _skipped(tree, "src/gui/panel.py") == ALL_SKIPPABLE


@pytest.mark.parametrize(
    ("changed", "still_skipped"),
    [
        ("src/video/used.py", [WORKER_HARNESS]),  # imported by the alpha harness
        ("src/video/limit_records.json", [WORKER_HARNESS]),  # data beside, and named by, it
        ("src/core.py", [HARNESS, HELPER_HARNESS]),  # reached through a ``-m`` worker string
        ("tools/qualification/alpha/probe.ps1", [WORKER_HARNESS]),  # inside the harness package
        ("tests/tools/gamma_support.py", [HARNESS, WORKER_HARNESS]),
        (HARNESS, [WORKER_HARNESS, HELPER_HARNESS]),
    ],
)
def test_a_reachable_change_runs_the_tests_that_reach_it(
    tree: Path, changed: str, still_skipped: list[str]
) -> None:
    assert _skipped(tree, changed) == still_skipped


def test_a_deleted_module_still_runs_its_importers(tree: Path) -> None:
    (tree / "src/video/used.py").unlink()
    assert _skipped(tree, "src/video/used.py") == [WORKER_HARNESS]


@pytest.mark.parametrize(
    "changed",
    [
        "pyproject.toml",
        "requirements-dev.txt",
        "tests/conftest.py",
        "tests/tools/conftest.py",
        "tools/ci/census_shards.py",
        ".github/workflows/ci.yml",
        "somewhere/else.json",
    ],
)
def test_changes_the_graph_cannot_describe_skip_nothing(tree: Path, changed: str) -> None:
    assert harness_policy.run_all_reason([changed])
    assert _skipped(tree, "src/gui/panel.py", changed) == []


def test_a_file_that_does_not_parse_skips_nothing(tree: Path) -> None:
    (tree / "src/video/used.py").write_text("def broken(:\n", encoding="utf-8")
    assert _skipped(tree, "src/gui/panel.py") == []


def test_classify_applies_the_rule_only_when_given_the_tree(tree: Path) -> None:
    assert validation_plan.classify(["src/gui/panel.py"]).harness_tests
    plan = validation_plan.classify(["src/gui/panel.py"], harness_root=tree)
    assert plan.full_census and not plan.harness_tests
    assert list(plan.harness_skip) == ALL_SKIPPABLE
    assert plan.as_dict()["harness_skip"] == ALL_SKIPPABLE


@pytest.mark.parametrize("event", ["push", "schedule", "workflow_dispatch"])
def test_only_pull_requests_skip(event: str, capsys: pytest.CaptureFixture[str]) -> None:
    argv = ["--harness", "--event", event, "--files", "tools/ci/validation_plan.py"]
    assert validation_plan.main(argv) == 0
    assert json.loads(capsys.readouterr().out)["harness_skip"] == []


@pytest.mark.usefixtures("shared_parses")
def test_the_real_tree_keeps_the_required_importers_running() -> None:
    active = census_shards.active_test_files(ROOT)
    skippable = set(harness_policy.skippable(active, root=ROOT))
    required = [
        "tests/video/test_wan22_experimental_workflow.py",
        "tests/tools/test_img_forge_100_acceptance_driver.py",
        *(t for t in active if t.startswith("tests/integration/test_pr_img_155_")),
    ]
    assert len(required) > 2
    assert not set(required) & skippable
    assert set(required) <= set(active)
    assert skippable, "the policy found no harness test at all"


@pytest.mark.usefixtures("shared_parses")
def test_a_source_only_change_runs_every_source_scanning_test() -> None:
    """PR 886: a change under ``src/`` alone once skipped a test that scans all of ``src/`` and broke main."""

    active = census_shards.active_test_files(ROOT)
    scanners = {test for test, trees in harness_policy.SOURCE_SCANS.items() if "src" in trees}
    skipped = set(_skipped(ROOT, "src/a_new_module_nothing_imports.py"))
    assert scanners <= set(active)
    assert not scanners & skipped
    assert skipped, "the other harness tests are still skipped"


@pytest.mark.parametrize(
    ("changed", "runs"), [("src/gui/panel.py", True), ("docs/data.json", False)]
)
def test_a_listed_scanner_runs_for_changes_under_its_trees(
    tree: Path, monkeypatch: pytest.MonkeyPatch, changed: str, runs: bool
) -> None:
    monkeypatch.setattr(harness_policy, "SOURCE_SCANS", {HARNESS: ("src",)})
    assert (HARNESS not in _skipped(tree, changed)) is runs


_WALKS = {"glob", "rglob", "iterdir", "walk"}


def _scans_a_source_tree(path: Path) -> bool:
    """A function that walks a folder and names ``src`` (itself or through a module constant), or walks ``x / "tools"``."""

    module = ast.parse(path.read_text(encoding="utf-8-sig"))

    def strings(node: ast.AST) -> set[object]:
        return {item.value for item in ast.walk(node) if isinstance(item, ast.Constant)}

    constants = {
        target.id: strings(node.value)
        for node in module.body
        if isinstance(node, ast.Assign) and isinstance(node.value, (ast.Tuple, ast.List))
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    for function in ast.walk(module):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        walked = [
            node.func.value
            for node in ast.walk(function)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _WALKS
        ]
        if not walked:
            continue
        named = strings(function)
        for node in ast.walk(function):
            if isinstance(node, ast.Name):
                named |= constants.get(node.id, set())
        if "src" in named or any(
            isinstance(receiver, ast.BinOp) and strings(receiver.right) == {"tools"}
            for receiver in walked
        ):
            return True
    return False


@pytest.mark.usefixtures("shared_parses")
def test_every_skippable_source_scanning_test_is_listed() -> None:
    skippable = harness_policy.skippable(census_shards.active_test_files(ROOT), root=ROOT)
    found = {test for test in skippable if _scans_a_source_tree(ROOT / test)}
    assert found == set(harness_policy.SOURCE_SCANS), "keep harness_policy.SOURCE_SCANS current"


def _run_census(tree: Path, out: Path, skip: list[str]) -> None:
    """Shard artifacts as ``run-shard`` writes them, without starting pytest (every shard is made empty of results)."""

    plan_path = out / "plan.json"
    out.mkdir(parents=True, exist_ok=True)
    plan_path.write_text(json.dumps({"harness_skip": skip}), encoding="utf-8")
    assert census_shards.skip_list(plan_path) == sorted(skip)
    for index in range(2):
        assert census_shards.run_shard(2, index, out, root=tree, skip=skip) == 0


@pytest.fixture
def no_pytest(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    ran: list[str] = []

    def fake_run(command: list[str], **_kwargs: object) -> object:
        argsfile = Path(command[-1].removeprefix("@"))
        ran.extend(argsfile.read_text(encoding="utf-8").split())
        xml = next(a for a in command if a.startswith("--junitxml=")).partition("=")[2]
        Path(xml).write_text(census_shards.EMPTY_JUNIT, encoding="utf-8")
        return type("Done", (), {"returncode": 0})()

    monkeypatch.setattr(census_shards.subprocess, "run", fake_run)
    return ran


def test_skipped_files_are_reported_and_never_run(
    tree: Path, tmp_path: Path, no_pytest: list[str]
) -> None:
    out = tmp_path / "results"
    _run_census(tree, out, ALL_SKIPPABLE)
    assert sorted(no_pytest) == [INTEGRATION, PRODUCT]

    problems, evidence = census_shards.verify_results(2, out, root=tree, skip=ALL_SKIPPABLE)
    assert problems == []
    assert evidence["skipped_by_policy"] == ALL_SKIPPABLE
    report = census_shards.render_aggregate(problems, evidence)
    assert "skipped_by_policy: 3 harness test files" in report and HARNESS in report

    # A verify that was not told about the skip, or was told something else, fails closed.
    assert census_shards.verify_results(2, out, root=tree)[0]
    assert census_shards.verify_results(2, out, root=tree, skip=[HARNESS])[0]
    # And a partial run never becomes the timing reference.
    manifest, refused = census_shards.refresh_timings(2, out, "a pull request", root=tree)
    assert manifest is None and "skipped_by_policy" in refused[0]


def test_verify_refuses_a_skip_the_policy_does_not_allow(
    tree: Path, tmp_path: Path, no_pytest: list[str]
) -> None:
    out = tmp_path / "results"
    _run_census(tree, out, [PRODUCT])
    problems, _ = census_shards.verify_results(2, out, root=tree, skip=[PRODUCT])
    assert any("may not skip" in problem for problem in problems)
