"""IMG-LORA-FAMILIES 2: a pack's and a typed LoRA from the job to the graph ComfyUI gets, and back through replay.

Pack (or Pipeline) -> builder -> NJR -> run_njr -> submitted graph -> replay, with a fake ComfyUI (no GPU, no network).
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.assets import AssetRegistry
from src.assets.compatibility import CompatibilityStatus, ModelFamily
from src.gui_v2.adaptation_notice import compact_adaptation_notice
from src.image_backends import ImageBackendRegistry
from src.image_backends import comfy_qwen_image_profile as qwen
from src.image_backends.comfy_image_backend import ComfyImageBackend
from src.image_backends.comfy_image_graphs import graph_for_profile
from src.image_backends.comfy_image_readiness import ComfyInstallationStatus
from src.image_backends.comfy_sdxl_assets import ResolvedModelFile
from src.image_backends.forge_klein_lora import (
    KLEIN_4B_RULE,
    classify_lora_fit,
    unavailable_decision,
)
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.pipeline_runner import PipelineRunner
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from tests.helpers.comfy_image_fakes import (
    GIB,
    FakeComfyClient,
    FakeManager,
    FakeTransition,
    object_info,
    system_stats,
)
from tests.image_backends.test_comfy_image_backend_comfy100 import (
    _NoWebUIPipeline,
    _write_original_fp8,
)
from tests.image_backends.test_comfy_qwen_image_loras import write_lora
from tests.pipeline.test_zimage_compile_policy import _pack

pytestmark = pytest.mark.usefixtures("isolated_cwd")

STRUCTURAL = "renamed-original.safetensors"
BASE_MODELS = {
    "q21-style": "Qwen-Image-2.1",
    "q21-light": "Qwen-Image-2.1",
    "q20-style": "Qwen-Image",
    "q20-light": "Qwen-Image",
    "xl-style": "SDXL 1.0",
}
CASES = [
    (qwen.QWEN_IMAGE_21_PROFILE_V3, "q21-style", "q21-light", 4096),
    (qwen.QWEN_IMAGE_21_TURBO_PROFILE_V3, "q21-style", "q21-light", 4096),
    (qwen.QWEN_IMAGE_20B_FP8_PROFILE_V6, "q20-style", "q20-light", 3072),
]


class _Registry:
    """Stands in for ``RegistryLoraResolver``: the real rule over made-up files."""

    def __init__(self, *_args, rule=KLEIN_4B_RULE, **_kwargs):
        self.rule = rule

    def for_rule(self, rule):
        return _Registry(rule=rule)

    def __call__(self, name):
        if name not in BASE_MODELS:
            return unavailable_decision(name, "not found")
        xl = name == "xl-style"
        record = SimpleNamespace(
            sha256="b" * 64,
            embedded_metadata={},
            locations=(SimpleNamespace(sidecar_metadata={"baseModel": BASE_MODELS[name]}),),
            compatibility=SimpleNamespace(
                status=CompatibilityStatus.RESOLVED if xl else CompatibilityStatus.UNKNOWN,
                family=ModelFamily.SDXL if xl else None,
            ),
        )
        return classify_lora_fit(self.rule, name, record)


@pytest.fixture(autouse=True)
def _made_up_assets(monkeypatch):
    for module in (
        "src.image_backends.forge_klein_lora",
        "src.image_backends.exact_model_profile",
        "src.image_backends.comfy_qwen_image_lora",
        "src.pipeline.compile_evidence",
    ):
        monkeypatch.setattr(f"{module}.RegistryLoraResolver", _Registry, raising=False)
    monkeypatch.setattr(qwen, "_structural_lookup", lambda name: name == STRUCTURAL)
    ready = ComfyInstallationStatus(True, (), {}, sha256_verified=True)
    monkeypatch.setattr(
        "src.image_backends.comfy_image_readiness.check_installation", lambda *a, **k: ready
    )


def _model(profile):
    return STRUCTURAL if profile.structural_transformer else profile.model_name


def _runner(tmp_path, width):
    """A real runner on a fake ComfyUI that lists every file the three models need, LoRAs with Windows separators."""

    big = qwen.LATEST_QWEN_IMAGE_20B_FP8_PROFILE
    info = object_info(loras=[f"styles\\{name}.safetensors" for name in BASE_MODELS])
    for name in graph_for_profile(big).required_node_classes:
        info.setdefault(name, {"input": {"required": {}}})
    loader = info["UNETLoader"]["input"]["required"]
    loader["unet_name"][0].append(STRUCTURAL)
    loader["weight_dtype"] = [["default", "fp8_e4m3fn"]]
    info["CLIPLoader"]["input"]["required"]["clip_name"][0].append(big.text_encoder.filename)
    info["VAELoader"]["input"]["required"]["vae_name"][1]["options"].append(big.vae.filename)
    client = FakeComfyClient(info=info, stats=system_stats(ram_free=30 * GIB))

    def resolve(kind, name):
        path = write_lora(tmp_path / f"{name}.safetensors", width)
        return ResolvedModelFile(kind, name, f"styles/{name}.safetensors", str(path), "c" * 64)

    backend = ComfyImageBackend(
        transition=FakeTransition(),
        process_manager=FakeManager(),
        client_factory=lambda _: client,
        installation=lambda profile, **_: ComfyInstallationStatus(
            True,
            sha256_verified=True,
            loader_names={"diffusion_model": STRUCTURAL} if profile.structural_transformer else {},
        ),
        sdxl_assets=SimpleNamespace(resolve=resolve),
        temp_root=str(tmp_path),
        sleep=lambda _: None,
        poll_seconds=0,
    )
    registry = ImageBackendRegistry()
    registry.register(backend)
    runner = PipelineRunner(
        Mock(), Mock(), runs_base_dir=str(tmp_path / "runs"), image_backend_registry=registry
    )
    runner._pipeline = _NoWebUIPipeline()
    return runner, client


def _texts(graph):
    return [
        value
        for node in graph.values()
        for key, value in node["inputs"].items()
        if key in ("text", "prompt") and value
    ]


def _run(runner, client, record, expected):
    result = runner.run_njr(record)
    assert result.success, result.error
    graph = client.payloads[-1]["prompt"]
    chain = [
        (node["inputs"]["lora_name"], node["inputs"]["strength_model"])
        for node in graph.values()
        if node["class_type"] == "LoraLoaderModelOnly"
    ]
    # Qwen-Image 20B at 8 steps: the step LoRA comes first and is not one of the job's own LoRAs.
    fast = qwen.qwen_image_profile_for_reference(
        record.backend_options["image"]["model_profile"]
    ).fast_for(record.steps)
    if fast is not None:
        assert chain.pop(0) == (fast.lora.filename, fast.lora_strength)
    assert chain == [(f"styles\\{name}.safetensors", weight) for name, weight in expected]
    assert _texts(graph) and not any("<lora" in text for text in _texts(graph))
    image = Path(result.output_paths[0])
    stored = json.loads(
        (image.parent / "manifests" / f"{image.stem}.json").read_text(encoding="utf-8")
    )
    loras = stored["qwen_image"]["loras"]
    assert [(item["requested"], item["weight"]) for item in loras] == expected
    assert all(item["sha256"] and item["fit"]["status"] == "compatible" for item in loras)
    assert all(f"<lora:{name}:{weight}>" in stored["original_prompt"] for name, weight in expected)
    return graph


def _pipeline_job(profile, prompt, **config):
    return JobBuilderV2().build_jobs(
        base_config={
            "model": _model(profile),
            "prompt": prompt,
            "seed": 5,
            "width": 1024,
            "height": 1024,
            "prompt_optimizer": {"enabled": False},
            **config,
        }
    )[0]


@pytest.mark.parametrize(("profile", "one", "two", "width"), CASES)
def test_pack_loras_reach_comfyui_and_replay(tmp_path, monkeypatch, profile, one, two, width):
    builder, entry, *_ = _pack(
        tmp_path, monkeypatch, loras=[[one, 0.7], ["xl-style", 0.5], [two, 1.2]]
    )
    config = builder._config_manager._config
    config["txt2img"].update(model=_model(profile), width=1024, height=1024)
    config["backend_options"] = {
        "image": {"backend_id": "comfyui", "model_profile": profile.reference()}
    }
    if profile.structural_transformer:  # the app finds this model by its layers, not its name
        folder = tmp_path / "renamed-model"
        file = _write_original_fp8(folder)
        registry = AssetRegistry(folder, cache_path=folder / "registry.json")
        found = registry.inspect_checkpoint(file).compatibility
        builder._model_family_lookup = lambda name: found if name == STRUCTURAL else None
    [record] = builder.build_jobs([entry])
    record = replace(
        record, output_plan=replace(record.output_plan, base_output_dir=str(tmp_path / "out"))
    )
    expected = [(one, 0.7), (two, 1.2)]
    assert [(tag.name, tag.weight) for tag in record.lora_tags] == expected
    notice = compact_adaptation_notice(record.provenance.metadata["prompt_adaptation"])
    assert "LoRA left out: made for another model" in notice
    runner, client = _runner(tmp_path, width)
    first = _run(runner, client, record, expected)
    replayed = compile_replay_intent(ReplayIntent(record), id_fn=lambda: "replay-1")
    second = _run(runner, client, replayed, expected)
    for graph in (first, second):  # the per-job output folder is the only difference
        graph["9"]["inputs"]["filename_prefix"] = ""
    assert first == second


@pytest.mark.parametrize(("profile", "one", "two", "width"), CASES)
def test_a_typed_pipeline_lora_runs_and_a_foreign_one_is_refused(
    tmp_path, profile, one, two, width
):
    runner, client = _runner(tmp_path, width)
    record = _pipeline_job(profile, f"A ceramic teapot <lora:{one}:0.6>")
    graph = _run(runner, client, record, [(one, 0.6)])
    assert "A ceramic teapot" in _texts(graph)
    for wrong in ("xl-style", "q20-style" if width == 4096 else "q21-style", "nobody-knows"):
        with pytest.raises(qwen.QwenImageProfileError, match=wrong):
            _pipeline_job(profile, f"A ceramic teapot <lora:{wrong}:0.6>")


def test_a_mislabelled_file_is_stopped_before_comfyui_gets_the_job(tmp_path):
    runner, client = _runner(tmp_path, 3072)
    record = _pipeline_job(qwen.QWEN_IMAGE_21_PROFILE_V3, "A teapot <lora:q21-style:1>")
    result = runner.run_njr(record)
    assert not result.success and "3072 wide" in str(result.error)
    assert client.payloads == []


def test_a_qwen_image_2_labelled_lora_passes_the_job_check(tmp_path, monkeypatch):
    header = write_lora(tmp_path / "trainer.safetensors", 4096)
    record = SimpleNamespace(
        sha256="b" * 64,
        embedded_metadata={"ss_base_model_version": "qwen_image_2"},
        locations=(SimpleNamespace(sidecar_metadata={}, path=header),),
        compatibility=SimpleNamespace(status=CompatibilityStatus.UNKNOWN, family=None),
    )
    made_up = _Registry.__call__
    monkeypatch.setattr(
        _Registry,
        "__call__",
        lambda self, name: (
            classify_lora_fit(self.rule, name, record)
            if name == "q21-style"
            else made_up(self, name)
        ),
    )
    runner, client = _runner(tmp_path, 4096)
    job = _pipeline_job(qwen.QWEN_IMAGE_21_PROFILE_V3, "A teapot <lora:q21-style:1>")
    _run(runner, client, job, [("q21-style", 1)])
    with pytest.raises(qwen.QwenImageProfileError, match="q21-style"):
        _pipeline_job(qwen.QWEN_IMAGE_20B_FP8_PROFILE_V5, "A teapot <lora:q21-style:1>")


@pytest.mark.parametrize(
    ("old", "name"),
    [
        (qwen.QWEN_IMAGE_21_PROFILE_V2, "q21-style"),
        (qwen.QWEN_IMAGE_21_TURBO_PROFILE_V2, "q21-style"),
        (qwen.QWEN_IMAGE_20B_FP8_PROFILE_V4, "q20-style"),
    ],
)
def test_a_stored_job_keeps_its_old_version_and_graph(tmp_path, old, name):
    frozen = {
        "backend_options": {"image": {"backend_id": "comfyui", "model_profile": old.reference()}}
    }
    runner, client = _runner(tmp_path, 4096)
    record = _pipeline_job(old, "A teapot", **frozen)
    for job in (record, compile_replay_intent(ReplayIntent(record), id_fn=lambda: "replay-1")):
        assert job.backend_options["image"]["model_profile"] == old.reference()
        result = runner.run_njr(job)
        assert result.success, result.error
        sent = client.payloads[-1]
        assert sent["extra_data"]["template_sha256"] == graph_for_profile(old).template_sha256
        assert sent["extra_data"]["version"] == old.graph_version
    # A version without LoRAs keeps doing what it did: the text goes out as it is stored, with no LoRA node.
    tagged = _pipeline_job(old, f"A teapot <lora:{name}:1>", **frozen)
    assert runner.run_njr(tagged).success
    graph = client.payloads[-1]["prompt"]
    assert f"A teapot <lora:{name}:1>" in _texts(graph)
    assert all(node["class_type"] != "LoraLoaderModelOnly" for node in graph.values())
