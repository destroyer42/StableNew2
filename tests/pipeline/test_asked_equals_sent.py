"""ASKED-EQUALS-SENT: every setting a job can carry is sent to the engine, refused, or named as not used.

Slice A: text to picture, SDXL and FLUX.2 Klein 4B, on Forge and on ComfyUI. ``tests/helpers/asked_equals_sent.py`` finds
the settings in the code, so a new one appears here by itself. When it does, this test fails until it is sent, refused or
named; it asks for a line in ``CHANGES`` when nobody can guess another value for it.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from src.conditioning.controlnet import CONTRACT, UNIT_CONTRACT
from src.conditioning.openpose import new_declaration
from src.gui.stage_cards_v2.adetailer_stage_card_v2 import ADetailerStageCardV2
from src.gui.stage_cards_v2.advanced_img2img_stage_card_v2 import AdvancedImg2ImgStageCardV2
from src.gui.stage_cards_v2.advanced_upscale_stage_card_v2 import AdvancedUpscaleStageCardV2
from src.image_backends import (
    ImageBackendRegistry,
    exact_model_profile,
    forge_controlnet,
    forge_controlnet_units,
    forge_webui_backend,
)
from src.image_backends.comfy_eye_enlarge import Upscaler
from src.image_backends.comfy_klein_face_graphs import KLEIN_FACE_REDRAW
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_MODEL_NAME
from src.image_backends.comfy_sdxl_assets import ResolvedModelFile
from src.image_backends.forge_klein_lora import KleinLoraStatus
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1
from src.image_backends.forge_webui_backend import ForgeWebUIImageBackend
from src.pipeline import (
    eye_repair,
    klein_face_pass,
    prompt_pack_conditioning,
    prompt_pack_job_builder,
)
from src.pipeline.executor import Pipeline
from src.pipeline.face_pass_detector import Detection, load_specs
from src.pipeline.global_prompt_policy import (
    GLOBAL_NEGATIVE_STAGE_FLAGS,
    GLOBAL_POSITIVE_STAGE_FLAG,
)
from src.pipeline.image_admission import eye_repair_refusal
from src.pipeline.openpose_compile import OpenPoseCompiler
from src.pipeline.pipeline_runner import PipelineRunner
from src.pipeline.reprocess_builder import (
    ImageEditSpec,
    ReprocessJobBuilder,
    ReprocessSourceItem,
)
from src.pipeline.run_plan import build_run_plan_from_njr
from src.training.style_lora_manager import StyleLoRAManager
from src.video.owned_comfy_nodes import load_owned_nodes
from tests.conditioning.openpose_fixtures_210 import make_library, png_bytes
from tests.golden.test_webui_requests_unchanged import requests_of
from tests.helpers.asked_equals_sent import (
    Leg,
    Outcome,
    card_controls,
    changed_value,
    look,
    outcome,
    settings,
)
from tests.image_backends import test_comfy_eye_repair as eyes
from tests.image_backends import test_comfy_face_pass as face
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


def _forge(
    record: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loads: list[Any] | None = None
) -> list[Any]:
    loras = evidence({LORA: KleinLoraStatus.COMPATIBLE})
    monkeypatch.setattr(forge_webui_backend, "RegistryLoraResolver", lambda *_a, **_k: loras)
    monkeypatch.setattr(ForgeWebUIImageBackend, "_finalize_config", _admitted(FINALIZE))
    backend = ForgeWebUIImageBackend(lora_resolver=loras)
    backend.sdxl_family_lookup = lambda *_args: None
    backend.validate_njr_intent(
        record, [job.stage_name for job in build_run_plan_from_njr(record).jobs]
    )
    return requests_of(record.to_dict(), tmp_path, monkeypatch, loads)


def _run(record: Any, tmp_path: Path, backend: Any, client: Any, pipeline: Any = None) -> list[Any]:
    registry = ImageBackendRegistry()
    registry.register(backend)
    runner = PipelineRunner(
        Mock(), Mock(), runs_base_dir=str(tmp_path / "runs"), image_backend_registry=registry
    )
    runner._pipeline = pipeline or sdxl._NoWebUIPipeline()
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
    # Beside use_refiner this older switch changes nothing; what counts is a job that has only this one.
    "txt2img.refiner_enabled": Group({}, "refiner"),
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
        },
        "randomization",
    ),
    "randomization_enabled": Group(VARIANTS, "prompt variants"),
    "max_variants": Group(VARIANTS, "prompt variants"),
    "seed": Group(VARIANTS, "prompt variants"),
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

#: (leg, setting) -> why it is lost today. A finding, not a permission: a repair makes the entry fail, and it goes.
KNOWN_GAPS: Mapping[tuple[str, str], str] = {
    **{
        (leg, f"img2img.{name}"): why
        for leg in ("sdxl-forge", "sdxl-comfyui")
        for name, why in {
            "model": "a pack job redraws with its own model, not the card's",
            "clip_skip": "the request always says 2; no card saves it",
            "seed": "the stage uses the job's seed; no card saves this one",
            "hypernetwork": "not frozen for the stage; no card saves it",
            "hypernetwork_strength": "not frozen for the stage; no card saves it",
            "negative_adjust": "not frozen for the stage; no card saves it",
            "prompt_adjust": "not read by any request; no card saves it",
            "mask_mode": "the card saves it, no request reads it",
        }.items()
    },
    ("sdxl-comfyui", "img2img.width"): "ComfyUI redraws at the picture's own size",
    ("sdxl-comfyui", "img2img.height"): "ComfyUI redraws at the picture's own size",
    **{
        (leg, "pipeline.apply_global_negative_adetailer"): (
            "the face pass never reads it: with no negative of its own it takes the job's, global words and all"
        )
        for leg in ("sdxl-forge", "sdxl-comfyui", "klein4b-comfyui")
    },
    **{
        ("klein4b-comfyui", f"adetailer.{name}"): (
            "Klein uses its own; only the switch's Help and the result record say so, not Preview"
        )
        for name in (
            "adetailer_steps",
            "adetailer_cfg",
            "adetailer_sampler",
            "adetailer_scheduler",
            "adetailer_hands_steps",
            "adetailer_hands_cfg",
            "adetailer_hands_sampler",
            "adetailer_hands_scheduler",
        )
    },
}

#: (leg, stage) the leg refuses as a whole -> words of the refusal that name the stage or what the leg does run.
REFUSED_STAGES: Mapping[tuple[str, str], str] = {
    ("sdxl-comfyui", "upscale"): "supports only txt2img, img2img and adetailer",
    ("klein4b-forge", "adetailer"): "no ADetailer",
    ("klein4b-forge", "img2img"): "'img2img'] is not supported",
    ("klein4b-forge", "upscale"): "upscale or multi-reference",
    ("klein4b-comfyui", "img2img"): "supports only txt2img",
    ("klein4b-comfyui", "upscale"): "supports only txt2img",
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
    for stage in STAGES:
        found |= set(_stage_settings(stage, tmp_path))
    assert not {path for path in STAGE_CHANGES if not path.startswith("pipeline.")} - found
    assert not {path for _leg, path in KNOWN_GAPS} - found
    assert {leg for leg, _path in KNOWN_GAPS} <= {leg.name for leg in LEGS}


# --- Slice B: the face pass, picture to picture and upscaling --------------------------------------------------------


class _PictureClient(face.Client):
    """The face pass tests' fake ComfyUI, for a job that draws its own picture first."""

    def __init__(self, size: tuple[int, int], info: Mapping[str, Any]) -> None:
        super().__init__()
        self.size = size
        self.info.update(info)
        self.uploaded: list[tuple[str, str]] = []

    def upload_image(self, path: Any, *, expected_sha256: str | None = None) -> dict:
        answer = super().upload_image(path, expected_sha256=expected_sha256)
        # The saved files carry the job's own times, so a picture is compared by its pixels.
        pixels = hashlib.sha256(self.pictures[Path(path).name].tobytes()).hexdigest()
        self.uploaded.append((Path(path).name, pixels))
        return answer

    def sent(self, graphs: list[Any]) -> list[Any]:
        text = json.dumps(graphs)
        for name, pixels in self.uploaded:
            text = text.replace(name, pixels)
        return [*json.loads(text), *[pixels for _name, pixels in self.uploaded]]

    def download_view(self, filename: str, destination: Any, **kw: Any) -> Path:
        graph = self.payloads[-1]["prompt"]
        if "40" in graph:
            return super().download_view(filename, destination, **kw)
        if "ImageUpscaleWithModel" in {node["class_type"] for node in graph.values()}:
            self.image_size = (1024, 1024)  # the eye repair's enlarged square
            return super(face.Client, self).download_view(filename, destination, **kw)
        self.image_size = self.size
        return super(face.Client, self).download_view(filename, destination, **kw)


