"""MATRIX-M4: ``loras``, ``seedvr2`` and ``smooth`` compile to the NJR the PC Video Workflow form builds.

The PC side goes through the real controller and builder with a fake JobService; no ComfyUI, no weights, no registry
scan.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.app.batch_inbox import BatchRejected
from src.app.batch_inbox import schema as s
from src.app.batch_inbox.planning import VideoWorkflowPlanner, plan_batch
from src.assets.wan_helper_lora_pins import WAN_HELPER_LORAS
from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.controller.video_workflow_controller import VideoWorkflowController
from src.video import seedvr2_upscale, wan_helper_loras
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from tests.app.batch_inbox.test_validator import parse

A14B = ("wan22_i2v_a14b_4step_full_picture_v1", "1.0.0")
TI2V = ("wan22_ti2v_5b_i2v_v1", "1.3.0")
LTX = ("ltx25_distilled_i2v_v1", "1.3.0")
HELPER, OTHER_HELPER = (item.helper_id for item in WAN_HELPER_LORAS[:2])
NO_FRAMES = ("wan22_ti2v_5b_i2v_v1", "1.0.0")


@pytest.fixture(autouse=True)
def _installed_and_offline(monkeypatch):
    """Passes look installed and RIFE is absent: the host's ComfyUI is never read."""

    builder = "src.video.video_workflow_njr_builder."
    monkeypatch.setattr(builder + "configured_upscale_issues", lambda: ())
    monkeypatch.setattr(builder + "configured_pass_issues", lambda finishing_pass: ())
    monkeypatch.delenv("STABLENEW_RIFE_EXE", raising=False)
    monkeypatch.setenv("PATH", "")


def _picture(inbox: Any) -> Path:
    path = inbox.root / "picture.png"
    Image.new("RGB", (48, 80), (10, 40, 90)).save(path)
    return path


def _intent(inbox: Any, workflow: tuple[str, str], fields: dict[str, Any]) -> Any:
    video = inbox.video(
        workflow=workflow[0], version=workflow[1], fields=fields, sources=[str(_picture(inbox))]
    )
    return parse(inbox, inbox.batch(intents=[video]))


def _planner(tmp_path: Path) -> VideoWorkflowPlanner:
    builder = VideoWorkflowNjrBuilder(
        workflow_registry=DefaultWorkflowRegistryPort(),
        output_dir_provider=lambda: str(tmp_path / "output"),
    )
    return VideoWorkflowPlanner(builder)


def _from_inbox(inbox: Any, tmp_path: Path, workflow, fields) -> Any:
    batch = _intent(inbox, workflow, fields)
    (record,) = _planner(tmp_path).plan(batch, 0, batch.intents[0])
    return record


def _from_pc_form(inbox: Any, tmp_path: Path, workflow, extra: dict[str, Any]) -> Any:
    queued: list[Any] = []

    def submit_njrs(njrs, policy):
        queued.extend(njrs)
        return [njr.job_id for njr in njrs]

    app = SimpleNamespace(
        job_service=SimpleNamespace(submit_njrs=submit_njrs),
        output_dir=str(tmp_path / "output"),
        sync_queue_state_after_direct_submission=lambda: None,
    )
    form = {
        "workflow_id": workflow[0],
        "workflow_version": workflow[1],
        "prompt": "slow turn",
        "seed": 7,
        "experimental_opt_in": True,
        **extra,
    }
    VideoWorkflowController(app_controller=app).submit_video_workflow_job(
        source_image_path=_picture(inbox), form_data=form
    )
    return queued[0]


def _built(record: Any) -> tuple[Any, Any]:
    """What the runner executes: the video stage (workflow, controls, finishing, LoRAs) and the job's config."""

    stage = next(item for item in record.stage_chain if item.stage_type == "video_workflow")
    return stage.to_dict(), dict(record.config)


BASE = {"prompt": "slow turn", "seed": 7}


@pytest.mark.parametrize(
    ("workflow", "fields", "pc_extra", "frozen_key"),
    [
        pytest.param(
            A14B,
            {"loras": [{"helper": HELPER, "high": 0.8}]},
            {"helper_loras": [{"helper": HELPER, "high": 0.8}]},
            "helper_loras",
            id="helper-loras",
        ),
        pytest.param(
            TI2V,
            {"seedvr2": {"factor": 2}},
            {"finishing": {"upscale": True, "upscale_method": "seedvr2"}},
            "finishing",
            id="seedvr2",
        ),
        pytest.param(
            TI2V,
            {"smooth": {"method": "rife", "factor": 4}},
            {"interpolation": {"enabled": True, "method": "rife", "multiplier": 4}},
            "interpolation",
            id="smooth-rife-4x",
        ),
        pytest.param(
            TI2V,
            {"smooth": {"method": "film", "factor": 2}},
            {"interpolation": {"enabled": True, "method": "film", "multiplier": 2}},
            "interpolation",
            id="smooth-film",
        ),
        pytest.param(
            TI2V,
            {"smooth": True},
            {"interpolation": {"enabled": True}},
            "interpolation",
            id="smooth-bool-as-before",
        ),
    ],
)
def test_the_field_compiles_to_the_njr_the_pc_form_builds(
    inbox, tmp_path, workflow, fields, pc_extra, frozen_key
) -> None:
    from_inbox = _built(_from_inbox(inbox, tmp_path, workflow, {**BASE, **fields}))
    from_pc = _built(_from_pc_form(inbox, tmp_path, workflow, pc_extra))

    assert frozen_key in from_inbox[0]["extra"], "the field reached the frozen job"
    assert from_inbox == from_pc


