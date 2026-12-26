"""REWORK-LORA-WORDS: a face-pass re-work of a Z-Image picture whose words carry a pinned LoRA.

The re-work copied the picture's words, tag included, into the face pass's own words, which Z-Image refuses, so both
engines refused it. Such a re-work now gives the pass no words of its own and it runs on the job's. Hermetic: records
come from the real re-work compile, admission and the backend checks are the real ones.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from src.image_backends import comfy_zimage_graphs
from src.image_backends.forge_webui_backend import ForgeWebUIImageBackend
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V8
from src.pipeline.image_admission import require_image_admission
from src.pipeline.reprocess_builder import ReprocessJobBuilder, ReprocessSourceItem
from tests.image_backends.test_comfy_zimage_rework import P
from tests.pipeline.test_zimage_adetailer_v2 import OWNERS, _dispatched

FORGE = ZIMAGE_PROFILE_V8
TAG = f"<lora:{FORGE.loras[0].logical_name}:0.8>"
WORDS = f"a woman at a window {TAG}"
CHAINS = [("adetailer",), ("img2img", "adetailer")]
ENGINES = [("forge_webui", FORGE.transformer.filename), ("comfyui", P.model_name)]


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(comfy_zimage_graphs, "require_zimage_comfy_files", lambda profile: None)
    monkeypatch.setattr(
        "src.image_backends.comfy_face_pass.require_detector_files", lambda settings: None
    )


def compiled(tmp_path: Path, model: str, stages: tuple[str, ...], words: str):
    picture = tmp_path / "source.png"
    Image.new("RGB", (768, 1024)).save(picture)
    block = {"width": 768, "height": 1024, "denoising_strength": 0.55}
    config = {"model": model, "img2img": block, "adetailer": dict(OWNERS)}
    item = ReprocessSourceItem(
        input_image_path=str(picture), prompt=words, model=model, config=config
    )
    plan = ReprocessJobBuilder().build_grouped_reprocess_jobs(
        items=[item], stages=list(stages), output_dir=str(tmp_path)
    )
    (job,) = plan.jobs
    return job


@pytest.mark.parametrize("stages", CHAINS, ids=["face pass", "img2img+face pass"])
@pytest.mark.parametrize("engine,model", ENGINES, ids=["forge", "comfyui"])
def test_the_rework_is_admitted_and_its_face_pass_runs_on_the_pictures_words(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    engine: str,
    model: str,
    stages: tuple[str, ...],
) -> None:
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: engine
    )
    job = compiled(tmp_path, model, stages, WORDS)
    assert job.backend_options["image"]["backend_id"] == engine
    require_image_admission(job)
    request = _dispatched(job, "adetailer") if engine == "forge_webui" else None
    if request is not None:
        ForgeWebUIImageBackend()._validate_request(request)
    face = job.stage_chain[-1].to_dict()["extra"]
    assert "adetailer_prompt" not in face and "ad_prompt" not in face
    assert job.positive_prompt == WORDS


def test_words_without_a_lora_are_still_copied_to_the_face_pass(tmp_path: Path) -> None:
    job = compiled(tmp_path, FORGE.transformer.filename, ("adetailer",), "a woman")
    assert job.stage_chain[-1].to_dict()["extra"]["adetailer_prompt"] == "a woman"


def test_another_model_keeps_the_lora_in_the_face_words(tmp_path: Path) -> None:
    job = compiled(tmp_path, "juggernautXL.safetensors", ("adetailer",), WORDS)
    assert job.stage_chain[-1].to_dict()["extra"]["adetailer_prompt"] == WORDS
