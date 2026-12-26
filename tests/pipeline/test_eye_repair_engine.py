"""EYE-REPAIR-PASS: which engine a job with the eye repair gets, and the plain refusals before it is queued."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.controller.eye_repair_job import EyeRepairRefused, prepare_eye_repair
from src.controller.review_batch_service import AdetailerPasses
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_MODEL_NAME
from src.image_backends.operation_compatibility import OperationNotSupportedError
from src.pipeline import eye_repair, image_engine_choice
from src.pipeline.image_admission import eye_repair_refusal
from src.pipeline.image_engine_choice import ENGINE_CHOICE_KEY
from src.pipeline.njr_compiler import with_automatic_engine
from tests.pipeline.test_followup_engine import picture, review  # noqa: F401
from tests.pipeline.test_image_engine_choice import (  # noqa: F401
    FORGE,
    MODEL,
    engine,
    job,
    settings,
)

ON = {eye_repair.KEY: True, "enable_face_pass": False}


def _job(**section: Any) -> Any:
    from tests.helpers.njr_factory import make_stage_config

    return job(
        stage_chain=[
            make_stage_config(model=MODEL),
            make_stage_config(stage_type="adetailer", model=MODEL, extra=section),
        ]
    )


@pytest.fixture
def comfy_takes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(image_engine_choice, "_comfy_refusal", lambda record: None)


def test_automatic_takes_comfyui_for_the_eye_repair_and_says_why(
    settings: dict,  # noqa: F811
    comfy_takes_it: None,
) -> None:
    made = with_automatic_engine(_job(**ON))
    assert engine(made) == "comfyui"
    assert made.provenance.metadata[ENGINE_CHOICE_KEY]["reason"] == (
        "ComfyUI, because Repair eyes runs only there."
    )
    assert engine(with_automatic_engine(_job(enable_face_pass=True))) == "forge_webui"


def test_automatic_refuses_instead_of_sending_it_to_forge(
    settings: dict,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(image_engine_choice, "_comfy_refusal", lambda record: "no such file")
    with pytest.raises(
        OperationNotSupportedError, match="Repair eyes runs only on ComfyUI.*no such"
    ):
        with_automatic_engine(_job(**ON))


@pytest.mark.parametrize("made_on", [None, FORGE, {"image": {"backend_id": "comfyui"}}])
@pytest.mark.parametrize("default", ["automatic", "comfyui", "webui"])
def test_the_eyes_of_an_existing_picture(
    settings: dict,  # noqa: F811
    picture: Any,  # noqa: F811
    made_on: dict | None,
    default: str,
) -> None:
    """ComfyUI, except where Settings fix Forge and the picture was made there: then the reason is told."""

    settings["image_backend_default"] = default
    config = {"backend_options": made_on} if made_on else {}
    baseline = {"model": MODEL, "prompt": "a cat", "config": config}
    controller = SimpleNamespace(extract_reprocess_baseline=lambda _path: baseline)
    if default == "webui" and made_on != {"image": {"backend_id": "comfyui"}}:
        with pytest.raises(EyeRepairRefused, match="runs only on ComfyUI"):
            prepare_eye_repair(controller, picture, {})
        return
    (made,) = prepare_eye_repair(controller, picture, {}, strength=0.35, prompt="green").jobs
    assert engine(made) == "comfyui" and list(made.stage_chain_labels) == ["adetailer"]
    section = eye_repair.record_section(made)
    assert eye_repair.runs_alone(section)
    args = eye_repair.eye_arguments(section)
    assert (args["ad_denoising_strength"], args["ad_prompt"]) == (0.35, "green")
    assert args["ad_negative_prompt"] == eye_repair.DEFAULT_NEGATIVE


def test_another_family_is_refused_by_name_whatever_the_engine(
    settings: dict,  # noqa: F811
    picture: Any,  # noqa: F811
) -> None:
    baseline = {"model": KLEIN_COMFY_MODEL_NAME, "prompt": "a cat", "config": {}}
    controller = SimpleNamespace(extract_reprocess_baseline=lambda _path: baseline)
    with pytest.raises(EyeRepairRefused, match=eye_repair.NOT_SDXL):
        prepare_eye_repair(controller, picture, {})


def test_a_forge_job_is_refused_at_the_queue(settings: dict) -> None:  # noqa: F811
    assert eye_repair_refusal(_job(**ON)) == f"{eye_repair.NOT_COMFY}."
    assert eye_repair_refusal(_job(enable_face_pass=True)) == ""


def test_a_fix_of_the_face_does_not_repair_the_eyes_of_a_picture_that_had_it_on() -> None:
    recorded = {eye_repair.KEY: True, "adetailer_model": "face_yolov8n.pt"}
    face = AdetailerPasses(face=("face_yolov8n.pt",))
    assert face.apply(recorded, {})[eye_repair.KEY] is False
    assert eye_repair.KEY not in face.apply({}, {})
    assert eye_repair.runs_alone(AdetailerPasses(eyes=True).apply({"enable_face_pass": True}, {}))
