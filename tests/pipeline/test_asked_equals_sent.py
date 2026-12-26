"""ASKED-EQUALS-SENT: every setting a job can carry is sent to the engine, refused, or named as not used.

Slice A: text to picture, SDXL and FLUX.2 Klein 4B, on Forge and on ComfyUI. ``tests/helpers/asked_equals_sent.py`` finds
the settings in the code, so a new one appears here by itself. When it does, this test fails until it is sent, refused or
named; it asks for a line in ``CHANGES`` when nobody can guess another value for it.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from src.conditioning.controlnet import CONTRACT, UNIT_CONTRACT
from src.conditioning.openpose import new_declaration
from src.image_backends import (
    ImageBackendRegistry,
    exact_model_profile,
    forge_controlnet,
    forge_controlnet_units,
    forge_webui_backend,
)
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_MODEL_NAME
from src.image_backends.comfy_sdxl_assets import ResolvedModelFile
from src.image_backends.forge_klein_lora import KleinLoraStatus
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1
from src.image_backends.forge_webui_backend import ForgeWebUIImageBackend
from src.pipeline import prompt_pack_conditioning, prompt_pack_job_builder
from src.pipeline.global_prompt_policy import (
    GLOBAL_NEGATIVE_STAGE_FLAGS,
    GLOBAL_POSITIVE_STAGE_FLAG,
)
from src.pipeline.openpose_compile import OpenPoseCompiler
from src.pipeline.pipeline_runner import PipelineRunner
from src.pipeline.run_plan import build_run_plan_from_njr
from src.training.style_lora_manager import StyleLoRAManager
from src.video.owned_comfy_nodes import load_owned_nodes
from tests.conditioning.openpose_fixtures_210 import make_library, png_bytes
from tests.golden.test_webui_requests_unchanged import requests_of
from tests.helpers.asked_equals_sent import Leg, Outcome, changed_value, look, outcome, settings
from tests.image_backends import test_comfy_klein_profile as klein
from tests.image_backends import test_comfy_sdxl_backend_381 as sdxl
from tests.image_backends import test_comfy_sdxl_variation_seed as sdxl_variation
from tests.image_backends import test_comfy_seed_variation as klein_variation
from tests.image_backends.test_comfy_klein_global_negative import nag_info, system_stats
from tests.image_backends.test_comfy_sdxl_embeddings import BAD, GOOD, Models
from tests.pipeline.test_prompt_pack_adaptation_140 import evidence
from tests.pipeline.test_prompt_pack_job_builder import _write_style_catalog

pytestmark = pytest.mark.usefixtures("isolated_cwd")

LORA = sdxl.LORA.removesuffix(".safetensors")
FINALIZE = ForgeWebUIImageBackend._finalize_config


@pytest.fixture(autouse=True)
def _nothing_from_this_pc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The model registry, the style LoRA list and the pose library a user has, as small stand-ins."""

    library = tmp_path / "library"
    library.mkdir()
    for name in ("LOCALAPPDATA", "APPDATA", "XDG_DATA_HOME", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(library))  # no saved settings or model files of the machine
    styles = _write_style_catalog(library)[0]
    make_library(library, {POSE: png_bytes(128, 128)})
    monkeypatch.setattr(
        sdxl.model_policy, "RegistryFamilyLookup", lambda *_a, **_k: sdxl.SDXL_LOOKUP
    )
    monkeypatch.setattr(
        prompt_pack_job_builder,
        "StyleLoRAManager",
        lambda: StyleLoRAManager(catalog_path=styles, webui_root=None),
    )
    monkeypatch.setattr(
        prompt_pack_conditioning,
        "OpenPoseCompiler",
        lambda: OpenPoseCompiler(
            webui_root=library, snapshot_root=library / "poses", header_probe=lambda _name: None
        ),
    )


# --- What the engine gets --------------------------------------------------------------------------------------------


def _admitted(finish: Any) -> Any:
    """Forge's answer that it has the ControlNet models a job asks for (the real question needs a running Forge)."""

    def finalize(backend: Any, request: Any, config: dict[str, Any]) -> dict[str, Any]:
        config = finish(backend, request, config)
        units = forge_controlnet_units.validate_intent(
            config, ("txt2img",), backend_id="forge_webui"
        )
        if units is not None:
            models = ["pose_model"] * len(units.units)
            return {
                **config,
                forge_controlnet_units.RUNTIME_KEY: {"models": models, "record": units.to_config()},
            }
        if forge_controlnet.declared(config):
            return {**config, forge_controlnet.RUNTIME_KEY: {"model": "pose_model"}}
        return config

    return finalize


