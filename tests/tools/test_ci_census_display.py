"""CI-XIO-EXIT: a one-process shard run stays on the display it was given, and real failures still fail it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import affected_tests  # noqa: E402
import census_shards as cs  # noqa: E402
import ffmpeg_lane  # noqa: E402

pytestmark = pytest.mark.tool_nightly


def _run_shard(tmp_path: Path, monkeypatch, *, workers: int = 1, code: int = 0, xml: bool = True):
    """``run_shard`` over one free and one screen file, with pytest itself replaced by a record of its command."""

    root = tmp_path / "repo"
    (root / "tests" / "gui_v2").mkdir(parents=True)
    (root / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\npython_files = ["test_*.py"]\n',
        encoding="utf-8",
    )
    for rel in ("tests/test_free.py", "tests/gui_v2/test_screen.py"):
        (root / rel).write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    commands: list[list[str]] = []

    def fake_run(command, **_kwargs):
        commands.append(list(command))
        if xml:
            junit = next(a for a in command if a.startswith("--junitxml=")).split("=", 1)[1]
            Path(junit).write_text(cs.EMPTY_JUNIT, encoding="utf-8")
        return subprocess.CompletedProcess(command, code)

    monkeypatch.setattr(cs.subprocess, "run", fake_run)
    out = tmp_path / "out"
    result = cs.run_shard(1, 0, out, root=root, workers=workers)
    return result, commands, out


def _disables_xvfb(command: list[str]) -> bool:
    return "no:xvfb" in command


def test_a_run_under_a_display_does_not_start_a_second_x_server(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("DISPLAY", ":99")

    _, commands, _ = _run_shard(tmp_path, monkeypatch)

    assert [_disables_xvfb(c) for c in commands] == [True]


def test_only_the_one_process_group_of_a_shard_with_workers_uses_the_given_display(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("DISPLAY", ":99")

    _, commands, _ = _run_shard(tmp_path, monkeypatch, workers=2)

    assert [("-n" in c, _disables_xvfb(c)) for c in commands] == [(True, False), (False, True)]


def test_without_a_display_the_plugin_still_provides_one(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("DISPLAY", raising=False)

    _, commands, _ = _run_shard(tmp_path, monkeypatch)

    assert [_disables_xvfb(c) for c in commands] == [False]


@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize(("code", "xml"), [(1, True), (-11, False), (0, False)])
def test_a_failure_a_crash_or_a_missing_result_file_still_fails_the_shard(
    tmp_path: Path, monkeypatch, workers: int, code: int, xml: bool
) -> None:
    monkeypatch.setenv("DISPLAY", ":99")

    result, _, out = _run_shard(tmp_path, monkeypatch, workers=workers, code=code, xml=xml)

    assert result != 0
    assert (
        json.loads((out / "census-shard-0.result.json").read_text(encoding="utf-8"))["exit_code"]
        == result
    )


@pytest.mark.parametrize("already", [None, "elsewhere"])
def test_every_hosted_runner_puts_the_repository_root_on_pythonpath(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, already: str | None
) -> None:
    """A test that starts Python in another folder must behave alike in the gate, the Windows lane and the shards."""

    seen: list[tuple[Path, list[str]]] = []

    def fake_run(command, *, cwd, env, **_kwargs):
        seen.append((Path(cwd), env["PYTHONPATH"].split(os.pathsep)))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.delenv("PYTHONPATH", raising=False)
    if already:
        monkeypatch.setenv("PYTHONPATH", already)
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(ffmpeg_lane, "lane_files", lambda: ["tests/test_a.py"])

    cs._run_pytest(tmp_path / "a.args", tmp_path / "a.xml", tmp_path, [])
    ffmpeg_lane.main(["--out-dir", str(tmp_path / "lane")])
    affected_tests.run(["tests/test_a.py"], root=tmp_path, workers=1)

    assert len(seen) == 3
    for root, path in seen:
        assert str(root) in path
        assert ("elsewhere" in path) is bool(already)
