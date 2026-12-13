from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.ci.check_controller_surface import inspect_controller_surfaces, lock_in_improvements

ROOT = Path(__file__).resolve().parents[2]


def _source(lines: int) -> str:
    return "".join(f"VALUE_{index} = {index}\n" for index in range(lines))


def _write_baseline(root: Path, *, ceiling: int, new_limit: int = 5) -> Path:
    baseline = root / "tools/ci/controller_surface_baseline.json"
    baseline.parent.mkdir(parents=True)
    baseline.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "metric": "physical_lines",
                "new_controller_limit": new_limit,
                "ceilings": {"src/controller/app_controller.py": ceiling},
            }
        ),
        encoding="utf-8",
    )
    return baseline


def _controller(root: Path, name: str, lines: int) -> None:
    path = root / "src/controller" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_source(lines), encoding="utf-8")


def _codes(root: Path, baseline: Path) -> set[str]:
    return {issue.code for issue in inspect_controller_surfaces(root, baseline)}


def test_equal_current_ceiling_passes(tmp_path: Path) -> None:
    baseline = _write_baseline(tmp_path, ceiling=3)
    _controller(tmp_path, "app_controller.py", 3)

    assert inspect_controller_surfaces(tmp_path, baseline) == []


def test_growth_fails(tmp_path: Path) -> None:
    baseline = _write_baseline(tmp_path, ceiling=3)
    _controller(tmp_path, "app_controller.py", 4)

    assert _codes(tmp_path, baseline) == {"CONTROLLER_GROWTH"}


def test_reduction_without_lowering_ceiling_fails_actionably(tmp_path: Path) -> None:
    baseline = _write_baseline(tmp_path, ceiling=3)
    _controller(tmp_path, "app_controller.py", 2)

    issues = inspect_controller_surfaces(tmp_path, baseline)

    assert {issue.code for issue in issues} == {"CEILING_NOT_LOWERED"}
    assert "lower the checked-in ceiling" in issues[0].detail


def test_reduction_with_lowered_ceiling_passes(tmp_path: Path) -> None:
    baseline = _write_baseline(tmp_path, ceiling=2)
    _controller(tmp_path, "app_controller.py", 2)

    assert inspect_controller_surfaces(tmp_path, baseline) == []


def test_new_oversized_top_level_controller_fails(tmp_path: Path) -> None:
    baseline = _write_baseline(tmp_path, ceiling=3, new_limit=5)
    _controller(tmp_path, "app_controller.py", 3)
    _controller(tmp_path, "new_controller.py", 6)

    assert _codes(tmp_path, baseline) == {"NEW_OVERSIZED_CONTROLLER"}


def _with_module_ceiling(baseline: Path, relative: str, ceiling: int) -> Path:
    payload = json.loads(baseline.read_text(encoding="utf-8"))
    payload["module_ceilings"] = {relative: ceiling}
    baseline.write_text(json.dumps(payload), encoding="utf-8")
    return baseline


def _executor_baseline(root: Path, *, ceiling: int, lines: int) -> Path:
    baseline = _write_baseline(root, ceiling=3)
    _controller(root, "app_controller.py", 3)
    module = root / "src/pipeline/executor.py"
    module.parent.mkdir(parents=True)
    module.write_text(_source(lines), encoding="utf-8")
    return _with_module_ceiling(baseline, "src/pipeline/executor.py", ceiling)


@pytest.mark.parametrize(
    ("lines", "codes"),
    [(3, set()), (4, {"MODULE_GROWTH"}), (2, {"CEILING_NOT_LOWERED"})],
)
def test_a_named_module_outside_the_controllers_has_the_same_ratchet(
    tmp_path: Path, lines: int, codes: set[str]
) -> None:
    baseline = _executor_baseline(tmp_path, ceiling=3, lines=lines)

    assert _codes(tmp_path, baseline) == codes


def test_a_missing_ratcheted_module_fails(tmp_path: Path) -> None:
    baseline = _executor_baseline(tmp_path, ceiling=3, lines=3)
    (tmp_path / "src/pipeline/executor.py").unlink()

    assert _codes(tmp_path, baseline) == {"RATCHET_TARGET_MISSING"}


def test_a_top_level_controller_cannot_be_listed_as_a_module(tmp_path: Path) -> None:
    baseline = _with_module_ceiling(
        _write_baseline(tmp_path, ceiling=3), "src/controller/app_controller.py", 3
    )

    with pytest.raises(ValueError, match="belongs in ceilings"):
        inspect_controller_surfaces(tmp_path, baseline)


def test_the_checked_in_baseline_limits_the_executor() -> None:
    payload = json.loads(
        (ROOT / "tools/ci/controller_surface_baseline.json").read_text(encoding="utf-8")
    )

    assert "src/pipeline/executor.py" in payload["module_ceilings"]


# --- AUDIT-03: the file-size ratchet over all of src --------------------------------------------------------------


def _size_tree(
    root: Path, *, ceilings: dict[str, int] | None = None, recorded: list[str] | None = None
) -> Path:
    baseline = _write_baseline(root, ceiling=3)
    _controller(root, "app_controller.py", 3)
    payload = json.loads(baseline.read_text(encoding="utf-8"))
    payload["source_ceilings"] = ceilings or {}
    payload["recorded_large_files"] = recorded or []
    baseline.write_text(json.dumps(payload), encoding="utf-8")
    return baseline


