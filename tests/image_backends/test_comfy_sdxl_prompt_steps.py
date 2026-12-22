"""PROMPT-OPTIMIZER-COMFY: an SDXL txt2img job on ComfyUI runs with the prompt the Forge path would send."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from src.image_backends import image_backend_types as backend_types
from src.image_backends import model_policy
from src.image_backends.comfy_sdxl_profile import SdxlComfyError
from src.image_backends.comfy_sdxl_prompts import PROMPT_STEPS_KEY, PROMPT_STEPS_VERSION
from src.image_backends.webui_family_backend import WebUIFamilyImageBackend
from src.pipeline.executor import Pipeline as WebUIPipeline
from src.pipeline.global_prompt_policy import apply_global_prompt_policy
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from tests.helpers.comfy_image_fakes import Pipeline
from tests.image_backends.test_comfy_sdxl_backend_381 import (
    CKPT,
    SDXL_LOOKUP,
    _config,
    make_backend,
    request,
)

PROMPT = "masterpiece, soft light, beautiful woman, garden, soft light <lora:detail:0.8>"
NEGATIVE = "watermark, blurry, bad anatomy, blurry"
MARK = {PROMPT_STEPS_KEY: PROMPT_STEPS_VERSION}


def _job(tmp_path: Path, config: dict[str, Any], metadata: dict[str, Any] = MARK):
    return request(
        tmp_path,
        prompt=PROMPT,
        negative_prompt=NEGATIVE,
        execution_config=config,
        context_metadata={"provenance": metadata},
    )


def _forge_payload(job: Any, tmp_path: Path) -> dict[str, Any]:
    """The request the real WebUI executor makes for the same job (only the network and model switch are fakes)."""

    class Sent(Exception):
        pass

    executor = WebUIPipeline(MagicMock(), MagicMock())
    sent: list[dict[str, Any]] = []

    def send(*args: Any, **kwargs: Any) -> None:
        sent.extend(v for v in (*args, *kwargs.values()) if isinstance(v, dict) and "prompt" in v)
        raise Sent

    for name in ("_ensure_model_and_vae", "_ensure_hypernetwork", "_check_model_drift"):
        setattr(executor, name, MagicMock())
    executor._admit_stage = MagicMock(return_value=({}, {}))
    executor._generate_images_with_progress = send
    try:
        executor.run_txt2img_stage(
            job.prompt,
            job.negative_prompt,
            WebUIFamilyImageBackend._txt2img_executor_config(job),
            tmp_path / "forge",
            "image",
        )
    except Sent:
        pass
    return sent[0]


def _globals(positive: bool, negative: bool) -> dict[str, Any]:
    return apply_global_prompt_policy(
        {},
        positive_enabled=positive,
        positive_text="sharp focus",
        negative_enabled=negative,
        negative_text="lowres, watermark",
    )


@pytest.mark.parametrize(
    "config",
    [
        _globals(False, False),
        _globals(True, True),
        {**_globals(True, True), "prompt_optimizer": {"enabled": False}},
        {**_globals(False, True), "prompt_optimizer": {"optimize_positive": False}},
        {**_globals(False, False), "prompt_optimizer": {"opt_out_pipeline_names": ["txt2img"]}},
    ],
)
def test_comfyui_runs_and_records_the_prompt_forge_would_send(
    tmp_path: Path, config: dict[str, Any]
) -> None:
    job = _job(tmp_path, config)
    forge = _forge_payload(job, tmp_path)
    backend, client, _, _ = make_backend(tmp_path)

    result = backend.execute(Pipeline(), job)

    record = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    optimized = record["prompt_optimization"]
    assert optimized["positive"]["optimized_prompt"] == forge["prompt"]
    assert optimized["negative"]["optimized_prompt"] == forge["negative_prompt"]
    assert record["original_prompt"] == PROMPT and record["original_negative_prompt"] == NEGATIVE
    assert record["prompt_optimizer_v3"]["outputs"]["positive_final"] == forge["prompt"]
    graph = client.payloads[0]["prompt"]
    # ComfyUI loads the LoRA as a node, so only its tag leaves the text.
    text = forge["prompt"].replace("<lora:detail:0.8>", "").strip().strip(",").strip()
    assert graph["4"]["inputs"]["text"].strip(", ") == text
    assert graph["5"]["inputs"]["text"] == forge["negative_prompt"]
    assert record["final_prompt"] == graph["4"]["inputs"]["text"]
    assert graph["20"]["inputs"]["strength_model"] == 0.8


def test_the_optimizer_really_changes_this_prompt(tmp_path: Path) -> None:
    forge = _forge_payload(_job(tmp_path, _globals(False, False)), tmp_path)
    assert forge["prompt"] != PROMPT and forge["negative_prompt"] != NEGATIVE


def test_an_older_job_keeps_its_prompt_as_written(tmp_path: Path) -> None:
    backend, client, _, _ = make_backend(tmp_path)

    result = backend.execute(Pipeline(), _job(tmp_path, _globals(True, True), metadata={}))

    graph = client.payloads[0]["prompt"]
    assert graph["4"]["inputs"]["text"].startswith("masterpiece, soft light, beautiful woman")
    assert graph["5"]["inputs"]["text"] == NEGATIVE
    record = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert "prompt_optimization" not in record


def test_a_job_from_a_newer_version_is_refused(tmp_path: Path) -> None:
    backend, client, _, _ = make_backend(tmp_path)
    with pytest.raises(SdxlComfyError, match="prompt steps version 99"):
        backend.execute(Pipeline(), _job(tmp_path, {}, metadata={PROMPT_STEPS_KEY: 99}))
    assert client.payloads == []


def _compiled(backend_id: str) -> Any:
    options = {"image": {"backend_id": backend_id}}
    return JobBuilderV2().build_jobs(base_config=_config(model=CKPT, backend_options=options))[0]


def test_only_new_comfyui_sdxl_jobs_are_marked_and_a_replay_keeps_what_its_parent_had(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(backend_types, "configured_image_backend_id", lambda: "comfyui")
    monkeypatch.setattr(model_policy, "RegistryFamilyLookup", lambda *a, **k: SDXL_LOOKUP)
    new = _compiled("comfyui")
    assert new.extra_metadata[PROMPT_STEPS_KEY] == PROMPT_STEPS_VERSION
    assert PROMPT_STEPS_KEY not in _compiled("forge_webui").extra_metadata
    assert compile_replay_intent(ReplayIntent(new)).extra_metadata[PROMPT_STEPS_KEY] == 1

    older = dict(new.extra_metadata)
    del older[PROMPT_STEPS_KEY]
    parent = replace(new, provenance=replace(new.provenance, metadata=older))
    assert PROMPT_STEPS_KEY not in compile_replay_intent(ReplayIntent(parent)).extra_metadata
