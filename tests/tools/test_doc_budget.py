"""The documentation byte budget (tools/ci/doc_budget.py): caps, the growth trigger, anti-gaming rules and hook mode."""

from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.tool_nightly

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "doc_budget_under_test", ROOT / "tools" / "ci" / "doc_budget.py"
)
assert SPEC and SPEC.loader
budget = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(budget)

CAPS = {
    "status": 20480,
    "task_map": 8192,
    "subsystem": 40960,
    "work_package": 30720,
    "work_package_done": 4096,
    "runbook": 15360,
}
SUBSYSTEM = "docs/Subsystems/QUEUE.md"
RUNBOOK = "docs/runbooks/run.md"
PACKAGE = "docs/work_packages/WP.md"


def _text(size: int, head: str = "# Title\n") -> str:
    """Exactly ``size`` bytes of short lines."""

    filler = ("x" * 99 + "\n") * (size // 100 + 1)
    return (head + filler)[:size]


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def _config(root: Path, **overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "caps": dict(CAPS),
        "line_bytes": 400,
        "total_budget": 1_000_000,
        "records": {},
        "frozen": [],
        "owner_approved": [],
    }
    for path in root.rglob("*.md"):
        rel = path.relative_to(root).as_posix()
        if budget.kind_of(rel):
            config["records"][rel] = len(path.read_bytes())
    config.update(overrides)
    return config


def _save(root: Path, config: dict[str, Any]) -> None:
    _write(root, budget.CONFIG, json.dumps(config))


def _base(root: Path, config: dict[str, Any] | None) -> Any:
    """The tree as it is now, as the base commit."""

    sizes = {
        p.relative_to(root).as_posix(): len(p.read_bytes()) for p in root.rglob("*") if p.is_file()
    }
    return budget.Base(sizes, {}, copy.deepcopy(config))


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    _write(tmp_path, "AGENTS.md", "# Rules\n")
    _write(tmp_path, "STATUS.md", _text(2000))
    _write(tmp_path, "docs/CODEX_MAP.md", _text(1000))
    _write(tmp_path, SUBSYSTEM, _text(2000))
    _write(tmp_path, RUNBOOK, _text(2000))
    _write(tmp_path, PACKAGE, _text(2000, "# WP\n\nStatus: open\n"))
    _save(tmp_path, _config(tmp_path))
    return tmp_path


def _problems(root: Path, base: Any = None) -> str:
    return "\n".join(budget.problems(root, base))


def test_a_tree_within_budget_passes(tree: Path) -> None:
    assert budget.problems(tree) == []
    assert budget.problems(tree, _base(tree, _config(tree))) == []


@pytest.mark.parametrize(
    ("rel", "kind", "head"),
    [
        ("STATUS.md", "status", "# T\n"),
        ("docs/CODEX_MAP.md", "task_map", "# T\n"),
        (SUBSYSTEM, "subsystem", "# T\n"),
        (RUNBOOK, "runbook", "# T\n"),
        (PACKAGE, "work_package", "# T\n\nStatus: open\n"),
        (PACKAGE, "work_package_done", "# T\n\nStatus: closed\n"),
        (PACKAGE, "work_package_done", "# T\n\nStatus: parked\n"),
        (PACKAGE, "work_package_done", "# T\n\nStatus: retired\n"),
    ],
)
def test_each_file_cap(tree: Path, rel: str, kind: str, head: str) -> None:
    _write(tree, rel, _text(CAPS[kind] - 1, head))
    _save(tree, _config(tree))
    assert budget.problems(tree) == []
    _write(tree, rel, _text(CAPS[kind], head))
    _save(tree, _config(tree))
    assert f"has reached its {CAPS[kind]} cap" in _problems(tree)


@pytest.mark.parametrize("rel", ["STATUS.md", "docs/CODEX_MAP.md"])
def test_line_cap(tree: Path, rel: str) -> None:
    _write(tree, rel, "# T\n" + "y" * 401 + "\n")
    assert "line 2 is 401 bytes" in _problems(tree)


def test_sizes_ignore_windows_line_endings(tree: Path) -> None:
    _write(tree, "STATUS.md", _text(2000).replace("\n", "\r\n"))
    assert budget.problems(tree) == []


@pytest.mark.parametrize(("record", "allowed"), [(4000, 5000), (50000, 58192)])
def test_growth_trigger_is_a_quarter_or_eight_kilobytes(
    tree: Path, record: int, allowed: int
) -> None:
    config = _config(tree)
    config["caps"]["subsystem"] = 100_000  # a roomy cap, so the 8 KB limit can be reached
    config["records"][SUBSYSTEM] = record
    _save(tree, config)
    _write(tree, SUBSYSTEM, _text(allowed))
    assert budget.problems(tree, _base(tree, config)) == []
    _write(tree, SUBSYSTEM, _text(allowed + 1))
    assert "read the whole file and condense it" in _problems(tree, _base(tree, config))


def test_a_record_raised_without_shrinking_fails(tree: Path) -> None:
    before = _config(tree)
    base = _base(tree, before)
    _write(tree, SUBSYSTEM, _text(3000))
    after = copy.deepcopy(before)
    after["records"][SUBSYSTEM] = 3000
    _save(tree, after)
    assert "record rose from 2000 to 3000 without a condensation" in _problems(tree, base)
    after["records"][SUBSYSTEM] = 2999  # a record that is not the real size
    _save(tree, after)
    assert "is not its real size 3000" in _problems(tree, base)


def test_a_condensed_file_takes_a_new_record(tree: Path) -> None:
    before = _config(tree)
    before["records"][SUBSYSTEM] = 24000
    _write(tree, SUBSYSTEM, _text(30000))
    base = _base(tree, before)
    _write(
        tree, SUBSYSTEM, _text(26000)
    )  # smaller than the base by more than 10%, within 70% of the cap
    after = copy.deepcopy(before)
    after["records"][SUBSYSTEM] = 26000
    _save(tree, after)
    assert budget.problems(tree, base) == []
    _write(tree, SUBSYSTEM, _text(29000))  # a token trim is not a condensation
    after["records"][SUBSYSTEM] = 29000
    _save(tree, after)
    assert "without a condensation" in _problems(tree, base)


def test_a_frozen_file_may_only_shrink(tree: Path) -> None:
    _write(tree, SUBSYSTEM, _text(50000))
    config = _config(tree, frozen=[SUBSYSTEM])
    _save(tree, config)
    base = _base(tree, config)
    assert budget.problems(tree, base) == []
    _write(tree, SUBSYSTEM, _text(45000))
    assert budget.problems(tree, base) == []
    _write(tree, SUBSYSTEM, _text(50001))
    assert "is frozen over its 40960 cap and grew" in _problems(tree, base)
    _write(tree, SUBSYSTEM, _text(35000))  # under the cap but above 70%: still frozen
    thawed = _config(tree)
    _save(tree, thawed)
    assert "may leave the frozen list only at 70%" in _problems(tree, base)


@pytest.mark.parametrize("item", ["caps.runbook", "total_budget", "line_bytes"])
def test_a_cap_raised_without_the_owner_fails(tree: Path, item: str) -> None:
    before = _config(tree)
    base = _base(tree, before)
    after = copy.deepcopy(before)
    holder, key = (after["caps"], item.split(".")[1]) if "." in item else (after, item)
    holder[key] += 1
    _save(tree, after)
    assert f"raises {item}" in _problems(tree, base)
    approval = {"item": item, "value": holder[key], "pr": "#999", "words": "Raise it, I approve."}
    for broken in (
        {**approval, "pr": ""},
        {**approval, "words": ""},
        {**approval, "value": holder[key] + 1},
    ):
        after["owner_approved"] = [broken]
        _save(tree, after)
        assert f"raises {item}" in _problems(tree, base)
    after["owner_approved"] = [approval]
    _save(tree, after)
    assert budget.problems(tree, base) == []


def test_freezing_another_file_needs_the_owner(tree: Path) -> None:
    before = _config(tree)
    base = _base(tree, before)
    _write(tree, RUNBOOK, _text(16000))
    after = _config(tree, frozen=[RUNBOOK])
    _save(tree, after)
    assert f"freezes {RUNBOOK}" in _problems(tree, base)


def test_a_new_document_must_be_linked(tree: Path) -> None:
    base = _base(tree, _config(tree))
    _write(tree, "docs/notes/new.md", "# New\n")
    assert "docs/notes/new.md is new and orphaned" in _problems(tree, base)
    _write(tree, SUBSYSTEM, _text(1900) + "[new](../notes/new.md)\n")
    assert budget.problems(tree, base) == []


def test_a_work_package_needs_a_status_line(tree: Path) -> None:
    for head in ("# WP\n", "# WP\n\nStatus: done soon\n", "# WP\n\nStatus: open\nStatus: closed\n"):
        _write(tree, PACKAGE, head)
        assert "needs exactly one line" in _problems(tree)


def test_the_total_budget(tree: Path) -> None:
    total = sum(len(p.read_bytes()) for p in tree.rglob("*.md"))
    _save(tree, _config(tree, total_budget=total))
    assert budget.problems(tree) == []
    _write(tree, "docs/archive/old.md", _text(5000))  # the archive is not live
    assert budget.problems(tree) == []
    _write(tree, "docs/notes/dumped.txt", "z")
    assert "over the total budget" in _problems(tree)


def test_the_archive_only_takes_unchanged_moves(tree: Path) -> None:
    config = _config(tree)
    base = _base(tree, config)
    _write(tree, "docs/archive/dump.md", _text(300))
    assert "docs/archive/ is frozen" in _problems(tree, base)


def test_records_must_match_governed_files(tree: Path) -> None:
    (tree / RUNBOOK).unlink()
    assert "which is not a governed file" in _problems(tree)
    _write(tree, "docs/runbooks/other.md", "# O\n")
    assert "docs/runbooks/other.md has no record" in _problems(tree)
    budget.record(tree, [RUNBOOK, "docs/runbooks/other.md"])
    assert budget.problems(tree) == []


def _git(root: Path, *args: str) -> None:
    command = [
        "git",
        "-C",
        str(root),
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
        *args,
    ]
    subprocess.run(command, check=True, capture_output=True)


def test_the_base_comes_from_git(tree: Path) -> None:
    _git(tree, "init", "-q", "-b", "main")
    _git(tree, "config", "core.autocrlf", "false")
    _git(tree, "add", "-A")
    _git(tree, "commit", "-q", "-m", "base")
    _git(tree, "switch", "-q", "-c", "work")
    config = json.loads((tree / budget.CONFIG).read_text(encoding="utf-8"))
    config["total_budget"] += 1
    _save(tree, config)
    assert "raises total_budget" in _problems(tree)  # uncommitted
    _git(tree, "commit", "-q", "-am", "raise")
    assert "raises total_budget" in _problems(tree)  # committed on the branch
    _git(tree, "switch", "-q", "main")
    _git(tree, "merge", "-q", "--ff-only", "work")
    assert "raises total_budget" in _problems(
        tree
    )  # on main itself: judged against the previous commit


def test_the_required_ci_job_has_the_history_the_comparison_needs() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    required = workflow[workflow.index("\n  required:") : workflow.index("\n  full-suite-shard:")]
    assert "fetch-depth: 0" in required and "python3 tools/ci/ci_truth.py" in required
    truth = (ROOT / "tools" / "ci" / "ci_truth.py").read_text(encoding="utf-8")
    assert '"doc_budget.py").problems(ROOT)' in truth


def _hook(root: Path, tool: str, rel: str, **tool_input: str) -> subprocess.CompletedProcess[str]:
    payload = {"tool_name": tool, "tool_input": {"file_path": str(root / rel), **tool_input}}
    return subprocess.run(
        [sys.executable, str(ROOT / "tools" / "ci" / "doc_budget.py"), "--hook"],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_hook_blocks_a_crossing_edit(tree: Path) -> None:
    result = _hook(
        tree, "Edit", "STATUS.md", old_string="# Title\n", new_string="# Title\n" + "word\n" * 200
    )
    assert result.returncode == 2
    assert "Condense the file first" in result.stderr
    written = _hook(tree, "Write", "docs/runbooks/huge.md", content=_text(CAPS["runbook"]))
    assert written.returncode == 2
    long_line = _hook(
        tree, "Edit", "STATUS.md", old_string="# Title\n", new_string="é" * 201 + "\n"
    )
    assert long_line.returncode == 2


def test_hook_passes_a_harmless_edit(tree: Path) -> None:
    result = _hook(
        tree, "Edit", "STATUS.md", old_string="# Title\n", new_string="# Title, current\n"
    )
    assert (result.returncode, result.stderr) == (0, "")
    assert _hook(tree, "Write", "src/module.py", content="x" * 100_000).returncode == 0


def test_hook_always_lets_a_file_shrink(tree: Path) -> None:
    _write(tree, "STATUS.md", _text(CAPS["status"] + 5000))
    assert _hook(tree, "Write", "STATUS.md", content=_text(CAPS["status"] + 100)).returncode == 0
