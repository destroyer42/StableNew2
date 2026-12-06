"""CN-UX: ControlNet map geometry and partial-slot warnings reach Preview as typed policy warnings (no GPU, no backend).

Real ``PromptPackNormalizedJobBuilder`` + real PromptPack and library files in ``tmp_path``; the warnings are the same
``PolicyWarning`` records Preview and the Queue summary already render (N1, warn don't block).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.conditioning.controlnet import CONTRACT, UNIT_CONTRACT
from src.conditioning.openpose import new_declaration
from src.pipeline.policy_warnings import (
    CODE_CONTROLNET_GEOMETRY,
    CODE_CONTROLNET_PARTIAL_SLOTS,
    pending_warnings,
)
from tests.conditioning.openpose_fixtures_210 import make_library, png_bytes
from tests.pipeline.test_openpose_compile_210 import Harness, _slot

MODEL = "xinsir_openpose_sdxl"


@pytest.fixture(autouse=True)
def _forge_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )


def _pose(asset: str, **extra: Any) -> dict[str, Any]:
    return {**new_declaration(asset, model=MODEL), **extra}


def _units(*assets: tuple[str, str], resize: str | None = None) -> dict[str, Any]:
    units = []
    for modality, asset in assets:
        unit = {**_pose(asset), "contract": UNIT_CONTRACT, "modality": modality}
        if resize is not None:
            unit["resize_mode"] = resize
        units.append(unit)
    return {"contract": CONTRACT, "units": units}


def _codes(record: Any) -> list[str]:
    return [item.code for item in pending_warnings(record)]


def _only(record: Any, code: str) -> Any:
    found = [item for item in pending_warnings(record) if item.code == code]
    assert len(found) == 1, [item.code for item in pending_warnings(record)]
    return found[0]


def test_a_landscape_pose_canvas_in_a_portrait_job_warns_with_the_figure_scale(
    tmp_path: Path,
) -> None:
    harness = Harness(
        tmp_path
    )  # the job is 512x512; the library's relaxed pose is 128x192 (portrait)
    make_library(tmp_path / "webui", {"Wide/arm_up_768x1024.png": png_bytes(256, 128)})

    record = harness.build(
        [_slot(0, "a person", controlnet_openpose=_pose("Wide/arm_up_768x1024.png"))]
    )[0]

    warning = _only(record, CODE_CONTROLNET_GEOMETRY)
    text = warning.text()
    assert "256x128" in text and "512x512" in text
    assert (
        "Resize and Fill" in text and "50%" in text
    )  # the 2:1 canvas fills half the square's height
    assert "Use a pose canvas shaped like the target (512x512)" in text


def test_a_map_shaped_like_the_job_adds_no_geometry_warning(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    make_library(tmp_path / "webui", {"Square/pose.png": png_bytes(1024, 1024)})

    record = harness.build([_slot(0, "a person", controlnet_openpose=_pose("Square/pose.png"))])[0]

    assert CODE_CONTROLNET_GEOMETRY not in _codes(record)


@pytest.mark.parametrize(
    ("resize", "fragment"),
    [
        ("Resize and Fill", "fills only about 50% of the image height"),
        ("Crop and Resize", "only about 50% of its width stays in frame"),
        ("Just Resize", "about 2.0x taller"),
    ],
)
def test_each_resize_mode_says_what_it_does_to_the_figure(
    tmp_path: Path, resize: str, fragment: str
) -> None:
    harness = Harness(tmp_path)
    make_library(tmp_path / "webui", {"Wide/pose.png": png_bytes(256, 128)})
    raw = _units(("openpose", "Wide/pose.png"), resize=resize)

    record = harness.build([_slot(0, "a person", controlnet_units=raw)])[0]

    assert fragment in _only(record, CODE_CONTROLNET_GEOMETRY).why


def test_every_unit_is_checked_and_the_warning_is_not_a_block(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    make_library(
        tmp_path / "webui",
        {"Wide/pose.png": png_bytes(256, 128), "Square/depth.png": png_bytes(64, 64)},
    )
    raw = _units(("openpose", "Wide/pose.png"), ("depth", "Square/depth.png"))

    records = harness.build([_slot(0, "a person", controlnet_units=raw)])

    assert len(records) == 1  # the build succeeded: a geometry finding never refuses a job
    geometry = [
        item for item in pending_warnings(records[0]) if item.code == CODE_CONTROLNET_GEOMETRY
    ]
    assert [item.subject for item in geometry] == ["Wide/pose.png@512x512"]
    assert geometry[0].title.startswith("Pose map 'Wide/pose.png'")


def test_a_pose_on_some_slots_says_which_slots_of_how_many(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    slots = [
        _slot(0, "one", controlnet_openpose=_pose("Standing/relaxed.png")),
        _slot(1, "two"),
        _slot(2, "three", controlnet_openpose=_pose("Walking/forward.png")),
        _slot(3, "four", controlnet_openpose={**_pose("Sitting/seated.png"), "enabled": False}),
        _slot(4, "five"),
    ]

    record = harness.build(slots, rows=[0])[0]

    warning = _only(record, CODE_CONTROLNET_PARTIAL_SLOTS)
    assert (
        warning.title == "ControlNet applies to slot(s) 1, 3 of 5."
    )  # the disabled slot 4 does not count


def test_consecutive_slots_are_shown_as_a_range(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    pose = _pose("Standing/relaxed.png")
    slots = [_slot(index, f"s{index}", controlnet_openpose=pose) for index in range(3)] + [
        _slot(3, "plain")
    ]

    record = harness.build(slots, rows=[0])[0]

    assert (
        _only(record, CODE_CONTROLNET_PARTIAL_SLOTS).title
        == "ControlNet applies to slot(s) 1-3 of 4."
    )


def test_a_pose_on_every_slot_or_a_single_slot_pack_adds_no_partial_warning(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    everywhere = [
        _slot(index, f"s{index}", controlnet_openpose=_pose("Standing/relaxed.png"))
        for index in range(2)
    ]
    assert CODE_CONTROLNET_PARTIAL_SLOTS not in _codes(harness.build(everywhere, rows=[0])[0])

    alone = [_slot(0, "only", controlnet_openpose=_pose("Standing/relaxed.png"))]
    assert CODE_CONTROLNET_PARTIAL_SLOTS not in _codes(harness.build(alone)[0])


def test_ordered_units_count_as_a_pose_on_their_slot(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    raw = _units(("openpose", "Standing/relaxed.png"))

    record = harness.build([_slot(0, "a", controlnet_units=raw), _slot(1, "b")], rows=[0])[0]

    assert (
        _only(record, CODE_CONTROLNET_PARTIAL_SLOTS).title
        == "ControlNet applies to slot(s) 1 of 2."
    )


def test_a_job_on_a_slot_without_conditioning_carries_no_warning(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    slots = [
        _slot(0, "posed", controlnet_openpose=_pose("Standing/relaxed.png")),
        _slot(1, "plain"),
    ]

    plain = harness.build(slots, rows=[1])[0]

    assert pending_warnings(plain) == ()
