"""CI-PHONE-E2E-TIME: the parts of the ``phone-e2e`` matrix together run every phone test file exactly once."""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import census_weights  # noqa: E402
import phone_e2e_shards as shards  # noqa: E402

WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
JOB = WORKFLOW[WORKFLOW.index("\n  phone-e2e:") :]
COUNT = 3


def test_the_parts_are_the_whole_folder_with_no_file_twice() -> None:
    parts = shards.parts(COUNT)
    every = sorted(
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "tests" / "phone_e2e").rglob("test_*.py")
    )
    assert sorted(file for part in parts for file in part) == every
    assert all(parts)


def test_the_workflow_runs_every_part_and_only_the_picked_files() -> None:
    assert f"shard: {list(range(COUNT))}" in JOB
    assert f"phone_e2e_shards.py --shards {COUNT} --shard ${{{{ matrix.shard }}}}" in JOB
    assert "fail-fast: false" in JOB
    assert re.findall(r"python -m pytest (\S+ \S+)", JOB) == ["$(cat phone-e2e-files.txt)"]


def test_a_new_file_lands_in_exactly_one_part_with_nothing_to_list(tmp_path: Path) -> None:
    folder = tmp_path / "tests" / "phone_e2e"
    shutil.copytree(ROOT / "tests" / "phone_e2e", folder, ignore=shutil.ignore_patterns("screens"))
    (tmp_path / "tools" / "ci").mkdir(parents=True)
    shutil.copy(ROOT / shards.TIMINGS, tmp_path / shards.TIMINGS)
    new = "tests/phone_e2e/test_zz_added_later.py"
    (tmp_path / new).write_text("def test_x() -> None:\n    pass\n", encoding="utf-8")

    parts = shards.parts(COUNT, tmp_path)

    assert sum(part.count(new) for part in parts) == 1
    assert sorted(file for part in parts for file in part) == shards.test_files(tmp_path)


def test_the_recorded_times_balance_the_parts() -> None:
    timings = census_weights.load_timings(ROOT / shards.TIMINGS)
    assert timings is not None
    weights = census_weights.weigh(shards.test_files(), timings).weights
    loads = census_weights.shard_loads(shards.parts(COUNT), weights)
    # Fails when the suite has outgrown three parts: about 13 min of tests leaves no room under the 15 min target.
    assert max(loads) <= 13 * 60_000, loads