def test_smoothing_off_and_seedvr2_disabled_add_nothing(inbox, tmp_path) -> None:
    record = _from_inbox(
        inbox, tmp_path, TI2V, {**BASE, "smooth": False, "seedvr2": {"enabled": False}}
    )
    extra = _built(record)[0]["extra"]
    assert "interpolation" not in extra and "finishing" not in extra


@pytest.mark.parametrize(
    ("fields", "words"),
    [
        ({"loras": []}, "loras is empty"),
        ({"loras": [{"name": "a.safetensors"}]}, "unknown key 'name'"),
        ({"loras": [{"helper": HELPER}, {"helper": HELPER}]}, "twice"),
        ({"loras": [{"helper": "nope"}]}, "loras[0].helper must be one of"),
        ({"loras": [{"helper": HELPER, "high": 0.1}]}, "must be 0 (not used) or from"),
        ({"loras": [{"helper": HELPER, "strength": 1}]}, "unknown key 'strength'"),
        ({"seedvr2": {"factor": 3}}, "upscales 2x only"),
        ({"seedvr2": {"factor": 2, "method": "x"}}, "unknown key 'method'"),
        ({"smooth": {"factor": 3}}, "smooth.factor must be 2 or 4"),
        ({"smooth": {"method": "optical"}}, "smooth.method must be one of"),
        ({"smooth": {"speed": 2}}, "unknown key 'speed'"),
        ({"continue_from": {"job_id": "x", "frame": 1}}, "unknown key 'continue_from'"),
    ],
)
def test_the_file_is_refused_in_plain_words(inbox, fields, words) -> None:
    with pytest.raises(BatchRejected) as refused:
        _intent(inbox, TI2V, fields)
    assert words in refused.value.detail


def test_the_helpers_together_stay_under_the_cap(inbox) -> None:
    two = [{"helper": HELPER, "high": 1.0}, {"helper": OTHER_HELPER, "high": 1.0}]
    with pytest.raises(BatchRejected, match="add to more than 1.5"):
        _intent(inbox, A14B, {"loras": two})


@pytest.mark.parametrize(
    ("workflow", "fields", "words"),
    [
        (TI2V, {"loras": [{"helper": HELPER}]}, "does not take helper LoRAs"),
        (NO_FRAMES, {"seedvr2": {}}, "saves its frames"),
        (NO_FRAMES, {"smooth": {"method": "film"}}, "saves its frames"),
    ],
)
def test_a_workflow_that_cannot_do_it_refuses_the_batch(
    inbox, tmp_path, workflow, fields, words
) -> None:
    with pytest.raises(ValueError, match=words):
        _from_inbox(inbox, tmp_path, workflow, {**BASE, **fields})


def test_ltx25_is_still_refused_whatever_the_fields(inbox) -> None:
    with pytest.raises(BatchRejected, match="licence"):
        _intent(inbox, LTX, {**BASE, "seedvr2": {}})


def test_a_warning_the_field_raises_still_waits_for_the_owners_ok(inbox, tmp_path) -> None:
    batch = replace(_intent(inbox, TI2V, {**BASE, "seedvr2": {}}), accepted_warnings=())
    plan = plan_batch(batch, {"video_workflow": _planner(tmp_path)})
    assert plan.needs_ok == ("video_upscale_experimental",)


def test_the_inbox_limits_are_the_builders_own() -> None:
    assert s.MAX_HELPER_SLOTS == wan_helper_loras.MAX_HELPER_SLOTS
    assert (s.HELPER_STRENGTH_MIN, s.HELPER_STRENGTH_MAX, s.HELPER_COMBINED_MAX) == (
        wan_helper_loras.HELPER_STRENGTH_MIN,
        wan_helper_loras.HELPER_STRENGTH_MAX,
        wan_helper_loras.HELPER_COMBINED_MAX,
    )
    assert s.SEEDVR2_FACTOR == seedvr2_upscale.UPSCALE_SCALE
