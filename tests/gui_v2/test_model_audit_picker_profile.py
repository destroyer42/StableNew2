"""MODEL-AUDIT: Ideogram 4 (latest profile) and Qwen-Image 20B (latest profile) in the model picker, and the profile a job freezes.

Offline and CPU only. Chain under test, per engine: the desktop Base Generation model list offers the entry -> the model
policy for that selection says which sizes, steps and negative prompt it takes -> the canonical job builder freezes the
profile id and version -> (Ideogram) the request the runner would send. The runner/payload tests of each profile live in
``test_diffusers_ideogram4_sizes_lim_ideo.py`` and ``test_comfy_image_backend_comfy100.py``; this file ties them to the
picker.
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path

import pytest

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.gui.base_generation_panel_v2 import BaseGenerationPanelV2
from src.gui_v2.model_policy_projection import project_model_controls
from src.image_backends import comfy_image_readiness as comfy_readiness
from src.image_backends import comfy_qwen_image_profile as qwen
from src.image_backends import model_backend_routing as routing
from src.image_backends.comfy_image_readiness import ComfyInstallationStatus
from src.image_backends.diffusers_ideogram4_profile import (
    IDEOGRAM4_PROFILE_LATEST,
    IDEOGRAM4_PROFILE_V1,
    IDEOGRAM4_PROFILE_V2,
)
from src.image_backends.diffusers_readiness import InstallationStatus
from src.image_backends.model_policy import (
    CONTROL_GEOMETRY,
    CONTROL_STEPS,
    ControlMode,
    Support,
    resolve_model_policy,
)
from src.pipeline.job_builder_v2 import JobBuilderV2
from tests.image_backends import test_comfy_image_backend_comfy100 as comfy100
from tests.image_backends import test_diffusers_ideogram4_sizes_lim_ideo as ideo_sizes

SDXL = "sdxl_a.safetensors"
IDEOGRAM = IDEOGRAM4_PROFILE_LATEST
QWEN = (
    qwen.QWEN_IMAGE_20B_FP8_PROFILE_V1
)  # the profile the picker offers; fresh work freezes the latest version
QWEN_LATEST = qwen.LATEST_QWEN_IMAGE_20B_FP8_PROFILE
#: How the WebUI checkpoint folder lists the user's own 20B file (the real file on this machine).
FOLDER_QWEN = "qwenImage_qwenImageFp8E4m3fn.safetensors"


@pytest.fixture
def installed(monkeypatch: pytest.MonkeyPatch) -> None:
    import src.image_backends.diffusers_readiness as diffusers_readiness

    monkeypatch.setattr(
        diffusers_readiness,
        "check_installation",
        lambda *a, **k: InstallationStatus(True, (), None),
    )
    monkeypatch.setattr(comfy_readiness, "comfy_model_folders", lambda *a, **k: {})
    monkeypatch.setattr(
        comfy_readiness, "check_installation", lambda *a, **k: ComfyInstallationStatus(True, ())
    )
    monkeypatch.setattr(
        qwen, "_structural_lookup", lambda name: name in {QWEN.model_name, FOLDER_QWEN}
    )


def _picker(tk_root: tk.Tk) -> BaseGenerationPanelV2:
    return BaseGenerationPanelV2(tk_root, models=[SDXL], samplers=["Euler"], include_vae=True)


def _resolved_20b(_name: str) -> CompatibilityProfile:
    """What the registry records for a 20B file in the WebUI checkpoint folder (the picker's own lookup)."""

    return CompatibilityProfile(
        CompatibilityStatus.RESOLVED, ModelFamily.QWEN_IMAGE, (), "qwen_image_20b_fp8"
    )


# -- 1. the picker lists each engine ------------------------------------------------------------------------------


@pytest.mark.usefixtures("installed")
def test_desktop_model_list_offers_ideogram_4_and_qwen_20b_beside_the_checkpoints(
    tk_root: tk.Tk,
) -> None:
    panel = _picker(tk_root)
    try:
        values = panel._build_model_values()
        assert SDXL in values
        assert IDEOGRAM.display_name in values and QWEN.display_name in values
        assert panel._model_name_map[IDEOGRAM.display_name] == IDEOGRAM.model_name
        assert panel._model_name_map[QWEN.display_name] == QWEN.model_name
    finally:
        panel.destroy()


def test_the_picker_offers_the_same_entry_for_every_profile_version() -> None:
    """The entry is the model, not a version: v1 and v2 share the display name and the model identity."""

    assert IDEOGRAM4_PROFILE_V1.display_name == IDEOGRAM4_PROFILE_V2.display_name
    assert IDEOGRAM4_PROFILE_V1.model_name == IDEOGRAM4_PROFILE_V2.model_name
    assert (
        qwen.QWEN_IMAGE_20B_FP8_PROFILE_V1.display_name
        == qwen.QWEN_IMAGE_20B_FP8_PROFILE_V2.display_name
    )


# -- 2. selecting shows its options -------------------------------------------------------------------------------


def test_selecting_ideogram_shows_the_latest_sizes_three_step_presets_and_no_negative_prompt() -> (
    None
):
    policy = resolve_model_policy(IDEOGRAM.model_name)
    assert policy.profile_ref == {"id": IDEOGRAM.profile_id, "version": 5}
    assert policy.required_backend == "diffusers"
    projection = project_model_controls(policy, "forge_webui", model_name=IDEOGRAM.model_name)
    sizes = [(w, h) for _label, w, h in projection.presets]
    assert sizes[0] == (1024, 1024)
    assert {(1216, 832), (832, 1216), (1344, 768), (768, 1344)} <= set(sizes)
    assert set(sizes) == set(IDEOGRAM4_PROFILE_V2.geometries)
    assert projection.blocking == ""
    steps = policy.control(CONTROL_STEPS)
    assert steps.mode is ControlMode.CONFIGURABLE and sorted(steps.allowed) == [12, 20, 48]
    assert policy.feature("negative_prompt").support is Support.UNSUPPORTED


def test_selecting_qwen_20b_shows_the_card_sizes_a_step_range_and_a_negative_prompt() -> None:
    policy = resolve_model_policy(FOLDER_QWEN, family_lookup=_resolved_20b)
    assert policy.profile_ref == QWEN_LATEST.reference() and QWEN_LATEST.version == 6
    assert policy.required_backend == "comfyui"
    projection = project_model_controls(policy, "forge_webui", model_name=FOLDER_QWEN)
    sizes = [(w, h) for _label, w, h in projection.presets]
    assert sizes[:5] == [(1328, 1328), (1664, 928), (928, 1664), (1584, 1056), (1056, 1584)]
    # v3 (owner 2026-12-05): the card's 4:3 sizes rounded to multiples of 16, offered after the card's five. The
    # card's own 1472x1140 and 1140x1472 are still not offered (1140 is not a multiple of 16).
    assert sizes[5:7] == [(1472, 1136), (1136, 1472)]
    assert (1472, 1140) not in sizes and (1140, 1472) not in sizes
    assert set(sizes) == set(QWEN_LATEST.geometries)
    assert policy.control(CONTROL_STEPS).mode is ControlMode.CONFIGURABLE
    assert "8, or 10 to 50 steps (default 8)" in policy.note
    assert policy.control(CONTROL_GEOMETRY).offered[0] == (1328, 1328)
    assert policy.feature("negative_prompt").support is Support.SUPPORTED


# -- 3. a job built from the selection freezes the right profile --------------------------------------------------


@pytest.mark.parametrize(
    ("width", "height"), [(1024, 1024), (1216, 832), (832, 1216), (1344, 768), (768, 1344)]
)
def test_an_ideogram_selection_freezes_the_latest_profile_on_the_diffusers_backend(
    width: int, height: int
) -> None:
    config = ideo_sizes.config(model=IDEOGRAM.model_name, width=width, height=height, steps=12)
    record = JobBuilderV2(time_fn=lambda: 1, id_fn=lambda: "audit-ideo").build_jobs(
        base_config=config
    )[0]
    assert record.backend_options["image"] == {
        "backend_id": "diffusers",
        "model_profile": {"id": IDEOGRAM.profile_id, "version": 5},
    }
    assert (record.width, record.height, record.steps) == (width, height, 12)


@pytest.mark.parametrize(("width", "height"), [(1344, 768), (768, 1344)])
def test_the_request_the_runner_sends_for_a_picked_ideogram_job_is_the_latest_profile(
    tmp_path: Path, width: int, height: int
) -> None:
    config = ideo_sizes.config(model=IDEOGRAM.model_name, width=width, height=height, steps=12)
    record = JobBuilderV2(time_fn=lambda: 1, id_fn=lambda: "audit-ideo").build_jobs(
        base_config=config
    )[0]
    runner = ideo_sizes._CapturingRunner()
    request = ideo_sizes.base.request(
        tmp_path,
        stage_config={
            "model": record.base_model,
            "steps": record.steps,
            "width": width,
            "height": height,
        },
        width=record.width,
        height=record.height,
        steps=record.steps,
        image_count=1,
        backend_options=record.backend_options,
    )
    result = ideo_sizes.base.backend(tmp_path, runner).execute(ideo_sizes.base.Pipeline(), request)
    (sent,) = runner.requests
    assert (sent["width"], sent["height"], sent["steps"]) == (width, height, 12)
    assert result.raw_result["model_profile"] == {"id": IDEOGRAM.profile_id, "version": 5}


@pytest.mark.usefixtures("installed")
@pytest.mark.parametrize(
    ("width", "height"), [(1328, 1328), (1664, 928), (1056, 1584), (1472, 1136), (1136, 1472)]
)
def test_a_qwen_20b_selection_freezes_the_latest_profile_with_its_size_and_steps(
    width: int, height: int
) -> None:
    config = {
        "model": FOLDER_QWEN,
        "prompt": "A ceramic teapot.",
        "negative_prompt": "blurry",
        "seed": 5,
        "width": width,
        "height": height,
        "steps": 32,
    }
    record = JobBuilderV2(time_fn=lambda: 1, id_fn=lambda: "audit-qwen").build_jobs(
        base_config=config
    )[0]
    assert record.backend_options["image"] == {
        "backend_id": "comfyui",
        "model_profile": {"id": QWEN.profile_id, "version": 6},
    }
    assert (record.width, record.height, record.steps) == (width, height, 32)
    assert record.negative_prompt == "blurry"


@pytest.mark.usefixtures("installed")
@pytest.mark.parametrize(("width", "height"), [(1472, 1140), (1140, 1472)])
def test_qwen_20b_refuses_the_cards_4_3_sizes_its_picker_does_not_offer(
    width: int, height: int
) -> None:
    config = {"model": FOLDER_QWEN, "prompt": "x", "seed": 1, "width": width, "height": height}
    with pytest.raises(qwen.QwenImageProfileError):
        JobBuilderV2(time_fn=lambda: 1, id_fn=lambda: "audit-qwen").build_jobs(base_config=config)


@pytest.mark.usefixtures("installed")
@pytest.mark.parametrize("steps", [9, 51])
def test_qwen_20b_resets_a_step_count_outside_10_to_50_to_the_default(steps: int) -> None:
    config = {
        "model": FOLDER_QWEN,
        "prompt": "x",
        "seed": 1,
        "width": 1328,
        "height": 1328,
        "steps": steps,
    }
    record = JobBuilderV2(time_fn=lambda: 1, id_fn=lambda: "audit-qwen").build_jobs(
        base_config=config
    )[0]
    assert (record.steps, record.cfg_scale) == (8, 1.0)


@pytest.mark.usefixtures("isolated_cwd")
@pytest.mark.parametrize(("width", "height"), [(1664, 928), (928, 1664), (1472, 1136)])
def test_the_graph_the_runner_sends_for_a_picked_qwen_20b_job_is_the_latest_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, width: int, height: int
) -> None:
    checkpoint, config, runner, client, _manager = comfy100._structural_qwen_runner(
        tmp_path, monkeypatch, config_extra={"width": width, "height": height, "steps": 24}
    )
    record = JobBuilderV2().build_jobs(base_config=config)[0]
    assert record.backend_options["image"]["model_profile"] == QWEN_LATEST.reference()
    result = runner.run_njr(record)
    assert result.success, result.error
    payload = client.payloads[0]
    assert payload["extra_data"]["version"] == "1.5.0"
    assert payload["prompt"]["6"]["inputs"]["width"] == width
    assert payload["prompt"]["7"]["inputs"]["steps"] == 24


def test_routing_names_the_backend_for_each_picked_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qwen, "_structural_lookup", lambda name: name == FOLDER_QWEN)
    assert routing.required_backend_for_model(IDEOGRAM.model_name) == "diffusers"
    assert routing.required_backend_for_model(FOLDER_QWEN) == "comfyui"
    assert routing.required_backend_for_model(SDXL) is None
