"""COMFY-SDXL-IGNORED-SETTINGS: an SDXL job on ComfyUI never drops aesthetic or adaptive-refinement prompt work silently."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.image_backends.comfy_sdxl_profile import (
    SdxlComfyError,
    unapplied_settings,
    validate_sdxl_comfy_njr,
)
from src.pipeline import image_engine_choice as choice
from src.pipeline.image_engine_choice import BASE, ProvenFeature
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config
from tests.image_backends.test_comfy_sdxl_backend_381 import CKPT, SDXL_LOOKUP, request
from tests.image_backends.test_comfy_sdxl_prompt_steps import _forge_payload

COMFY = {"image": {"backend_id": "comfyui"}}
AESTHETIC = {"aesthetic": {"enabled": True, "mode": "prompt", "text": "painterly glow"}}
ADAPTIVE = {"adaptive_refinement": {"enabled": True, "mode": "full"}}


def _job(config: dict[str, Any] | None = None, intent: dict[str, Any] | None = None) -> Any:
    return make_pipeline_njr(
        base_model=CKPT,
        stage_chain=[make_stage_config(model=CKPT)],
        backend_options=COMFY,
        config=config or {},
        intent_config=intent or {},
        width=1024,
        height=1024,
    )


def _admit(job: Any) -> None:
    validate_sdxl_comfy_njr(job, family_lookup=SDXL_LOOKUP)


@pytest.mark.parametrize(
    ("config", "intent", "named"),
    [
        (AESTHETIC, {}, "aesthetic settings"),
        ({"txt2img": AESTHETIC}, {}, "aesthetic settings"),
        ({"aesthetic_enabled": True}, {}, "aesthetic settings"),
        ({}, ADAPTIVE, "adaptive refinement"),
        (ADAPTIVE, {}, "adaptive refinement"),
    ],
)
def test_a_switched_on_setting_is_refused_by_name_before_queueing(
    config: dict[str, Any], intent: dict[str, Any], named: str
) -> None:
    with pytest.raises(SdxlComfyError, match=named):
        _admit(_job(config, intent))


@pytest.mark.parametrize(
    ("config", "intent"),
    [
        ({"aesthetic": {"enabled": False, "text": "painterly glow"}}, {}),
        ({"aesthetic": None}, {}),
        ({}, {"adaptive_refinement": {"enabled": False, "mode": "full"}}),
        # these modes write no prompt patch
        ({}, {"adaptive_refinement": {"enabled": True, "mode": "observe"}}),
        ({}, {"adaptive_refinement": {"enabled": True, "mode": "adetailer"}}),
    ],
)
def test_a_setting_that_is_off_or_writes_no_prompt_changes_nothing(
    config: dict[str, Any], intent: dict[str, Any]
) -> None:
    job, untouched = _job(config, intent), _job(config, intent)

    assert unapplied_settings(job) == []
    assert validate_sdxl_comfy_njr(job, family_lookup=SDXL_LOOKUP) is None  # a refusal raises
    assert (job.config, job.intent_config) == (untouched.config, untouched.intent_config)


@pytest.mark.parametrize(("config", "intent"), [(AESTHETIC, {}), ({}, ADAPTIVE)])
def test_automatic_keeps_the_job_on_forge_even_when_these_features_are_listed(
    config: dict[str, Any], intent: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.image_backends import model_policy

    monkeypatch.setattr(
        model_policy.RegistryFamilyLookup, "__call__", lambda self, name: SDXL_LOOKUP(name)
    )
    listed = {
        ProvenFeature("sdxl", "txt2img", feature)
        for feature in (BASE, "aesthetic", "adaptive_refinement", "negative_prompt")
    }

    picked = choice.choose_image_engine(_job(config, intent), stamp=_stamp_comfy, proven=listed)

    assert picked is not None and picked.engine != "comfyui"
    assert "ComfyUI cannot take this job" in picked.reason
    assert ("aesthetic" if config else "adaptive refinement") in picked.reason


def _stamp_comfy(record: Any, picked: Any) -> Any:
    return _job(record.config, record.intent_config)


def test_the_forge_txt2img_request_carries_neither_setting_so_nothing_is_added_on_comfyui(
    tmp_path: Path,
) -> None:
    """Why the answer is a refusal and not a copy of Forge: its txt2img request adds no words for either."""

    patch = {"decision_bundle": {"prompt_patch": {"add_positive": ["sharp facial detail"]}}}
    job = request(
        tmp_path,
        prompt="a cat",
        negative_prompt="",
        execution_config={**AESTHETIC, "adaptive_refinement": {**ADAPTIVE, **patch}},
    )

    sent = _forge_payload(job, tmp_path)

    assert "painterly glow" not in sent["prompt"]
    assert "sharp facial detail" not in sent["prompt"]
