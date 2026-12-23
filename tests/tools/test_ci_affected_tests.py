"""CI-LEAN: the affected-test selection behind ``run_pr_gate.py --parity``."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.ci import affected_tests

sys.path.insert(0, str(Path(affected_tests.__file__).parent))

FILES = {
    "src/__init__.py": "",
    "src/catalog.py": "from src.catalog_animate import SPEC\n",
    "src/catalog_animate.py": "SPEC = 1\n",
    "src/registry.py": "from src.catalog import SPEC\n",
    "src/other.py": "VALUE = 2\n",
    "src/lent.py": "VALUE = 5\n",
    "src/pack/__init__.py": "from src.pack.engine import Engine as Motor\nfrom .wheel import Wheel\n",
    "src/pack/engine.py": "Engine = 6\n",
    "src/pack/wheel.py": "Wheel = 7\n",
    "tools/review_deploy_tool.py": "VALUE = 3\n",
    "services/gateway/review_gateway/__init__.py": "",
    "services/gateway/review_gateway/store.py": "VALUE = 4\n",
    "docs/schemas/sync-contract.v1.json": "{}\n",
    "tests/helpers/fakes.py": "from src.other import VALUE\n",
    "tests/video/test_animate.py": "from src.catalog_animate import SPEC\n",
    "tests/video/test_catalog.py": "from src.catalog import SPEC\n",
    "tests/video/test_registry.py": "from src import registry\n",
    "tests/video/test_uses_a_helper.py": "from tests.helpers.fakes import VALUE\n",
    "tests/video/test_lends.py": "from src.lent import VALUE\n",
    "tests/video/test_borrows.py": "from tests.video.test_lends import VALUE\n",
    "tests/video/test_borrows_again.py": "from tests.video import test_borrows\n",
    "tests/pack/test_motor.py": "from src.pack import Motor\n",
    "tests/pack/test_wheel.py": "from src.pack import Wheel\n",
    "tests/tools/test_deploy_by_path.py": "TOOL = 'tools/review_deploy_tool.py'\n",
    "tests/gateway/test_store.py": "from review_gateway.store import VALUE\n",
    "tests/gateway/test_schema.py": "SCHEMA = 'sync-contract.v1.json'\n",
    "tests/gui/conftest.py": "",
    "tests/gui/test_panel.py": "def test_x():\n    pass\n",
}


@pytest.fixture(scope="module")
def tree(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("affected")
    for relative, text in FILES.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def _select(tree: Path, *changed: str) -> list[str]:
    active = [path for path in FILES if Path(path).name.startswith("test_")]
    return affected_tests.select(changed, root=tree, active=active)


def test_a_split_out_module_selects_its_own_and_its_facades_tests(tree: Path) -> None:
    # The stale version pin of #466 lived in a test that imported only the facade.
    assert _select(tree, "src/catalog_animate.py") == [
        "tests/video/test_animate.py",
        "tests/video/test_catalog.py",
    ]


def test_a_change_reaches_tests_through_a_helper_module(tree: Path) -> None:
    assert _select(tree, "src/other.py") == ["tests/video/test_uses_a_helper.py"]


def test_a_change_reaches_tests_that_borrow_from_another_test_file(tree: Path) -> None:
    # #1309: the failing test built its backend with another test file's ``_backend``.
    assert _select(tree, "src/lent.py") == [
        "tests/video/test_borrows.py",
        "tests/video/test_borrows_again.py",
        "tests/video/test_lends.py",
    ]


def test_a_change_reaches_only_the_tests_that_take_its_names_from_the_package(tree: Path) -> None:
    # #1309: that ``_backend`` came from ``from src.video import ComfyWorkflowVideoBackend``.
    assert _select(tree, "src/pack/engine.py") == ["tests/pack/test_motor.py"]
    assert _select(tree, "src/pack/wheel.py") == ["tests/pack/test_wheel.py"]


def test_files_loaded_by_path_and_service_packages_are_found(tree: Path) -> None:
    assert _select(tree, "tools/review_deploy_tool.py") == ["tests/tools/test_deploy_by_path.py"]
    assert _select(tree, "services/gateway/review_gateway/store.py") == [
        "tests/gateway/test_store.py"
    ]
    assert _select(tree, "docs/schemas/sync-contract.v1.json") == ["tests/gateway/test_schema.py"]


def test_changed_tests_folder_conftests_and_unrelated_documents(tree: Path) -> None:
    assert _select(tree, "tests/video/test_registry.py") == ["tests/video/test_registry.py"]
    assert _select(tree, "tests/gui/conftest.py") == ["tests/gui/test_panel.py"]
    assert _select(tree, "docs/notes.md", "src/deleted_module.py") == []


def test_journeys_the_hosted_runner_skips_are_left_out(tree: Path) -> None:
    (skipped,) = affected_tests.HOSTED_RUNNER_SKIPS

    assert affected_tests.select([skipped], root=tree, active=[skipped]) == []
    assert (affected_tests.ROOT / skipped).is_file()


def _shadow(tree: Path, *changed: str, event: str = "pull_request") -> dict[str, object]:
    active = [path for path in FILES if Path(path).name.startswith("test_")]
    return affected_tests.shadow_selection(changed, root=tree, event=event, active=active)


def test_shadow_measures_the_existing_selector_in_file_units(tree: Path) -> None:
    record = _shadow(tree, "src/other.py")
    assert record["selected_files"] == _select(tree, "src/other.py")
    assert record["selected_count"] == 1 < record["full_count"]
    assert record["fallback_reason"] == ""


@pytest.mark.parametrize(
    "path",
    [
        "unknown/path.py",
        "README.md",
        ".github/workflows/ci.yml",
        "tools/ci/policy.json",
        "tests/gui/conftest.py",
        "config/conftest.py",
        "pyproject.toml",
        "requirements.txt",
        "constraints/requirements-extra.txt",
        "docs/requirements-extra.txt",
    ],
)
def test_shadow_falls_back_for_unmodelled_changes(tree: Path, path: str) -> None:
    record = _shadow(tree, path)
    assert record["selected_count"] == record["full_count"]
    assert path in record["fallback_reason"]


@pytest.mark.parametrize("event", ["push", "schedule", "workflow_dispatch", "other"])
def test_shadow_never_selects_a_subset_for_non_pr_events(tree: Path, event: str) -> None:
    record = _shadow(tree, "src/other.py", event=event)
    assert record["selected_count"] == record["full_count"]
    assert record["fallback_reason"] == f"{event}: not a pull request"


def test_shadow_empty_selection_falls_back(tree: Path) -> None:
    record = _shadow(tree, "docs/notes.md")
    assert record["selected_count"] == record["full_count"]
    assert record["fallback_reason"] == "empty selection"


@pytest.mark.parametrize("broken", ["src/other.py", "src/catalog.py", "tests/helpers/fakes.py"])
def test_shadow_parse_failure_in_changed_file_facade_or_helper_falls_back(
    tmp_path: Path,
    broken: str,
) -> None:
    for relative, text in FILES.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("invalid (" if relative == broken else text, encoding="utf-8")
    record = _shadow(
        tmp_path, "src/catalog_animate.py" if broken == "src/catalog.py" else "src/other.py"
    )
    assert record["selected_count"] == record["full_count"]
    assert "could not read or parse" in record["fallback_reason"]


def test_a_deleted_module_no_test_reaches_falls_back(tree: Path) -> None:
    record = _shadow(tree, "src/deleted.py")
    assert record["selected_count"] == record["full_count"]
    assert record["fallback_reason"] == "empty selection"


def test_changed_files_include_committed_uncommitted_and_untracked_work(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )

    git("init", "-q")
    for name in ("committed.py", "edited.py"):
        (tmp_path / name).write_text("a\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "base")
    git("branch", "base")
    (tmp_path / "committed.py").write_text("b\n", encoding="utf-8")
    git("commit", "-qam", "change")
    (tmp_path / "edited.py").write_text("b\n", encoding="utf-8")
    (tmp_path / "new.py").write_text("c\n", encoding="utf-8")

    assert affected_tests.changed_files("base", root=tmp_path) == [
        "committed.py",
        "edited.py",
        "new.py",
    ]


def test_the_selection_runs_with_the_hosted_runners_missing_tools_hidden(monkeypatch) -> None:
    observed: dict[str, object] = {}

    def fake_run(command, **kwargs):
        observed.update(command=command, env=kwargs["env"])
        argsfile = next(item for item in command if item.startswith("@"))[1:]
        observed["selected"] = Path(argsfile).read_text(encoding="utf-8").split()
        return subprocess.CompletedProcess(command, 3)

    monkeypatch.setattr(affected_tests.subprocess, "run", fake_run)

    assert affected_tests.run(["tests/a/test_one.py"]) == 3
    assert observed["selected"] == ["tests/a/test_one.py"]
    assert observed["env"][affected_tests.CI_PARITY_ENV] == "1"
    assert set(affected_tests.census_shards.pytest_args()) <= set(observed["command"])


def test_the_parity_switch_name_matches_the_helper_that_reads_it() -> None:
    from tests.helpers import host_isolation

    assert affected_tests.CI_PARITY_ENV == host_isolation.CI_PARITY_ENV


@pytest.fixture
def scan_tree(tmp_path: Path) -> Path:
    for name in (
        "tests/system/test_reads_all_of_src.py",
        "tests/system/test_slow_scan.py",
        "tests/system/test_reads_docs.py",
        "tests/tools/test_harness_scan.py",
    ):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("def test_x():\n    pass\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    return tmp_path


# ---------------------------------------------------------------- CI-GATE-WARN: source-wide tests

WIDE = "tests/system/test_reads_all_of_src.py"
SLOW = "tests/system/test_slow_scan.py"


@pytest.fixture
def wide(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        affected_tests,
        "SOURCE_WIDE",
        {WIDE: ("src/",), SLOW: ("src/",), "tests/system/test_reads_docs.py": ("docs/",)},
    )


def _select_wide(tree: Path, *changed: str) -> list[str]:
    active = [WIDE, SLOW, "tests/system/test_reads_docs.py"]
    return affected_tests.select(changed, root=tree, active=active)


def test_any_change_under_a_scanned_folder_selects_the_source_wide_test(
    scan_tree: Path, wide: None
) -> None:
    # src/other.py is imported by nothing in the scan test: only the folder list reaches it.
    assert _select_wide(scan_tree, "src/other.py") == sorted([WIDE, SLOW])
    assert _select_wide(scan_tree, "docs/notes.md") == ["tests/system/test_reads_docs.py"]
    assert _select_wide(scan_tree, "tools/review_deploy_tool.py") == []


def test_harness_source_scans_are_selected_too(
    scan_tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import harness_policy

    scan = "tests/tools/test_harness_scan.py"
    monkeypatch.setattr(affected_tests, "SOURCE_WIDE", {})
    monkeypatch.setattr(harness_policy, "SOURCE_SCANS", {scan: ("src", "tools")})

    assert affected_tests.select(["src/other.py"], root=scan_tree, active=[scan]) == [scan]
    assert affected_tests.select(["tools/x.py"], root=scan_tree, active=[scan]) == [scan]
    assert affected_tests.select(["docs/x.json"], root=scan_tree, active=[scan]) == []


def test_a_slow_scan_is_named_not_run(scan_tree: Path, wide: None, monkeypatch) -> None:
    timings = SimpleNamespace(files={WIDE: 2000, SLOW: 40_000})
    monkeypatch.setattr(affected_tests.census_weights, "load_timings", lambda _path: timings)

    assert _select_wide(scan_tree, "src/other.py") == [WIDE]
    run, warn = affected_tests.split_by_cost([WIDE, SLOW, "tests/unrecorded.py"], root=scan_tree)
    assert run == [WIDE, "tests/unrecorded.py"]
    assert warn == [SLOW]


def test_main_prints_the_slow_scans_it_did_not_run(
    wide: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(affected_tests, "changed_files", lambda base: ["src/other.py"])
    monkeypatch.setattr(affected_tests, "select", lambda changed: [WIDE])
    monkeypatch.setattr(affected_tests, "skipped_source_wide", lambda changed: [SLOW])
    monkeypatch.setattr(affected_tests, "estimated_seconds", lambda selected: 1.0)

    assert affected_tests.main(["--list"]) == 0
    out = capsys.readouterr().out
    assert "WARNING" in out and f"python -m pytest {SLOW}" in out


def test_every_listed_source_wide_test_exists_and_reads_a_real_folder() -> None:
    import harness_policy

    root = affected_tests.ROOT
    active = set(affected_tests.census_shards.active_test_files(root))
    listed = {
        **affected_tests.SOURCE_WIDE,
        **affected_tests.GIT_PATH_SCANS,
        **harness_policy.SOURCE_SCANS,
    }
    assert set(listed) <= active
    for test, prefixes in affected_tests.SOURCE_WIDE.items():
        for prefix in prefixes:
            assert (root / prefix).exists(), f"{test}: {prefix} does not exist"


def _walks_src(path: Path) -> bool:
    """A test that walks a folder named ``src`` (the string, or a module constant holding it)."""

    module = ast.parse(path.read_text(encoding="utf-8-sig"))
    named = {
        target.id
        for node in module.body
        if isinstance(node, ast.Assign)
        and any(isinstance(c, ast.Constant) and c.value == "src" for c in ast.walk(node.value))
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    for node in ast.walk(module):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"glob", "rglob", "iterdir"}
        ):
            receiver = list(ast.walk(node.func.value))
            if any(isinstance(n, ast.Constant) and n.value == "src" for n in receiver) or any(
                isinstance(n, ast.Name) and n.id in named for n in receiver
            ):
                return True
    return False


#: Walk ``src`` but the folder they scan is covered another way, or the walk is not a scan of the application.
NOT_SOURCE_WIDE = {
    "tests/tools/test_gpu_hang_recorder.py",  # one case walks src for a path; fails in a shared run (recursion)
}


def test_a_test_that_walks_src_is_listed_as_source_wide() -> None:
    import harness_policy

    root = affected_tests.ROOT
    listed = {*affected_tests.SOURCE_WIDE, *harness_policy.SOURCE_SCANS, *NOT_SOURCE_WIDE}
    unlisted = [
        test
        for test in affected_tests.census_shards.active_test_files(root)
        if test not in listed and _walks_src(root / test)
    ]
    assert not unlisted, f"add to affected_tests.SOURCE_WIDE (CI-GATE-WARN): {unlisted}"


def test_git_path_scan_includes_runtime_state_even_in_a_clean_checkout() -> None:
    test = "tests/safety/test_runtime_state_hygiene.py"
    for prefix in ("state/", "src/state/", "data/", "presets/"):
        assert test in affected_tests.source_wide_triggers([prefix + "probe.json"], [test])


def _timed_tree(root: Path) -> list[str]:
    names = [f"tests/test_{name}.py" for name in ("free_a", "free_b", "free_c", "window")]
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("import tkinter\n" if "window" in name else "import json\n", "utf-8")
    manifest = affected_tests.census_weights.build_manifest(
        dict.fromkeys(names, 20_000), "unit test"
    )
    (root / "tools" / "ci").mkdir(parents=True)
    (root / affected_tests.census_weights.TIMINGS_RELATIVE_PATH).write_text(
        json.dumps(manifest), "utf-8"
    )
    return names


def test_free_files_run_side_by_side_and_every_selected_file_runs_exactly_once(
    tmp_path: Path,
) -> None:
    names = _timed_tree(tmp_path)
    side, alone = affected_tests.worker_groups(names, 2, root=tmp_path)
    assert len(side) == affected_tests.MAX_WORKERS
    assert alone == ["tests/test_window.py"]
    assert sorted([*alone, *(test for group in side for test in group)]) == sorted(names)
    assert len(affected_tests.worker_groups(names, 8, root=tmp_path)[0]) == 2
    assert affected_tests.worker_groups(names, 1, root=tmp_path) == ([], names)
    assert affected_tests.worker_groups(names[:1], 2, root=tmp_path) == ([], names[:1])


@pytest.mark.parametrize(
    ("codes", "expected"), [((0, 0, 0), 0), ((0, 1, 0), 1), ((5, 0, 0), 0), ((5, 5, 5), 5)]
)
def test_a_failure_in_any_group_fails_the_run(
    tmp_path: Path, monkeypatch, codes: tuple[int, int, int], expected: int
) -> None:
    names = _timed_tree(tmp_path)
    results = iter(codes)

    class Process:
        def __init__(self, *args: object, **kwargs: object) -> None:
            self.code = next(results)

        def wait(self) -> int:
            return self.code

        def poll(self) -> int:
            return self.code

    monkeypatch.setattr(affected_tests.subprocess, "Popen", Process)
    monkeypatch.setattr(
        affected_tests.subprocess,
        "run",
        lambda *args, **kwargs: affected_tests.subprocess.CompletedProcess(args, next(results)),
    )
    assert affected_tests.run(names, root=tmp_path) == expected


def test_a_changed_file_is_parsed_again(tmp_path: Path) -> None:
    module = tmp_path / "test_x.py"
    module.write_text("import json\n", "utf-8")
    assert affected_tests.imported_names(module, "test_x") == {"json"}
    module.write_text("import pathlib\n", "utf-8")
    assert affected_tests.imported_names(module, "test_x") == {"pathlib"}
