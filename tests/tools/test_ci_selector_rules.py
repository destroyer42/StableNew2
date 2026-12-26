"""CI-SELECTOR-RULES: a change with a known set of tests runs those on a pull request, not everything."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import affected_tests  # noqa: E402
import census_shards as cs  # noqa: E402
import harness_policy  # noqa: E402
import pr_selection as ps  # noqa: E402
import validation_plan as vp  # noqa: E402

pytestmark = pytest.mark.tool_nightly

ACTIVE = cs.active_test_files(ROOT)
ONE_FILE_EACH = {
    "docs/schemas/phone_contract/": "docs/schemas/phone_contract/features/motions.json",
    "comfy_nodes/": "comfy_nodes/stablenew/stablenew_hold_frames.py",
    "tools/matrix/spec/": "tools/matrix/spec/families.v1.yaml",
    ".claude/hooks/": ".claude/hooks/guard_push.py",
    "src/image_backends/limit_records.json": "src/image_backends/limit_records.json",
    "src/video/limit_records.json": "src/video/limit_records.json",
    "src/pipeline/njr_compiler": "src/pipeline/njr_compiler.py",
}
#: How a test says that it reads the files of a rule (the compiler has its own test below).
SPELLINGS = {
    "docs/schemas/phone_contract/": ("phone_contract",),
    "comfy_nodes/": ("comfy_nodes/", '"comfy_nodes"', "owned_comfy_node", "OWNED_NODE_SOURCE_DIR"),
    "tools/matrix/spec/": ("tools/matrix", "tools.matrix"),
    ".claude/hooks/": (".claude/hooks", '".claude" / "hooks"'),
    "src/image_backends/limit_records.json": ("limit_records",),
    "src/video/limit_records.json": ("limit_records",),
}
#: Tests that name one of them but read none: the tests of these rules and of the selector.
NOT_READERS = {
    "tests/tools/test_ci_selector_rules.py",
    "tests/tools/test_ci_harness_policy.py",
    "tests/tools/test_ci_rules_before_push.py",
}


def choose(*changed: str) -> ps.Selection:
    return ps.choose(changed, root=ROOT, active=ACTIVE)


@pytest.mark.parametrize("rule", ONE_FILE_EACH)
def test_a_rule_selects_its_tests_instead_of_everything(rule: str) -> None:
    path = ONE_FILE_EACH[rule]
    assert (ROOT / path).is_file()
    named = affected_tests.covering_tests(path, ACTIVE, strict=True)
    selection = choose(path)
    assert selection.scope == ps.AFFECTED, selection.reason
    assert named and named <= set(selection.files)
    assert set(ps.always_run_files(ROOT, ACTIVE)) <= set(selection.files)


def test_every_rule_is_exercised_and_an_unknown_neighbour_still_runs_everything() -> None:
    assert set(ONE_FILE_EACH) == set(affected_tests.COVERED_BY)
    for unknown in (".claude/settings.json", "docs/schemas/unread_9137.json", "newtree/thing.py"):
        assert choose(*ONE_FILE_EACH.values(), unknown).scope == ps.FULL, unknown


@pytest.mark.parametrize("rule", SPELLINGS)
def test_every_test_that_names_the_files_is_on_the_rule_or_always_runs(rule: str) -> None:
    covered = affected_tests.covering_tests(ONE_FILE_EACH[rule], ACTIVE)
    covered |= set(ps.always_run_files(ROOT, ACTIVE)) | NOT_READERS
    missing = [
        test
        for test in ACTIVE
        if test not in covered
        and any(s in (ROOT / test).read_text(encoding="utf-8-sig") for s in SPELLINGS[rule])
    ]
    assert not missing, f"add to affected_tests.COVERED_BY[{rule!r}]: {missing}"


def test_a_rule_that_names_a_missing_test_runs_everything(monkeypatch) -> None:
    monkeypatch.setitem(affected_tests.COVERED_BY, "comfy_nodes/", ("tests/video/test_gone.py",))
    selection = choose(ONE_FILE_EACH["comfy_nodes/"])
    assert selection.scope == ps.FULL and "test_gone.py" in selection.reason


@pytest.mark.parametrize("rule", ONE_FILE_EACH)
def test_a_rule_keeps_its_harness_and_nightly_tests(rule: str, monkeypatch) -> None:
    """Both policies leave out what ``unreached`` returns; the rule holds even where no import or name shows it."""

    path = ONE_FILE_EACH[rule]
    monkeypatch.setattr(harness_policy._Graph, "closure", lambda self, test: {"tests/none.py"})
    named = sorted(affected_tests.covering_tests(path, ACTIVE))
    assert harness_policy.run_all_reason([path]) == ""
    assert harness_policy.unreached([path], [*named, "tests/test_other.py"], root=ROOT) == [
        "tests/test_other.py"
    ]


def test_the_side_lanes_of_hooks_and_custom_nodes() -> None:
    assert vp.lanes_for([ONE_FILE_EACH[".claude/hooks/"]]) == {
        "phone_e2e": False,
        "ffmpeg_lane": False,
        "windows": False,
    }
    lanes = vp.lanes_for([ONE_FILE_EACH["comfy_nodes/"]])
    assert lanes["ffmpeg_lane"] and not lanes["phone_e2e"]


def test_a_deleted_module_runs_the_tests_that_import_or_name_it(tmp_path: Path) -> None:
    for rel, text in {
        "tests/test_importer.py": "from src.gone_panel import Panel\n",
        "tests/test_namer.py": "TOOL = 'src/gone_panel.py'\n",
        "tests/test_other.py": "import json\n",
    }.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    affected_tests.subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    tests = ["tests/test_importer.py", "tests/test_namer.py", "tests/test_other.py"]
    result = affected_tests.shadow_selection(
        ["src/gone_panel.py"], event="pull_request", root=tmp_path, active=tests
    )
    assert result["fallback_reason"] == ""
    assert result["selected_files"] == tests[:2]


def test_an_unreadable_module_still_runs_everything(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "broken.py").write_text("def (:\n", encoding="utf-8")
    result = affected_tests.shadow_selection(
        ["src/broken.py"], event="pull_request", root=tmp_path, active=["tests/test_a.py"]
    )
    assert "could not read or parse" in str(result["fallback_reason"])


def test_a_module_that_a_helper_only_names_in_a_string_is_followed() -> None:
    """``setting_sources_cases`` patches the engine choice by name; the compiler it calls imports it."""

    changed = ["src/pipeline/image_engine_choice.py"]
    assert "tests/pipeline/test_setting_sources.py" in affected_tests.select(changed, active=ACTIVE)
