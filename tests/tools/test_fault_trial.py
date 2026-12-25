"""CI-FAULT-TRIAL: the monthly fault trial on a tiny made-up package, and the rules its workflow must keep."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "fault_trial", ROOT / "tools" / "ci" / "fault_trial.py"
)
assert _spec and _spec.loader
ft = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = ft  # dataclasses look their module up by name
_spec.loader.exec_module(ft)

WORKFLOW = (ROOT / ".github" / "workflows" / "fault_trial_monthly.yml").read_text(encoding="utf-8")

#: One place of each kind, and nothing else that could be changed.
MODULE = """\
def same(a, b):
    return a == b


def both(a, b):
    return a and b


def limit():
    return 3


def yes():
    return True


def refuse(value):
    if value:
        pass
    raise ValueError("no value")


def pick(flag, a, b):
    return a if flag else b
"""

#: Text, logging, type hints and import-time guards: no places here.
SKIPPED = '''\
import logging
from typing import TYPE_CHECKING, Literal

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    LIMIT = 1


def words(a: Literal[1], b: "int" = None) -> Literal[2]:
    """One is 1, and a == b."""
    logger.info("count %s", a == 1)
    print(1 == 2)
    return f"{a == 1:>3}"


if __name__ == "__main__":
    words(None)
'''

TEST = """\
from src.queue.sample import same


def test_same():
    assert same(1, 1)
    assert not same(1, 2)
