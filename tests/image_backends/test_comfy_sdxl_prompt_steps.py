"""PROMPT-OPTIMIZER-COMFY, COMFY-SECOND-STAGE-WORDS: an SDXL job on ComfyUI runs with the prompts Forge would send.

What each Forge stage does to its text, which a newly compiled ComfyUI job repeats:

| Stage               | Base text                                  | Global positive | Global negative      | Optimizer |
|---------------------|--------------------------------------------|-----------------|----------------------|-----------|
| txt2img             | the job's prompt and negative              | by its switch   | by its switch        | yes       |
| img2img             | the job's prompt; only its *own* negative  | never           | by its switch        | yes       |
| adetailer           | its own texts, else the job's              | never           | never                | yes       |
| upscale with redraw | the job's prompt and negative              | never           | when it has negative | no        |

SDXL on ComfyUI refuses a chain with upscale. Its face pass calls Forge's own ``resolve_prompts``
(``test_comfy_face_pass.py``). A stored job without the mark keeps every picture stage's text as written.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest

from src.image_backends import ImageBackendRegistry, model_policy
from src.image_backends import image_backend_types as backend_types
from src.image_backends.comfy_sdxl_profile import SdxlComfyError, validate_sdxl_comfy_njr
from src.image_backends.comfy_sdxl_prompts import PROMPT_STEPS_KEY, PROMPT_STEPS_VERSION
from src.image_backends.prompt_steps import stamp_prompt_steps
from src.image_backends.webui_family_backend import WebUIFamilyImageBackend
from src.pipeline.executor import Pipeline as WebUIPipeline
from src.pipeline.global_prompt_policy import apply_global_prompt_policy
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.njr_compiler import NjrDerivation, derive_njr
from src.pipeline.njr_core_v26 import StageConfig
from src.pipeline.pipeline_runner import PipelineRunner
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from tests.helpers.comfy_image_fakes import Pipeline
from tests.image_backends.test_comfy_sdxl_backend_381 import (
    CKPT,
    SDXL_LOOKUP,
    _config,
    _NoWebUIPipeline,
    make_backend,
    request,
)
from tests.image_backends.test_comfy_sdxl_img2img import Client, _picture

pytestmark = pytest.mark.usefixtures("isolated_cwd")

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
    if job.stage_name == "img2img":  # this stage reports the fake's exception as "no output"
        executor.run_img2img_stage(
            input_image_path=job.input_image_path,
            prompt=job.prompt,
            config=WebUIFamilyImageBackend._stage_executor_config(job),
            output_dir=tmp_path / "forge",
            image_name="image",
        )
        return sent[0]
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


@pytest.fixture
def comfy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backend_types, "configured_image_backend_id", lambda: "comfyui")
    monkeypatch.setattr(model_policy, "RegistryFamilyLookup", lambda *a, **k: SDXL_LOOKUP)


def _two_stages(**second: Any) -> Any:
    """A real compiled txt2img + img2img record for ComfyUI, with both global texts set."""

    first = JobBuilderV2().build_jobs(
        base_config=_config(
            model=CKPT,
            prompt="masterpiece, soft light, beautiful woman, garden, soft light",
            negative_prompt=NEGATIVE,
            height=768,
            prompt_optimizer={"enabled": True},
            backend_options={"image": {"backend_id": "comfyui"}},
            **_globals(True, True),
        )
    )[0]
    stage = StageConfig(
        "img2img",
        enabled=True,
        steps=20,
        cfg_scale=6.0,
        sampler_name="Euler a",
        scheduler="Karras",
        denoising_strength=0.4,
        extra=second,
    )
    change = NjrDerivation(job_id="two-stages", stages=(*first.stages, stage), fresh=True)
    return derive_njr(first, change)


def _run(record: Any, tmp_path: Path) -> tuple[list[dict[str, Any]], list[Any]]:
    """The graphs ComfyUI got and the backend requests behind them, through the real runner."""

    backend, client, _, _ = make_backend(tmp_path, client=Client())
    requests: list[Any] = []
    execute = backend.execute

    def spy(pipeline: Any, job: Any) -> Any:
        requests.append(job)
        return execute(pipeline, job)

    backend.execute = spy  # type: ignore[method-assign]
    registry = ImageBackendRegistry()
    registry.register(backend)
    runner = PipelineRunner(
        Mock(), Mock(), runs_base_dir=str(tmp_path / "runs"), image_backend_registry=registry
    )
    runner._pipeline = _NoWebUIPipeline()
    result = runner.run_njr(record)
    assert result.success is True, result.error
    assert [job.stage_name for job in requests] == ["txt2img", "img2img"]
    return [payload["prompt"] for payload in client.payloads], requests


def _texts(graph: dict[str, Any]) -> tuple[str, str]:
    return graph["4"]["inputs"]["text"], graph["5"]["inputs"]["text"]


@pytest.mark.parametrize(
    "second",
    [{}, {"negative_prompt": "grain, dust, grain"}, {"negative_adjust": "grain"}],
    ids=["no negative of its own", "own negative", "adjustment only"],
)
def test_both_stages_of_a_new_job_run_with_the_words_forge_would_send(
    tmp_path: Path, comfy: None, second: dict[str, Any]
) -> None:
    record = _two_stages(**second)
    assert record.extra_metadata[PROMPT_STEPS_KEY] == PROMPT_STEPS_VERSION

    graphs, requests = _run(record, tmp_path)

    for graph, job in zip(graphs, requests, strict=True):
        forge = _forge_payload(job, tmp_path)
        assert _texts(graph) == (forge["prompt"], forge["negative_prompt"])
    (first, first_negative), (then, then_negative) = map(_texts, graphs)
    assert "sharp focus" in first and "sharp focus" not in then
    assert "lowres" in first_negative and "lowres" in then_negative


@pytest.mark.parametrize("switch", [True, False])
def test_the_img2img_switch_decides_on_both_engines(
    tmp_path: Path, comfy: None, switch: bool
) -> None:
    config = _globals(True, True)
    config["pipeline"]["apply_global_negative_img2img"] = switch
    job = request(
        tmp_path,
        stage_name="img2img",
        negative_prompt=NEGATIVE,
        execution_config=config,
        context_metadata={"provenance": MARK},
        stage_config={"denoising_strength": 0.4},
        input_image_path=_picture(tmp_path),
        stage_chain=("img2img",),
    )
    backend, client, _, _ = make_backend(tmp_path, client=Client())
    backend.execute(Pipeline(), job)
    negative = _texts(client.payloads[0]["prompt"])[1]
    assert ("lowres" in negative) is switch
    assert negative == _forge_payload(job, tmp_path)["negative_prompt"]


def test_a_stored_two_stage_job_without_the_mark_keeps_both_stages_as_written(
    tmp_path: Path, comfy: None
) -> None:
    new = _two_stages()
    older = dict(new.extra_metadata)
    del older[PROMPT_STEPS_KEY]
    stored = replace(new, provenance=replace(new.provenance, metadata=older))
    replayed = compile_replay_intent(ReplayIntent(stored))
    assert PROMPT_STEPS_KEY not in replayed.extra_metadata

    graphs, _ = _run(stored, tmp_path)

    written = (stored.positive_prompt, NEGATIVE)
    assert [_texts(graph) for graph in graphs] == [written, written]


@pytest.mark.parametrize(
    ("stages", "marked"),
    [
        (("txt2img",), True),
        (("img2img",), True),
        (("txt2img", "img2img"), True),
        (("txt2img", "adetailer"), True),
        (("txt2img", "img2img", "adetailer"), True),
        (("adetailer",), False),
        (("txt2img", "upscale"), False),
    ],
)
def test_the_mark_goes_on_every_chain_with_a_picture_stage_that_comfyui_runs(
    stages: tuple[str, ...], marked: bool
) -> None:
    def mark(backend_id: str) -> dict[str, Any]:
        return stamp_prompt_steps({}, {"image": {"backend_id": backend_id}}, CKPT, stages)

    assert mark("comfyui") == (MARK if marked else {})
    assert mark("forge_webui") == {}


def test_a_new_job_is_checked_with_the_text_its_img2img_stage_runs_with(comfy: None) -> None:
    record = _two_stages(negative_prompt="grain <lora:detail:1>")
    with pytest.raises(SdxlComfyError, match="img2img negative prompt carries a LoRA tag"):
        validate_sdxl_comfy_njr(record, family_lookup=SDXL_LOOKUP)
