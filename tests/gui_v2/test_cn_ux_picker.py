"""CN-UX: the ControlNet picker flags map problems and says up front when the checkpoint cannot run ControlNet."""

from __future__ import annotations

import io
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from src.assets import AssetRegistry
from src.conditioning.controlnet import CONTRACT, UNIT_CONTRACT
from src.conditioning.openpose import new_declaration
from src.gui.widgets.controlnet_units_panel import ControlNetUnitsPanel
from src.gui.widgets.reference_map_browser import ADVISORY_MARK
from src.gui_v2.controlnet_guidance import target_notice
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V1
from src.image_backends.model_policy import resolve_model_policy
from src.image_backends.openpose_capability import (
    STATUS_UNVERIFIED,
    OpenPoseTarget,
    assess_openpose_target,
)
from src.utils.thread_registry import ThreadRegistry
from tests.conditioning.openpose_fixtures_210 import make_library

POSE_MODEL = "xinsir_openpose_sdxl"


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _skeleton(width: int, height: int) -> Image.Image:
    image = Image.new("RGB", (width, height), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    for index, colour in enumerate([(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]):
        x = width // 2 + index * 14
        draw.line([(x, height // 5), (x + 9, height // 2)], fill=colour, width=6)
    return image


def _unit(asset: str, **extra) -> dict:
    return {
        "contract": CONTRACT,
        "units": [
            {
                **new_declaration(asset, model=POSE_MODEL),
                "contract": UNIT_CONTRACT,
                "modality": "openpose",
                **extra,
            }
        ],
    }


# --- the up-front non-SDXL notice (pure) ------------------------------------------------------------------------------


def test_a_z_image_target_is_told_up_front_that_controlnet_is_sdxl_only() -> None:
    zimage = assess_openpose_target(
        resolve_model_policy(ZIMAGE_PROFILE_V1.transformer.filename), "forge_webui"
    )
    assert not zimage.executable  # (the premise: this checkpoint is refused by design)

    text = target_notice(zimage)

    assert text.startswith("ControlNet only runs on SDXL checkpoints on the Forge backend here")
    assert zimage.message in text and "Preview will refuse them" in text


def test_other_targets_get_no_notice() -> None:
    sdxl = SimpleNamespace(executable=True, status="supported", reason="supported", message="")
    unverified = OpenPoseTarget(STATUS_UNVERIFIED, "unverified_family", "not identified")

    assert target_notice(None) == ""
    assert target_notice(sdxl) == ""
    assert target_notice(unverified) == ""  # N1b: a warning with its own text, not a refusal


def test_a_non_forge_backend_is_also_told_up_front() -> None:
    target = OpenPoseTarget(
        "unsupported", "backend", "OpenPose conditioning runs only on the Forge WebUI backend."
    )

    assert "Forge WebUI backend" in target_notice(target)


# --- the widget ---------------------------------------------------------------------------------------------------------


def _immediate(work, done) -> None:
    try:
        result, error = work(), None
    except Exception as exc:  # noqa: BLE001
        result, error = None, exc
    done(result, error)


@pytest.fixture
def webui(tmp_path: Path) -> Path:
    root = tmp_path / "webui"
    landscape = _png(_skeleton(252, 126))
    make_library(
        root,
        {
            "Arm_756x1024.png": landscape,
            "Arm_768x1024.png": landscape,  # byte-identical twin with a name that is not its size
            "Fine/standing.png": _png(_skeleton(192, 256)),
            "Normal/normal_map.png": _png(Image.new("RGB", (192, 256), (128, 128, 255))),
        },
    )
    return root


@pytest.fixture
def panel(tk_root, webui, tmp_path, monkeypatch):
    monkeypatch.setattr(ThreadRegistry, "spawn", lambda self, **kwargs: kwargs["target"]())
    registry = lambda: AssetRegistry(webui, cache_path=tmp_path / "cache" / "registry.json")  # noqa: E731
    widget = ControlNetUnitsPanel(
        tk_root,
        registry_factory=registry,
        runner=_immediate,
        confirm=lambda _t, _m: True,
        lazy=False,
    )
    widget.pack()
    yield widget
    widget.destroy()


def _refresh(panel, tk_root) -> None:
    panel.refresh_library()
    deadline = time.monotonic() + 10
    while not panel._loaded and time.monotonic() < deadline:
        tk_root.update()
        time.sleep(0.01)
    assert panel._loaded


@pytest.mark.gui
def test_the_list_marks_files_that_need_a_look_and_the_picked_one_says_why(panel, tk_root) -> None:
    panel.set_declaration(_unit("Arm_768x1024.png"))
    _refresh(panel, tk_root)

    shown = list(panel.browser.listbox.get(0, "end"))
    assert shown == [
        "Arm_756x1024.png" + ADVISORY_MARK,
        "Arm_768x1024.png" + ADVISORY_MARK,
        "Fine/standing.png",
        "Normal/normal_map.png" + ADVISORY_MARK,
    ]
    texts = panel.browser.advisory_var.get()
    assert "The name says 768x1024 but the image is 252x126." in texts
    assert "Byte-identical to Arm_756x1024.png." in texts
    assert "Check: " in texts


@pytest.mark.gui
def test_the_shape_finding_appears_once_the_job_size_is_known_and_follows_it(
    panel, tk_root
) -> None:
    panel.set_declaration(_unit("Fine/standing.png"))
    _refresh(panel, tk_root)
    assert panel.browser.advisory_var.get() == ""

    panel.set_target_size((1024, 1024))  # a 3:4 canvas in a square job
    assert (
        "Resize and Fill fits the whole 192x256 pose canvas inside 1024x1024"
        in panel.browser.advisory_var.get()
    )

    panel.set_target_size((768, 1024))  # same shape: nothing to say
    assert panel.browser.advisory_var.get() == ""

    panel.set_target_size(None)
    assert panel.browser.advisory_var.get() == ""


@pytest.mark.gui
def test_a_non_skeleton_is_flagged_for_a_pose_unit_but_not_for_a_depth_unit(panel, tk_root) -> None:
    panel.set_declaration(_unit("Normal/normal_map.png"))
    _refresh(panel, tk_root)
    assert "does not look like an OpenPose skeleton" in panel.browser.advisory_var.get()

    panel.set_declaration(_unit("Normal/normal_map.png", modality="depth"))
    assert panel.browser.advisory_var.get() == ""


@pytest.mark.gui
def test_warnings_never_edit_or_block_the_declaration(panel, tk_root) -> None:
    raw = _unit("Arm_768x1024.png")
    changes: list[int] = []
    panel._callback = lambda: changes.append(1)
    panel.set_declaration(raw)
    _refresh(panel, tk_root)
    panel.set_target_size((768, 1024))

    assert panel.get_declaration() == raw and changes == []


@pytest.mark.gui
def test_the_non_sdxl_notice_shows_before_any_unit_exists_and_clears_for_sdxl(panel) -> None:
    zimage = assess_openpose_target(
        resolve_model_policy(ZIMAGE_PROFILE_V1.transformer.filename), "forge_webui"
    )
    assert panel.target_notice_var.get() == ""

    panel.set_target(zimage)
    assert "only runs on SDXL checkpoints" in panel.target_notice_var.get()
    assert panel.target_notice_label.winfo_manager() == "grid"

    panel.set_target(
        SimpleNamespace(executable=True, status="supported", reason="supported", message="")
    )
    assert panel.target_notice_var.get() == ""
    assert panel.target_notice_label.winfo_manager() == ""
