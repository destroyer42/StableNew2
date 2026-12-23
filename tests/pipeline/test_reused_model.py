"""Settings used again: the PC and the phone start from one model name, the one that was chosen."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control.item_settings import image_settings
from src.app.phone_control.recipes import _picture
from src.pipeline.reprocess_config import extract_reprocess_baseline
from src.review.workspace_io import load_image_context
from src.utils.image_metadata import extract_embedded_metadata, resolve_model_vae_fields
from tests.image_backends.test_comfy_klein_profile import (
    FakeComfyClient,
    Pipeline,
    make_backend,
    object_info,
    request,
    system_stats,
)

FORGE = "flux-2-klein-4b-fp8.safetensors"
COMFY = "flux-2-klein-4b-fp8-comfy.safetensors"
AUTOMATIC = {
    "image_engine_choice": {
        "mode": "automatic",
        "engine": "comfyui",
        "reason": "x",
        "model": {"chosen": FORGE, "runs": COMFY},
    }
}
ON_FORGE = {"image_engine_choice": {"mode": "automatic", "engine": "forge_webui", "reason": "x"}}


def comfy_picture(tmp_path: Path, provenance: dict[str, Any]) -> Path:
    client = FakeComfyClient(info=object_info(), stats=system_stats(), image_size=(1024, 1024))
    backend, _manager = make_backend(tmp_path, client)
    made = backend.execute(
        Pipeline(), request(tmp_path, context_metadata={"provenance": provenance})
    )
    assert made is not None and made.primary_path
    return Path(made.primary_path)


def recorded(path: Path) -> dict[str, Any]:
    return dict(extract_embedded_metadata(path).payload or {})


@pytest.mark.parametrize(
    ("provenance", "expected"),
    [(AUTOMATIC, FORGE), ({}, COMFY)],
    ids=["automatic", "picked by hand or an old record"],
)
def test_a_comfyui_picture_gives_the_pc_and_the_phone_the_same_model(
    tmp_path: Path, provenance: dict[str, Any], expected: str
) -> None:
    path = comfy_picture(tmp_path, provenance)
    baseline = extract_reprocess_baseline(path, parent_model=lambda job_id: "")
    host = SimpleNamespace(gateway_recorded=recorded)
    phone_recipe = _picture(SimpleNamespace(host=host), path, "another_model")  # type: ignore[arg-type]
    assert baseline["model"] == phone_recipe[1] == expected
    assert load_image_context(path).model == expected
    # What actually ran stays recorded as it was.
    assert resolve_model_vae_fields(recorded(path))[0] == COMFY


@pytest.mark.parametrize(
    ("model", "metadata", "expected"),
    [
        (COMFY, AUTOMATIC, FORGE),
        (COMFY, {}, COMFY),
        (COMFY, {"image_engine_choice": {"model": "unreadable"}}, COMFY),
        (FORGE, ON_FORGE, FORGE),
        (FORGE, {}, FORGE),
    ],
)
def test_the_phone_shows_the_model_to_use_again(
    model: str, metadata: dict[str, Any], expected: str
) -> None:
    job = {
        "stages": [{"stage_type": "txt2img", "enabled": True, "model": model}],
        "workload": {"config": {}, "positive_prompt": "a lantern"},
        "provenance": {"metadata": metadata},
    }
    assert image_settings(job)["model"] == expected.removesuffix(".safetensors")