#: Three of each, of different sizes and sureness, so that every setting that sorts or drops them has an effect. The most
#: sure of a kind is the smallest one.
FACES_FOUND = face.THREE
HANDS_FOUND = [
    Detection((300.0, 560.0, 400.0, 660.0), 0.9),
    Detection((500.0, 600.0, 630.0, 730.0), 0.7),
    Detection((700.0, 550.0, 820.0, 660.0), 0.5),
]


def _detecting(backend: Any) -> list[Any]:
    """The same faces and hands in every picture; returns what the backend asks its detectors."""

    asked: list[Any] = []

    def load(model: str) -> Any:
        def detect(_rgb: Any, confidence: float) -> Any:
            asked.append({"detector": model, "confidence": confidence})
            return HANDS_FOUND if model.startswith("hand") else FACES_FOUND

        return SimpleNamespace(spec=load_specs().get(model, load_specs()[face.FACE]), detect=detect)

    backend._face_detector_loader = load
    return asked


def _comfy_sdxl_pictures(
    record: Any, tmp_path: Path, _monkeypatch: pytest.MonkeyPatch
) -> list[Any]:
    size = (record.config["width"], record.config["height"])
    client = _PictureClient(size, sdxl_variation._client().info)
    client.info.update(eyes.UPSCALE_NODES)
    backend, _, manager, _ = sdxl.make_backend(tmp_path, Models(tmp_path), client)
    manager.launched_owned_nodes = load_owned_nodes()
    asked = _detecting(backend)
    backend._find_eyes = lambda _picture: [eyes.LEFT]
    backend._find_eye_upscaler = lambda: Upscaler(eyes.UPSCALER, __file__)
    # What goes to the engine (graphs, uploaded pictures and masks) and to the app's own detectors.
    graphs = _run(record, tmp_path, backend, client, Pipeline(Mock(), Mock()))
    return [*client.sent(graphs), *asked]