def _module(root: Path, relative: str, lines: int) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_source(lines), encoding="utf-8")


BIG = "src/gui/big_view.py"
MID = "src/app/mid_service.py"


@pytest.mark.parametrize("relative", ["src/app/new_module.py", "src/controller/services/nested.py"])
def test_an_unlisted_source_file_may_reach_800_lines_and_no_more(
    tmp_path: Path, relative: str
) -> None:
    baseline = _size_tree(tmp_path)
    _module(tmp_path, relative, 800)
    assert inspect_controller_surfaces(tmp_path, baseline) == []

    _module(tmp_path, relative, 801)
    issues = inspect_controller_surfaces(tmp_path, baseline)

    assert [(i.code, i.path) for i in issues] == [("NEW_OVERSIZED_SOURCE", relative)]
    assert "extract a module" in issues[0].detail


def test_a_new_top_level_controller_is_reported_once_under_its_own_limit(tmp_path: Path) -> None:
    baseline = _size_tree(tmp_path)
    _controller(tmp_path, "new_controller.py", 801)

    assert [i.code for i in inspect_controller_surfaces(tmp_path, baseline)] == [
        "NEW_OVERSIZED_CONTROLLER"
    ]


@pytest.mark.parametrize(
    ("lines", "codes"),
    [
        (1600, set()),
        (1601, {"MODULE_GROWTH"}),
        (1599, {"CEILING_NOT_LOWERED"}),
        (801, {"CEILING_NOT_LOWERED"}),
        (800, {"CEILING_NOT_NEEDED"}),
    ],
)
def test_a_large_file_keeps_an_exact_ceiling(tmp_path: Path, lines: int, codes: set[str]) -> None:
    baseline = _size_tree(tmp_path, ceilings={BIG: 1600})
    _module(tmp_path, BIG, lines)

    assert _codes(tmp_path, baseline) == codes


@pytest.mark.parametrize(
    ("lines", "codes"),
    [
        (801, set()),
        (1499, set()),
        (1500, {"LARGE_FILE_GROWTH"}),
        (800, {"RECORD_NOT_NEEDED"}),
    ],
)
def test_a_recorded_file_may_move_below_1500_lines(
    tmp_path: Path, lines: int, codes: set[str]
) -> None:
    baseline = _size_tree(tmp_path, recorded=[MID])
    _module(tmp_path, MID, lines)

    assert _codes(tmp_path, baseline) == codes


def test_a_size_entry_for_a_deleted_file_fails(tmp_path: Path) -> None:
    baseline = _size_tree(tmp_path, ceilings={BIG: 1600}, recorded=[MID])

    assert [(i.code, i.path) for i in inspect_controller_surfaces(tmp_path, baseline)] == [
        ("RATCHET_TARGET_MISSING", MID),
        ("RATCHET_TARGET_MISSING", BIG),
    ]


@pytest.mark.parametrize(
    ("ceilings", "recorded", "message"),
    [
        ({"src/controller/app_controller.py": 3}, [], "belongs in ceilings"),
        ({}, ["src/controller/app_controller.py"], "belongs in ceilings"),
        ({MID: 1600}, [MID], "listed twice"),
    ],
)
def test_a_file_is_listed_in_one_place_only(
    tmp_path: Path, ceilings: dict[str, int], recorded: list[str], message: str
) -> None:
    baseline = _size_tree(tmp_path, ceilings=ceilings, recorded=recorded)

    with pytest.raises(ValueError, match=message):
        inspect_controller_surfaces(tmp_path, baseline)


def test_update_lowers_and_drops_entries_but_never_raises_or_adds(tmp_path: Path) -> None:
    shrunk, grown, small = "src/a/shrunk.py", "src/a/grown.py", "src/a/small.py"
    baseline = _size_tree(
        tmp_path,
        ceilings={shrunk: 1600, grown: 1600, small: 1600, "src/a/gone.py": 1600},
        recorded=[MID, "src/a/now_small.py"],
    )
    _module(tmp_path, shrunk, 900)
    _module(tmp_path, grown, 1700)
    _module(tmp_path, small, 800)
    _module(tmp_path, MID, 1500)
    _module(tmp_path, "src/a/now_small.py", 10)
    _module(tmp_path, "src/a/unlisted.py", 900)

    lock_in_improvements(tmp_path, baseline)

    payload = json.loads(baseline.read_text(encoding="utf-8"))
    assert payload["source_ceilings"] == {shrunk: 900, grown: 1600}
    assert payload["recorded_large_files"] == [MID]
    assert payload["ceilings"] == {"src/controller/app_controller.py": 3}
    assert {(i.code, i.path) for i in inspect_controller_surfaces(tmp_path, baseline)} == {
        ("MODULE_GROWTH", grown),
        ("LARGE_FILE_GROWTH", MID),
        ("NEW_OVERSIZED_SOURCE", "src/a/unlisted.py"),
    }


def test_the_checked_in_baseline_passes_on_this_tree() -> None:
    assert inspect_controller_surfaces(ROOT) == []
