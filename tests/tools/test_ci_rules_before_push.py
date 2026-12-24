"""CI-RULES-BEFORE-PUSH: a broken project rule shows in the local gate, a new skip shows on the pull request."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import affected_tests  # noqa: E402
import census_shards as cs  # noqa: E402
import changed_skips  # noqa: E402
import rule_tests  # noqa: E402
import run_pr_gate  # noqa: E402


def test_the_gate_runs_the_rule_tests_and_the_skip_comparison() -> None:
    scripts = [Path(command[1]).name for _, command in run_pr_gate.GATE_STEPS if command[1:]]
    assert {"rule_tests.py", "changed_skips.py"} <= set(scripts)
    assert all((ROOT / name).is_file() for name in (*rule_tests.ALWAYS, *rule_tests.PHONE))


@pytest.mark.parametrize(
    "path",
    ["comfy_nodes/a.py", "tests/phone_e2e/test_a.py", affected_tests.GATEWAY_STATIC + "a.js"],
)
def test_the_phone_rules_join_when_the_change_touches_them(path: str) -> None:
    assert set(rule_tests.PHONE) <= set(rule_tests.files_for([path]))
    assert rule_tests.files_for(["src/a.py"]) == list(rule_tests.ALWAYS)
    assert set(rule_tests.PHONE) <= set(rule_tests.files_for(None))


def test_a_broken_rule_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "test_rule.py").write_text(
        "def test_the_rule():\n    assert False, 'deliberately broken rule'\n", encoding="utf-8"
    )
    monkeypatch.setattr(rule_tests, "ROOT", tmp_path)
    monkeypatch.setattr(rule_tests, "ALWAYS", ("test_rule.py",))
    monkeypatch.setattr(affected_tests, "changed_files", lambda base: ["src/a.py"])

    assert rule_tests.main([]) != 0
    assert "deliberately broken rule" in capfd.readouterr().out


@pytest.mark.parametrize(
    "path, test",
    [
        ("src/queue/new_rule.py", "tests/controller/test_batch_operations_service_201.py"),
        ("src/gui/views/new_tab.py", "tests/gui_v2/test_design_foundation_400.py"),
        ("src/new_module.py", "tests/tools/test_img115_harness.py"),
    ],
)
def test_the_tests_that_broke_where_packages_met_are_selected(path: str, test: str) -> None:
    active = cs.active_test_files(ROOT)
    assert test in affected_tests.source_wide_triggers([path], active)


# ---------------------------------------------------------------- an added skip

BASELINE = {
    "groups": [
        {"name": "ffmpeg", "ceiling": 3, "note": "as counted", "pattern": "ffmpeg"},
        {"name": "optional dependency", "ceiling": 1, "note": "as counted", "pattern": "opencv"},
    ]
}
PLAIN = "def test_x():\n    pass\n"


def _skipping(reason: str) -> str:
    return f"import pytest\n\n@pytest.mark.skip(reason='{reason}')\ndef test_x():\n    pass\n"


def _git(root: Path, *args: str) -> None:
    command = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args]
    subprocess.run(command, cwd=root, check=True, capture_output=True)


def _write(root: Path, name: str, text: str) -> None:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text, encoding="utf-8")


def _baseline(ffmpeg: int = 3, optional: int = 1, note: str = "") -> str:
    groups = [dict(group) for group in BASELINE["groups"]]
    groups[0]["ceiling"], groups[1]["ceiling"] = ffmpeg, optional
    groups[1]["note"] = note or ("as counted" if optional == 1 else "one more on purpose")
    return '{"groups": [\n' + ",\n".join(json.dumps(g) for g in groups) + "\n]}\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    _write(root, "pyproject.toml", "[tool.pytest.ini_options]\n")
    _write(root, "tools/ci/skip_baseline.json", _baseline())
    _write(root, "tests/test_a.py", PLAIN)
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    return root


def _check(repo: Path, *, local: bool = False) -> int:
    work = repo.parent / "work"
    work.mkdir(exist_ok=True)
    return changed_skips.check("HEAD", root=repo, work=work, local=local)


def test_an_added_skip_names_the_group_the_count_and_the_line(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "tests/test_a.py", _skipping("needs opencv"))

    assert _check(repo) == 1
    out = capsys.readouterr().out
    assert "add 1 skips in group 'optional dependency' (0 -> 1)" in out
    assert 'set "ceiling": 2 on line 3 of tools/ci/skip_baseline.json' in out


def test_a_raised_ceiling_or_a_moved_skip_passes(repo: Path) -> None:
    _write(repo, "tests/test_a.py", _skipping("needs opencv"))
    _write(repo, "tools/ci/skip_baseline.json", _baseline(optional=2))
    assert _check(repo) == 0

    _write(repo, "tools/ci/skip_baseline.json", _baseline())
    _git(repo, "commit", "-q", "-a", "-m", "has a skip")
    (repo / "tests/test_a.py").rename(repo / "tests/test_b.py")
    assert _check(repo) == 0


def test_a_skip_in_a_tool_test_needs_its_own_ceiling_raised(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    marked = _skipping("needs opencv").replace(
        "import pytest\n", "import pytest\n\npytestmark = pytest.mark.tool_nightly\n", 1
    )
    _write(repo, "pyproject.toml", "[tool.pytest.ini_options]\nmarkers = ['tool_nightly: x']\n")
    _write(repo, "tests/test_a.py", marked)
    _write(repo, "tools/ci/skip_baseline.json", _baseline(optional=2))
    assert _check(repo) == 1
    assert 'set "tool_ceiling": 1 on line 3 of' in capsys.readouterr().out

    raised = _baseline(note="one tool test").replace(
        '"ceiling": 1', '"ceiling": 1, "tool_ceiling": 1'
    )
    _write(repo, "tools/ci/skip_baseline.json", raised)
    assert _check(repo) == 0


@pytest.mark.parametrize(
    ("baseline", "sentence"),
    [
        (_baseline(optional=2, note="as counted"), "raises ceiling 1 -> 2 with an unchanged note"),
        (
            _baseline().replace('"ceiling": 1', '"ceiling": 1, "tool_ceiling": 1'),
            "raises tool_ceiling 0 -> 1 with an unchanged note",
        ),
        (_baseline(note=" "), "has no note"),
    ],
)
def test_a_group_must_say_why_on_its_own_line(
    repo: Path, capsys: pytest.CaptureFixture[str], baseline: str, sentence: str
) -> None:
    _write(repo, "tools/ci/skip_baseline.json", baseline)

    assert _check(repo, local=True) == 1
    out = capsys.readouterr().out
    assert f"group 'optional dependency' {sentence}" in out and "line 3 of" in out


def test_every_checked_in_group_has_a_note_and_two_raises_do_not_clash() -> None:
    text = (ROOT / changed_skips.BASELINE_PATH).read_text(encoding="utf-8")
    groups = json.loads(text)["groups"]

    assert changed_skips.note_problems(groups, groups, text) == []
    # Git joins two changes only if an unchanged line lies between them.
    lines = text.splitlines()
    edited = [
        [
            i
            for i in range(changed_skips.name_line(text, g["name"]), len(lines))
            if lines[i].lstrip().startswith(('"ceiling"', '"tool_ceiling"', '"note"'))
        ][:3]
        for g in groups
    ]
    assert all(second[0] - first[-1] > 1 for first, second in zip(edited, edited[1:], strict=False))


def test_on_this_pc_an_ffmpeg_skip_warns_and_does_not_fail(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "tests/test_a.py", _skipping("needs ffmpeg"))

    assert _check(repo, local=True) == 0
    out = capsys.readouterr().out
    assert "WARNING" in out and "group 'ffmpeg'" in out and "line 2" in out
    assert _check(repo) == 1


def test_a_selected_pull_request_run_compares_the_skips() -> None:
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    shard = workflow[workflow.index("  full-suite-shard:") : workflow.index("  full-suite:\n")]
    assert "changed_skips.py --base ${{ github.event.pull_request.base.sha }}" in shard
    assert "all_tests != 'true'" in shard and "fetch-depth: 0" in shard