def _comfy_klein_pictures(
    record: Any, tmp_path: Path, _monkeypatch: pytest.MonkeyPatch
) -> list[Any]:
    size = (record.config["width"], record.config["height"])
    nodes = {name for graph in KLEIN_FACE_REDRAW.values() for name in graph.required_node_classes}
    info = {name: {"input": {"required": {}}} for name in nodes}
    client = _PictureClient(size, {**info, **klein_variation._with_node(nag_info())})
    client.stats = system_stats()
    client.get_system_stats = lambda: system_stats()
    backend, manager = klein.make_backend(tmp_path, client)
    manager.launched_owned_nodes = load_owned_nodes()
    asked = _detecting(backend)
    graphs = _run(record, tmp_path, backend, client, Pipeline(Mock(), Mock()))
    return [*client.sent(graphs), *asked]


def _forge_pictures(record: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    if refusal := eye_repair_refusal(record):
        raise ValueError(refusal)  # as the queue's own check does before Forge is asked
    loads: list[Any] = []
    return [*_forge(record, tmp_path, monkeypatch, loads), *loads]


#: The same legs, keeping also what a later stage hands the engine outside its requests.
_PICTURES = {"sdxl-comfyui": _comfy_sdxl_pictures, "klein4b-comfyui": _comfy_klein_pictures}
PICTURE_LEGS = {
    leg.name: replace(leg, send=_PICTURES.get(leg.name, _forge_pictures)) for leg in LEGS
}


STAGES = ("adetailer", "img2img", "upscale")
#: What makes the stage run, as the pack's stage card saves it.
STAGE_BASE: Mapping[str, Mapping[str, Any]] = {
    "adetailer": {
        "pipeline.adetailer_enabled": True,
        "adetailer.enabled": True,
        "adetailer.adetailer_enabled": True,
        "adetailer.enable_face_pass": True,
        "adetailer.enable_hands_pass": True,
        "adetailer.ad_hands_enabled": True,
        "adetailer.adetailer_hands_sampler": "Euler a",
    },
    "img2img": {"pipeline.img2img_enabled": True},
    "upscale": {"pipeline.upscale_enabled": True},
}
CARDS = {
    "adetailer": ADetailerStageCardV2._raw_config,
    "img2img": AdvancedImg2ImgStageCardV2.to_config_dict,
    "upscale": AdvancedUpscaleStageCardV2.to_config_dict,
}
#: EYE-REPAIR-PASS: the card saves these only when they are on or changed, so its code does not list them.
EYES_ON = {f"adetailer.{eye_repair.KEY}": True}
EYE_CHANGES: Mapping[str, Change] = {
    f"adetailer.{eye_repair.KEY}": Change(True, words="repair eyes"),
    f"adetailer.{eye_repair.STRENGTH_KEY}": Change(0.35, EYES_ON, "repair eyes"),
    f"adetailer.{eye_repair.PROMPT_KEY}": Change("green eyes", EYES_ON, "repair eyes"),
    f"adetailer.{eye_repair.NEGATIVE_KEY}": Change("red eyes", EYES_ON, "repair eyes"),
}
REDRAW = {"upscale.upscale_mode": "img2img"}  # the card greys these out in the other modes
#: Another value for a card control (named by its first key) or for a setting only the configuration has.
STAGE_CHANGES: Mapping[str, Change] = {
    **EYE_CHANGES,
    "adetailer.adetailer_checkpoint_model": Change("other.safetensors", words="checkpoint"),
    "adetailer.adetailer_model": Change("face_yolov8s.pt", words="detector"),
    "adetailer.adetailer_confidence": Change(0.5),
    "adetailer.mask_blur": Change(9),
    "adetailer.mask_merge_mode": Change("Merge"),
    "adetailer.adetailer_steps": Change(33),
    "adetailer.adetailer_cfg": Change(4.5),
    "adetailer.adetailer_sampler": Change("Euler"),
    "adetailer.adetailer_scheduler": Change("Karras"),
    "adetailer.adetailer_denoise": Change(0.55),
    "adetailer.adetailer_prompt": Change("a calm face"),
    "adetailer.adetailer_negative_prompt": Change("blurry"),
    "adetailer.ad_inpaint_only_masked": Change(False, words="whole picture"),
    "adetailer.ad_inpaint_only_masked_padding": Change(48),
    "adetailer.ad_use_inpaint_width_height": Change(True),
    "adetailer.ad_inpaint_width": Change(768, {"adetailer.ad_use_inpaint_width_height": True}),
    "adetailer.ad_inpaint_height": Change(768, {"adetailer.ad_use_inpaint_width_height": True}),
    "adetailer.mask_filter_method": Change("Confidence", {"adetailer.mask_k_largest": 1}),
    "adetailer.mask_k_largest": Change(1),
    "adetailer.mask_min_ratio": Change(0.017),
    "adetailer.mask_max_ratio": Change(0.02),
    "adetailer.mask_dilate_erode": Change(9),
    "adetailer.enable_face_pass": Change(False),
    "adetailer.adetailer_hands_model": Change("hand_yolov8s.pt", words="detector"),
    "adetailer.enable_hands_pass": Change(False),
    "adetailer.adetailer_hands_confidence": Change(0.5),
    "adetailer.ad_hands_mask_filter_method": Change("Confidence", {"adetailer.ad_hands_mask_k": 1}),
    "adetailer.ad_hands_mask_k": Change(2),
    "adetailer.ad_hands_mask_min_ratio": Change(0.01),
    "adetailer.ad_hands_mask_max_ratio": Change(0.012),
    "adetailer.ad_hands_dilate_erode": Change(9),
    "adetailer.ad_hands_mask_blur": Change(9),
    "adetailer.ad_hands_mask_merge_invert": Change("Merge"),
    "adetailer.ad_hands_padding": Change(48),
    "adetailer.ad_hands_inpaint_only_masked": Change(False, words="whole picture"),
    "adetailer.ad_hands_use_inpaint_width_height": Change(True),
    "adetailer.ad_hands_inpaint_width": Change(
        768, {"adetailer.ad_hands_use_inpaint_width_height": True}
    ),
    "adetailer.ad_hands_inpaint_height": Change(
        768, {"adetailer.ad_hands_use_inpaint_width_height": True}
    ),
    "adetailer.adetailer_hands_steps": Change(20),
    "adetailer.adetailer_hands_cfg": Change(4.5),
    "adetailer.adetailer_hands_denoise": Change(0.55),
    "adetailer.adetailer_hands_sampler": Change("Euler"),
    "adetailer.adetailer_hands_scheduler": Change("Karras"),
    "adetailer.adetailer_hands_prompt": Change("a calm hand"),
    "adetailer.adetailer_hands_negative_prompt": Change("six fingers"),
    "img2img.model": Change("other.safetensors"),
    "img2img.vae": Change(sdxl.VAE),
    "img2img.sampler_name": Change("Heun", words="sampler"),
    "img2img.steps": Change(22),
    "img2img.cfg_scale": Change(4.5, words="cfg"),
    "img2img.denoising_strength": Change(0.55),
    "img2img.width": Change(768),
    "img2img.height": Change(768),
    "img2img.mask_mode": Change("inpaint"),
    "img2img.scheduler": Change("Karras"),
    "img2img.seed": Change(9),
    "img2img.clip_skip": Change(1),
    "img2img.hypernetwork": Change("some_hypernetwork"),
    "img2img.hypernetwork_strength": Change(0.5, {"img2img.hypernetwork": "some_hypernetwork"}),
    "img2img.negative_adjust": Change("fog"),
    "img2img.prompt_adjust": Change("mist"),
    "upscale.upscaler": Change("R-ESRGAN 4x+"),
    "upscale.upscale_mode": Change("img2img"),
    "upscale.steps": Change(33, REDRAW),
    "upscale.denoising_strength": Change(0.55, REDRAW),
    "upscale.upscaling_resize": Change(3.0),
    "upscale.tile_size": Change(384),
    "upscale.face_restore": Change(True),
    "upscale.face_restore_method": Change("GFPGAN", {"upscale.face_restore": True}),
    "upscale.sampler_name": Change("Heun", REDRAW),
    "upscale.scheduler": Change("Karras", REDRAW),
    # The job's negative already has the global words; the stage's switch shows only when text to picture's is off.
    "pipeline.apply_global_negative_upscale": Change(
        False, {**REDRAW, "pipeline.apply_global_negative_txt2img": False}
    ),
}


def _stage_settings(stage: str, tmp_path: Path) -> dict[str, tuple[str, ...]]:
    """Setting -> every key that holds it: the card's controls, then the settings only the configuration has."""

    found = {
        f"{stage}.{keys[0]}": tuple(f"{stage}.{key}" for key in keys)
        for keys in card_controls(CARDS[stage])
    }
    if stage == "adetailer":
        found.update({path: (path,) for path in EYE_CHANGES})
    held = {key for keys in found.values() for key in keys}
    own = (f"{stage}.", f"pipeline.{stage}_enabled", f"pipeline.apply_global_negative_{stage}")
    for path in settings(tmp_path):
        if path.startswith(own) and path not in held:
            found[path] = (path,)
    return found


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("name", list(PICTURE_LEGS))
def test_every_stage_setting_is_sent_refused_or_named(
    name: str, stage: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    leg = PICTURE_LEGS[name]
    stage_base = {**BASE, **leg.base, **STAGE_BASE[stage]}
    if (name, stage) == ("klein4b-comfyui", "adetailer"):
        stage_base[f"adetailer.{klein_face_pass.KEY}"] = True
    plain = look(leg, {}, stage_base, tmp_path / "plain", monkeypatch)
    refused = REFUSED_STAGES.get((name, stage))
    if refused:
        assert refused in plain.refusal, plain.refusal or "runs now; take it out of REFUSED_STAGES"
        return
    assert not plain.refusal and plain.requests
    seen: dict[str, Any] = {}
    faults: list[str] = []
    for number, (path, keys) in enumerate(sorted(_stage_settings(stage, tmp_path).items())):
        change = STAGE_CHANGES.get(path)
        given = {**stage_base, **(change.given if change else {})}
        if change is None:
            change = Change(changed_value(given.get(path, settings(tmp_path).get(path))))
        if change.value is None:
            faults.append(f"{path}: new setting; say in STAGE_CHANGES what another value of it is")
            continue
        key = repr(sorted(given.items()))
        if key not in seen:
            seen[key] = look(leg, {}, given, tmp_path / f"base-{number}", monkeypatch)
        changes = dict.fromkeys(keys, change.value)
        changed = look(leg, changes, given, tmp_path / f"job-{number}", monkeypatch)
        result = outcome(path, seen[key], changed, change.words)
        gap = KNOWN_GAPS.get((name, path))
        if result is Outcome.DROPPED and gap is None:
            why = seen[key].refusal or changed.refusal or "not in the request, nothing said"
            faults.append(f"{path}: dropped ({why})")
        elif result is not Outcome.DROPPED and gap is not None:
            faults.append(f"{path}: {result.value} now; take it out of KNOWN_GAPS")
    assert not faults, f"{name} {stage}:\n" + "\n".join(faults)


# --- Slice B: edits --------------------------------------------------------------------------------------------------

#: Another value for each setting of a painted edit. The instruction edits (Klein, Qwen, Ideogram) run a fixed recipe.
EDIT_CHANGES: Mapping[str, Any] = {
    "mask_blur": 9,
    "inpaint_full_res": False,
    "inpaint_full_res_padding": 64,
    "inpainting_fill": 2,
    "inpainting_mask_invert": True,
    "img2img.steps": 33,
    "img2img.cfg_scale": 4.5,
    "img2img.denoising_strength": 0.55,
    "img2img.sampler_name": "Heun",
    "img2img.scheduler": "Exponential",
    "img2img.width": 768,
    "img2img.height": 768,
}


def _painted_edit(tmp_path: Path, backend_id: str, changes: Mapping[str, Any]) -> Any:
    """The job Review makes for one painted edit, with ``changes``."""

    picture, mask = tmp_path / "picture.png", tmp_path / "mask.png"
    for path in (picture, mask):
        path.write_bytes(png_bytes(64, 64))
    section = {"width": 512, "height": 512, "steps": 20, "denoising_strength": 0.4}
    spec: dict[str, Any] = {"mask_image_path": str(mask)}
    for name, value in changes.items():
        if name.startswith("img2img."):
            section[name.removeprefix("img2img.")] = value
        else:
            spec[name] = value
    plan = ReprocessJobBuilder(
        time_fn=lambda: 1.0, id_fn=lambda: "edit"
    ).build_grouped_reprocess_jobs(
        items=[
            ReprocessSourceItem(
                str(picture),
                prompt="a red door",
                model=sdxl.CKPT,
                image_edit=ImageEditSpec(**spec),
                engine_named=True,
                config={"backend_options": {"image": {"backend_id": backend_id}}},
            )
        ],
        stages=["img2img"],
        fallback_config={"img2img": section},
        output_dir=str(tmp_path / "output"),
    )
    (record,) = plan.jobs
    return record


def test_every_painted_edit_setting_is_listed() -> None:
    own = {item.name for item in fields(ImageEditSpec)}
    assert own - {"mask_image_path", "operation", "metadata"} <= set(EDIT_CHANGES)


def test_every_painted_edit_setting_is_sent_on_forge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def send(folder: str, changes: Mapping[str, Any]) -> list[Any]:
        (tmp_path / folder).mkdir()
        record = _painted_edit(tmp_path / folder, FORGE, changes)
        return requests_of(record.to_dict(), tmp_path / folder, monkeypatch)

    plain = send("plain", {})
    dropped = [name for name, value in EDIT_CHANGES.items() if send(name, {name: value}) == plain]
    assert plain and not dropped


def test_a_painted_edit_on_comfyui_is_refused_by_name(tmp_path: Path) -> None:
    with pytest.raises(Exception, match="cannot do this on an existing picture: image to image"):
        _painted_edit(tmp_path, COMFY, {})