def _forge(record: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    loras = evidence({LORA: KleinLoraStatus.COMPATIBLE})
    monkeypatch.setattr(forge_webui_backend, "RegistryLoraResolver", lambda *_a, **_k: loras)
    monkeypatch.setattr(ForgeWebUIImageBackend, "_finalize_config", _admitted(FINALIZE))
    backend = ForgeWebUIImageBackend(lora_resolver=loras)
    backend.sdxl_family_lookup = lambda *_args: None
    backend.validate_njr_intent(
        record, [job.stage_name for job in build_run_plan_from_njr(record).jobs]
    )
    return requests_of(record.to_dict(), tmp_path, monkeypatch)


def _run(record: Any, tmp_path: Path, backend: Any, client: Any) -> list[Any]:
    registry = ImageBackendRegistry()
    registry.register(backend)
    runner = PipelineRunner(
        Mock(), Mock(), runs_base_dir=str(tmp_path / "runs"), image_backend_registry=registry
    )
    runner._pipeline = sdxl._NoWebUIPipeline()
    result = runner.run_njr(record)
    if not result.success:
        raise RuntimeError(result.error)
    graphs = [copy.deepcopy(payload["prompt"]) for payload in client.payloads]
    for graph in graphs:
        for node in graph.values():
            node["inputs"].pop("filename_prefix", None)  # holds the minute the job ran in
    return graphs


def _comfy_sdxl(record: Any, tmp_path: Path, _monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    models = Models(tmp_path)
    backend, client, manager, _ = sdxl.make_backend(tmp_path, models, sdxl_variation._client())
    manager.launched_owned_nodes = load_owned_nodes()
    return _run(record, tmp_path, backend, client)


def _comfy_klein(record: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    size = (record.config["width"], record.config["height"])
    info = klein_variation._with_node(nag_info())
    lora = klein.write_lora(tmp_path / f"{LORA}.safetensors", klein.GOOD)
    info["LoraLoaderModelOnly"] = {"input": {"required": {"lora_name": [[lora.name]]}}}
    client = klein.FakeComfyClient(info=info, stats=system_stats(), image_size=size)
    backend, manager = klein.make_backend(tmp_path, client)
    backend._lora_resolver = klein.decide()
    # The runner's own check of a LoRA typed in the text reads the saved list of the machine.
    monkeypatch.setattr(
        exact_model_profile, "RegistryLoraResolver", lambda *_a, **_k: klein.decide()
    )
    found = ResolvedModelFile("lora", LORA, lora.name, str(lora), "a" * 64)
    backend._sdxl_assets = SimpleNamespace(resolve=lambda _kind, _name: found)
    manager.launched_owned_nodes = load_owned_nodes()
    return _run(record, tmp_path, backend, client)


# --- The tables a slice adds -----------------------------------------------------------------------------------------

#: The job every change is made to. The global negative words are on, as they are for the user.
BASE: Mapping[str, Any] = {
    "txt2img.width": 1024,
    "txt2img.height": 1024,
    "txt2img.seed": 5,
    "txt2img.sampler_name": "Euler",
    "txt2img.scheduler": "Simple",
    "txt2img.negative_prompt": "people",
    "global_positive_prompt": "",
    "global_negative_prompt": "jpeg artifacts",
    # New work carries the global words itself, instead of reading them from the settings when it runs.
    "global_prompt_policy_source": "frozen_njr",
    f"pipeline.{GLOBAL_POSITIVE_STAGE_FLAG}": False,
    **{f"pipeline.{flag}": True for flag in GLOBAL_NEGATIVE_STAGE_FLAGS},
}


POSE = "Standing/relaxed.png"
POSE_ASKED = new_declaration(POSE, model="xinsir_openpose_sdxl")
REFINER = {"txt2img.use_refiner": True, "txt2img.refiner_checkpoint": "refiner.safetensors"}
OPTIMIZER_AT_WORK = {
    "prompt_optimizer.enabled": True,
    "row.subject_template": "sharp focus, purple gizmo, misty forest, a warrior in a garden street, sharp focus",
    "row.negative_phrases": ("text", "purple gizmo", "blurry", "text"),
}
VARIANTS = {"randomization_enabled": True, "max_variants": 2, "seed": 5}


@dataclass(frozen=True)
class Change:
    """Another value for a setting. ``given`` holds in both jobs (a setting may matter only beside another one)."""

    value: Any
    given: Mapping[str, Any] = field(default_factory=dict)
    #: The word the app's refusal or notice uses for the setting, when it is not the setting's own name.
    words: str = ""
    #: End of a leg's name -> the text that engine must find in its request; other words may change and do nothing.
    arrives: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Group:
    """Settings that matter only while their feature is on. A leg that refuses the feature refuses them all."""

    given: Mapping[str, Any]
    words: str = ""


#: The start of a setting's path -> what makes the group count.
GROUPS: Mapping[str, Group] = {
    "aesthetic.": Group(
        {"aesthetic.enabled": True, "aesthetic.embedding": "some_look"}, "aesthetic"
    ),
    "txt2img.refiner_": Group(REFINER, "refiner"),
    "txt2img.use_refiner": Group(REFINER, "refiner"),
    "pipeline.refiner_": Group(REFINER, "refiner"),
    "prompt_optimizer.subject_anchor_": Group(
        {"prompt_optimizer.enabled": True, "prompt_optimizer.allow_subject_anchor_boost": True},
        "subject anchor boost|prompt optimizer",
    ),
    "prompt_optimizer.": Group(
        OPTIMIZER_AT_WORK,
        "prompt optimizer",
    ),
    "randomization.": Group(
        {
            "randomization.enabled": True,
            "randomization.matrix.enabled": True,
            "randomization.matrix.slots": [{"name": "place", "values": ["lake", "hill"]}],
            "randomization.wildcards.enabled": True,
            "randomization.prompt_sr.enabled": True,
            "row.subject_template": "a lantern on a __place__",
        }
    ),
    "randomization_enabled": Group(VARIANTS),
    "max_variants": Group(VARIANTS),
    "seed": Group(VARIANTS),
}

#: Settings whose other value cannot be guessed from the default, or that need another setting beside them.
CHANGES: Mapping[str, Change] = {
    "txt2img.width": Change(1152),
    "txt2img.height": Change(1152),
    "txt2img.sampler_name": Change("Heun", words="sampler"),
    "txt2img.sampler": Change("Heun", {"txt2img.sampler_name": ""}, "sampler"),
    "txt2img.scheduler": Change("Karras"),
    "txt2img.cfg_scale": Change(3.5, words="cfg"),
    "txt2img.vae": Change(sdxl.VAE),
    "txt2img.negative_prompt": Change("crowd", words="negative"),
    "txt2img.hypernetwork": Change("some_hypernetwork"),
    "txt2img.hypernetwork_strength": Change(
        0.5, {"txt2img.hypernetwork": "some_hypernetwork"}, "hypernetwork"
    ),
    "txt2img.styles": Change(["some_style"]),
    "txt2img.prompt_optimizer": Change({"enabled": False}, OPTIMIZER_AT_WORK, "prompt optimizer"),
    "prompt_optimizer.allow_subject_anchor_boost": Change(
        True, words="subject anchor boost|prompt optimizer"
    ),
    "txt2img.refiner_checkpoint": Change("other_refiner.safetensors"),
    "txt2img.refiner_model_name": Change("other_refiner.safetensors"),
    "txt2img.subseed": Change(9, {"txt2img.subseed_strength": 0.4}),
    "txt2img.subseed_strength": Change(0.4, {"txt2img.subseed": 9}),
    "txt2img.seed_resize_from_h": Change(512, {"txt2img.seed_resize_from_w": 512}),
    "txt2img.seed_resize_from_w": Change(512, {"txt2img.seed_resize_from_h": 512}),
    "txt2img.restore_faces": Change(True),
    "txt2img.tiling": Change(True),
    "aesthetic.embedding": Change("another_look"),
    "aesthetic.fallback_prompt": Change("mist"),
    "aesthetic.mode": Change("prompt"),
    "aesthetic.text": Change("mist"),
    "global_positive_prompt": Change(
        "sharp", {"pipeline.apply_global_positive_txt2img": True}, "global positive"
    ),
    "global_negative_prompt": Change("fog", words="global negative"),
    "pipeline.apply_global_positive_txt2img": Change(
        True,
        {"pipeline.apply_global_positive_txt2img": False, "global_positive_prompt": "sharp"},
        "global positive",
    ),
    "pipeline.apply_global_negative_txt2img": Change(
        False, {"pipeline.apply_global_negative_txt2img": True}, "global negative"
    ),
    "pipeline.images_per_prompt": Change(2, words="image count|one image per job"),
    "pipeline.loop_count": Change(2),
    "pipeline.loop_type": Change("prompt"),
    "pipeline.variant_mode": Change("rotate"),
    "prompt_optimizer.preserve_lora_relative_order": Change(
        False,
        {"row.subject_template": f"<lora:{LORA}:0.7>, sharp focus, a warrior in a garden street"},
        "prompt optimizer|lora tags",
    ),
    "prompt_optimizer.opt_out_pipeline_names": Change(["txt2img"]),
    "randomization.matrix.mode": Change("random"),
    "randomization.matrix.raw_text": Change("place: road | sea"),
    "randomization.matrix.slots": Change([{"name": "place", "values": ["road", "sea"]}]),
    "randomization.prompt_sr.mode": Change("round_robin"),
    "randomization.prompt_sr.raw_text": Change("lantern => candle"),
    "randomization.prompt_sr.rules": Change([{"search": "lantern", "replacements": ["candle"]}]),
    "randomization.seed": Change(7),
    "randomization.wildcards.mode": Change("sequential"),
    "randomization.wildcards.raw_text": Change("__place__: road"),
    "randomization.wildcards.tokens": Change([{"token": "__place__", "values": ["road"]}]),
    "lora_strengths": Change(
        [{"name": LORA, "strength": 0.3, "enabled": True}], {"row.lora_tags": ((LORA, 0.7),)}
    ),
    "refiner": Change({"enabled": True, "model_name": "refiner.safetensors"}),
    "seed": Change(77),
    "style_lora": Change({"enabled": True, "style_id": "cinematic_grit"}, words="lora"),
    "row.embeddings": Change(
        ((GOOD, 1.0),), {}, "embeddings", {"comfyui": f"embedding:{GOOD}", "forge": GOOD}
    ),
    "row.negative_embeddings": Change(
        ((BAD, 1.0),), {}, "embeddings", {"comfyui": f"embedding:{BAD}", "forge": BAD}
    ),
    "row.lora_tags": Change(
        ((LORA, 0.7),), {}, "lora", {"comfyui": f"{LORA}.safetensors", "forge": f"<lora:{LORA}:0.7"}
    ),
    "row.quality_line": Change("sharp focus"),
    "row.subject_template": Change("a stone bridge"),
    "row.negative_phrases": Change(("fog",), words="negative"),
    "row.model_sections": Change(
        {"sdxl": {"text": "a red kite"}, "flux2_klein": {"text": "a red kite"}}
    ),
    "row.conditioning": Change(POSE_ASKED, words="openpose"),
    "row.controlnet_units": Change(
        {
            "contract": CONTRACT,
            "units": [{**POSE_ASKED, "contract": UNIT_CONTRACT, "modality": "openpose"}],
        },
        words="openpose",
    ),
}

#: Not part of a text-to-picture job: another slice, another kind of work, or a feature the owner has retired.
NOT_THIS_SLICE: Mapping[str, str] = {
    "img2img.": "slice B: picture to picture",
    "pipeline.img2img_enabled": "slice B: picture to picture",
    "pipeline.apply_global_negative_img2img": "slice B: picture to picture",
    "adetailer.": "slice B: face pass",
    "pipeline.adetailer_enabled": "slice B: face pass",
    "pipeline.apply_global_negative_adetailer": "slice B: face pass",
    "upscale.": "slice B: picture to picture",
    "pipeline.upscale_enabled": "slice B: picture to picture",
    "pipeline.apply_global_negative_upscale": "slice B: picture to picture",
    "video.": "slice D: clips",
    "animatediff": "slice D: clips",
    "video_workflow": "slice D: clips",
    "hires_fix.": "the hires pass is retired",
    "txt2img.enable_hr": "the hires pass is retired",
    "txt2img.hr_": "the hires pass is retired",
    "txt2img.hires_": "the hires pass is retired",
    "txt2img.denoising_strength": "the hires pass is retired",
    "pipeline.allow_hr_with_stages": "the hires pass is retired",
}

#: Not a wish about the picture: where files go, what the app calls things, or which engine the job is for.
NOT_A_PICTURE_SETTING: Mapping[str, str] = {
    "api.": "where the engine is",
    "webui_options_write_enabled": "whether the app may write the engine's own options",
    "pipeline.output_dir": "the folder of the finished picture",
    "txt2img.model": "the model is the leg",
    "model": "the model is the leg",
    "txt2img.do_not_save_": "which copies the engine keeps for itself",
    "prompt_optimizer.log_": "what the app writes in its log",
    "prompt_optimizer.warn_on_large_chunk_count": "what the app writes in its log",
    "prompt_optimizer.large_chunk_warning_threshold": "what the app writes in its log",
    "pipeline.txt2img_enabled": "the stage under test",
    "metadata": "the app's own record",
    "global_prompt_policy_source": "the app's own record",
}

EVERY = ("sdxl-forge", "sdxl-comfyui", "klein4b-forge", "klein4b-comfyui")
#: (leg, setting) -> why it is lost today. A finding, not a permission: a repair makes the entry fail, and it goes.
KNOWN_GAPS: Mapping[tuple[str, str], str] = {
    (leg, path): why
    for legs, why, paths in (
        (
            EVERY,
            "copied into the job (prompt_pack_record_payload.py), but a queued job takes its matrix from the pack file "
            "and nothing reads the rest",
            """randomization.enabled randomization.seed randomization.matrix.enabled randomization.matrix.limit
            randomization.matrix.mode randomization.matrix.raw_text randomization.matrix.slots
            randomization.prompt_sr.enabled randomization.prompt_sr.mode randomization.prompt_sr.raw_text
            randomization.prompt_sr.rules randomization.wildcards.enabled randomization.wildcards.mode
            randomization.wildcards.raw_text randomization.wildcards.tokens""",
        ),
        (
            EVERY,
            "the planner (_build_randomizer_plan) gives the variants nothing to vary, so there is always one job",
            "randomization_enabled max_variants seed",
        ),
        (
            EVERY,
            "written into the job's record; no engine code reads it",
            "pipeline.loop_type pipeline.variant_mode",
        ),
        (
            EVERY,
            "the planner takes LoRAs from the pack's row and never reads this list",
            "lora_strengths",
        ),
        (
            EVERY,
            "the planner does not copy it into the job (prompt_pack_record_payload.py), so no engine can use or refuse it",
            "txt2img.hypernetwork txt2img.hypernetwork_strength txt2img.styles",
        ),
        (
            ("sdxl-comfyui",),
            "ComfyUI loads LoRAs beside the prompt, so their place in it means nothing; the job does not say so",
            "prompt_optimizer.preserve_lora_relative_order",
        ),
        (
            ("sdxl-forge", "sdxl-comfyui"),
            "only the general prompt optimizer settings are copied into the job",
            "txt2img.prompt_optimizer",
        ),
        (
            ("sdxl-forge", "klein4b-comfyui"),
            "the planner reads use_refiner, refiner_checkpoint and refiner_switch_at; this one stays behind unseen",
            """txt2img.refiner_enabled txt2img.refiner_model_name txt2img.refiner_switch_steps
            pipeline.refiner_compare_mode""",
        ),
        (
            ("sdxl-forge", "klein4b-forge", "klein4b-comfyui"),
            "copied into the job; no engine code reads the section",
            "refiner",
        ),
        (
            ("klein4b-forge", "klein4b-comfyui"),
            "a style made for another model is left out with a line in the log only (_resolve_style_lora)",
            "style_lora",
        ),
        (
            ("klein4b-comfyui",),
            "the request never carries it to the Klein check that would refuse it (comfy_klein_leg.py)",
            """aesthetic.enabled aesthetic.embedding aesthetic.fallback_prompt aesthetic.learning_rate aesthetic.mode
            aesthetic.slerp aesthetic.slerp_angle aesthetic.steps aesthetic.text aesthetic.text_is_negative
            aesthetic.weight global_positive_prompt pipeline.apply_global_positive_txt2img txt2img.clip_skip
            txt2img.restore_faces txt2img.tiling txt2img.use_refiner txt2img.refiner_checkpoint
            txt2img.refiner_switch_at""",
        ),
    )
    for leg in legs
    for path in paths.split()
}

KLEIN_BASE = {
    "txt2img.steps": KLEIN_PROFILE_V1.steps,
    "txt2img.cfg_scale": KLEIN_PROFILE_V1.cfg_scale,
    "txt2img.sampler_name": KLEIN_PROFILE_V1.sampler,
    "txt2img.scheduler": KLEIN_PROFILE_V1.scheduler,
}
FORGE, COMFY = "forge_webui", "comfyui"
LORAS = {"lora_resolver": evidence({LORA: KleinLoraStatus.COMPATIBLE})}
SDXL_RULES = {"model_family_lookup": sdxl.SDXL_LOOKUP, **LORAS}
LEGS = (
    Leg("sdxl-forge", sdxl.CKPT, FORGE, _forge, SDXL_RULES),
    Leg("sdxl-comfyui", sdxl.CKPT, COMFY, _comfy_sdxl, SDXL_RULES),
    Leg("klein4b-forge", KLEIN_PROFILE_V1.transformer.filename, FORGE, _forge, LORAS, KLEIN_BASE),
    Leg("klein4b-comfyui", KLEIN_COMFY_MODEL_NAME, COMFY, _comfy_klein, LORAS, KLEIN_BASE),
)


def _left_out(path: str) -> bool:
    tables = (*NOT_THIS_SLICE, *NOT_A_PICTURE_SETTING)
    return any(path == key or (key[-1] in "._" and path.startswith(key)) for key in tables)


def _group(path: str) -> Group:
    return next((GROUPS[key] for key in GROUPS if path.startswith(key)), Group({}))


@pytest.mark.parametrize("leg", LEGS, ids=lambda leg: leg.name)
def test_every_setting_is_sent_refused_or_named(
    leg: Leg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = settings(tmp_path)
    seen: dict[str, Any] = {}
    faults: list[str] = []
    for number, (path, default) in enumerate(sorted(found.items())):
        if _left_out(path):
            continue
        group = _group(path)
        given = {**BASE, **leg.base, **group.given}
        change = CHANGES.get(path) or Change(changed_value(given.get(path, default)))
        if change.value is None:
            faults.append(f"{path}: new setting; say in CHANGES what another value of it is")
            continue
        given.update(change.given)
        key = repr(sorted(given.items()))
        if key not in seen:
            seen[key] = look(leg, {}, given, tmp_path / f"base-{number}", monkeypatch)
        changed = look(leg, {path: change.value}, given, tmp_path / f"job-{number}", monkeypatch)
        arrives = change.arrives.get(leg.name.rsplit("-", 1)[-1], "")
        result = outcome(path, seen[key], changed, change.words or group.words, arrives)
        gap = KNOWN_GAPS.get((leg.name, path))
        if result is Outcome.DROPPED and gap is None:
            why = seen[key].refusal or changed.refusal or "not in the request, nothing said"
            faults.append(f"{path}: dropped ({why})")
        elif result is not Outcome.DROPPED and gap is not None:
            faults.append(f"{path}: {result.value} now; take it out of KNOWN_GAPS")
    assert not faults, f"{leg.name}:\n" + "\n".join(faults)


@pytest.mark.parametrize("leg", LEGS, ids=lambda leg: leg.name)
def test_the_unchanged_job_reaches_the_engine(
    leg: Leg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = look(leg, {}, {**BASE, **leg.base}, tmp_path / "base", monkeypatch)
    assert not seen.refusal
    assert seen.requests


def test_the_tables_name_only_settings_that_exist(tmp_path: Path) -> None:
    found = set(settings(tmp_path))
    assert not set(CHANGES) - found
    assert not {path for _leg, path in KNOWN_GAPS} - found
    assert {leg for leg, _path in KNOWN_GAPS} <= {leg.name for leg in LEGS}