"""


def _write(root: Path, relative: str, text: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


@pytest.fixture
def package(tmp_path: Path) -> Path:
    root = tmp_path / "package"
    _write(
        root,
        "pyproject.toml",
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\naddopts = ["--import-mode=importlib"]\n',
    )
    _write(root, "src/__init__.py", "")
    _write(root, "src/queue/__init__.py", "")
    _write(root, "src/queue/sample.py", MODULE)
    _write(root, "tests/queue/test_sample.py", TEST)
    return root


def _fault(root: Path, kind: str, name: str = "sample.py"):
    return next(f for f in ft.find_faults(root) if f.kind == kind and f.path.endswith(name))


def test_each_kind_is_found_once_and_the_change_is_what_the_kind_says(package: Path) -> None:
    faults = ft.find_faults(package)
    assert sorted(f.kind for f in faults) == sorted(ft.KINDS)
    changed = {f.kind: ft.apply(package.joinpath(f.path).read_bytes(), f).decode() for f in faults}
    assert "return (a != b)" in changed["compare"]
    assert "return (a or b)" in changed["boolop"]
    assert "return (4)" in changed["number"]
    assert "return False" in changed["return_bool"]
    assert (
        "raise ValueError" not in changed["raise"] and "    pass\n\n\ndef pick" in changed["raise"]
    )
    assert "a if (not flag) else b" in changed["default_branch"]
    for text in changed.values():
        compile(text, "sample.py", "exec")


def test_an_if_with_a_plain_else_has_its_branches_swapped_but_an_elif_chain_end_counts_once(
    package: Path,
) -> None:
    _write(
        package,
        "src/queue/sample.py",
        "def f(a, b):\n    if a:\n        x = 'p'\n    elif b:\n        x = 'q'\n    else:\n        x = 'r'\n    return x\n",
    )
    faults = [f for f in ft.find_faults(package) if f.kind == "default_branch"]
    assert [f.line for f in faults] == [4]
    assert (
        "elif (not b):"
        in ft.apply(package.joinpath(faults[0].path).read_bytes(), faults[0]).decode()
    )


def test_text_logging_type_hints_tests_and_generated_files_are_left_alone(package: Path) -> None:
    _write(package, "src/queue/sample.py", SKIPPED)
    _write(package, "src/queue/test_inside.py", MODULE)
    _write(package, "src/queue/built.py", "# Generated file. Do not edit.\n" + MODULE)
    _write(package, "src/other/sample.py", MODULE)
    assert ft.find_faults(package) == []


def test_a_bom_and_non_ascii_text_keep_the_change_in_place(package: Path) -> None:
    path = package / "src/queue/sample.py"
    path.write_bytes("\ufeffdef f(a):\n    return 'héllo' if a == 'ü' else ''\n".encode())
    fault = _fault(package, "compare")
    assert (
        ft.apply(path.read_bytes(), fault).decode()
        == "\ufeffdef f(a):\n    return 'héllo' if (a != 'ü') else ''\n"
    )


def test_the_same_seed_gives_the_same_faults_and_every_kind_gets_a_turn(package: Path) -> None:
    _write(package, "src/video/more.py", MODULE)
    faults = ft.find_faults(package)
    first = ft.pick(faults, "2027-01", 6)
    assert first == ft.pick(ft.find_faults(package), "2027-01", 6)
    assert sorted(f.kind for f in first) == sorted(ft.KINDS)
    assert any(ft.pick(faults, f"2027-{month:02}", 6) != first for month in range(2, 13))
    assert len(ft.pick(faults, "2027-01", 100)) == len(faults)


def test_every_verdict_once_and_the_checkout_is_never_written(
    package: Path, tmp_path: Path
) -> None:
    original = (package / "src/queue/sample.py").read_bytes()
    _write(package, "src/queue/lonely.py", MODULE)
    _write(package, "src/queue/broken.py", "def f():\n    return 1\n")
    _write(
        package,
        "tests/queue/test_broken.py",
        "from src.queue.broken import f\n\n\ndef test_f():\n    assert f() == 2\n",
    )
    copy = tmp_path / "copy"
    ft.copy_source(package, copy)

    compare = _fault(copy, "compare")
    number = next(
        f for f in ft.find_faults(copy) if f.path == "src/queue/sample.py" and f.kind == "number"
    )
    boolop = next(
        f for f in ft.find_faults(copy) if f.path == "src/queue/sample.py" and f.kind == "boolop"
    )
    lonely = next(f for f in ft.find_faults(copy) if f.path == "src/queue/lonely.py")
    broken = next(f for f in ft.find_faults(copy) if f.path == "src/queue/broken.py")
    senseless = ft.Fault("src/queue/sample.py", "raise", 1, 0, 3, "((", "def")

    def runner(where: Path, tests: list[str], limit: float) -> int | None:
        assert where == copy
        if any("broken" in test for test in tests):
            return 1
        text = (where / "src/queue/sample.py").read_text(encoding="utf-8")
        if "return (a or b)" in text:
            return None
        return 1 if "a != b" in text else 0

    faults = [compare, number, boolop, lonely, broken, senseless]
    rows = ft.run_trial(copy, faults, runner=runner)
    assert [row["verdict"] for row in rows] == [
        ft.NOTICED,
        ft.NOT_NOTICED,
        ft.TIMED_OUT,
        ft.NO_TEST,
        ft.SKIPPED,
        ft.NO_SENSE,
    ]
    assert (copy / "src/queue/sample.py").read_bytes() == original, "each fault is taken out again"
    assert (package / "src/queue/sample.py").read_bytes() == original


def test_the_real_test_run_notices_a_tested_fault_and_not_an_untested_one(
    package: Path, tmp_path: Path
) -> None:
    copy = tmp_path / "copy"
    ft.copy_source(package, copy)
    faults = [_fault(copy, "compare"), _fault(copy, "number")]
    rows = ft.run_trial(copy, faults)
    assert [row["verdict"] for row in rows] == [ft.NOTICED, ft.NOT_NOTICED]
    assert rows[0]["tests_run"] == rows[0]["tests_total"] == 1


def test_faults_left_when_the_time_is_up_are_named_not_lost(package: Path, tmp_path: Path) -> None:
    copy = tmp_path / "copy"
    ft.copy_source(package, copy)
    now = iter([0.0, 0.0, 0.0, 5000.0, 5000.0, 5000.0])
    rows = ft.run_trial(
        copy,
        ft.find_faults(copy)[:2],
        runner=lambda *_: 0,
        budget=1000,
        clock=lambda: next(now, 5000.0),
    )
    assert [row["verdict"] for row in rows] == [ft.NOT_NOTICED, ft.OUT_OF_TIME]


def test_outside_github_actions_only_the_list_is_allowed(
    package: Path, monkeypatch, capsys
) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(ft, "copy_source", lambda *_: pytest.fail("copied the source"))
    assert ft.main(["--root", str(package), "--seed", "2027-01"]) == 2
    assert "--list" in capsys.readouterr().err
    assert ft.main(["--root", str(package), "--seed", "2027-01", "--list"]) == 0
    assert capsys.readouterr().out.count("src/queue/sample.py:") == len(ft.KINDS)


def test_the_shards_share_the_faults_and_merge_into_one_table(
    package: Path, tmp_path: Path, monkeypatch, capsys
) -> None:
    _write(package, "src/video/more.py", MODULE)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("FAULT_TRIAL_SEED", "2027-01")
    monkeypatch.setenv("FAULT_TRIAL_NUMBER", "12")
    monkeypatch.setattr(ft, "run_pytest", lambda *_: 0)
    results = tmp_path / "results"
    for shard in range(2):
        assert (
            ft.main(
                [
                    "--root",
                    str(package),
                    "--shard",
                    str(shard),
                    "--shards",
                    "2",
                    "--out-dir",
                    str(results),
                ]
            )
            == 0
        )
    capsys.readouterr()
    out = tmp_path / "report"
    merge = ["--merge", str(results), "--shards", "2", "--out-dir", str(out)]
    assert ft.main(merge) == 0
    table = capsys.readouterr().out
    assert "seed 2027-01" in table and ft.NOT_NOTICED in table
    record = json.loads((out / "fault-trial.json").read_text(encoding="utf-8"))
    assert len(record["faults"]) == 12
    assert len({(f["path"], f["line"], f["kind"]) for f in record["faults"]}) == 12
    (results / "fault-trial-shard-1.json").unlink()
    assert ft.main(merge) == 1
    assert "shard 1" in capsys.readouterr().out


def test_a_trial_in_which_no_test_passes_without_a_fault_is_broken(
    package: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(ft, "run_pytest", lambda *_: 4)
    assert (
        ft.main(["--root", str(package), "--seed", "2027-01", "--out-dir", str(tmp_path / "out")])
        == 1
    )


def test_the_workflow_runs_monthly_and_by_hand_reads_only_and_gates_nothing() -> None:
    triggers = WORKFLOW[WORKFLOW.index("\non:") : WORKFLOW.index("\njobs:")]
    assert "workflow_dispatch:" in triggers and "schedule:" in triggers
    assert "seed:" in triggers and "number:" in triggers
    assert "pull_request" not in triggers and "push:" not in triggers
    assert re.search(r"^permissions:\n  contents: read\n", WORKFLOW, flags=re.MULTILINE)
    assert "write" not in re.sub(r"#.*", "", WORKFLOW)
    uses = re.findall(r"uses: (\S+)", WORKFLOW)
    assert uses and all(re.search(r"@[0-9a-f]{40}$", u) for u in uses)
    minutes = [int(value) for value in re.findall(r"timeout-minutes: (\d+)", WORKFLOW)]
    assert len(minutes) == WORKFLOW.count("runs-on:") == 2 and max(minutes) <= 45
    shards = int(re.search(r"--shards (\d+)", WORKFLOW).group(1))
    assert f"shard: {list(range(shards))}" in WORKFLOW
    assert re.sub(r"#.*", "", WORKFLOW).count(f"--shards {shards}") == 2
