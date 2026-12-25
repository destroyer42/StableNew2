"""ASKED-EQUALS-SENT: every setting a job can carry is sent to the engine, refused, or named as not used.

Slice A: text to picture, SDXL and FLUX.2 Klein 4B, on Forge and on ComfyUI. ``tests/helpers/asked_equals_sent.py`` finds
the settings in the code, so a new one appears here by itself. When it does, this test fails until it is sent, refused or
named; it asks for a line in ``CHANGES`` when nobody can guess another value for it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from src.image_backends import ImageBackendRegistry
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_MODEL_NAME
from src.image_backends.forge_klein_lora import KleinLoraStatus
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1
from src.image_backends.forge_webui_backend import ForgeWebUIImageBackend
from src.pipeline.pipeline_runner import PipelineRunner
from src.pipeline.run_plan import build_run_plan_from_njr
from tests.golden.test_webui_requests_unchanged import requests_of
from tests.helpers.asked_equals_sent import Leg, Outcome, changed_value, look, outcome, settings
from tests.image_backends import test_comfy_klein_profile as klein
from tests.image_backends import test_comfy_sdxl_backend_381 as sdxl
from tests.image_backends.test_comfy_klein_global_negative import nag_info, system_stats
from tests.image_backends.test_comfy_sdxl_embeddings import BAD, GOOD, Models
from tests.pipeline.test_prompt_pack_adaptation_140 import evidence

pytestmark = pytest.mark.usefixtures("isolated_cwd")

LORA = sdxl.LORA.removesuffix(".safetensors")


# --- What the engine gets --------------------------------------------------------------------------------------------


def _forge(record: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    backend = ForgeWebUIImageBackend(lora_resolver=evidence({LORA: KleinLoraStatus.COMPATIBLE}))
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
    return [payload["prompt"] for payload in client.payloads]


def _comfy_sdxl(record: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    monkeypatch.setattr(
        sdxl.model_policy, "RegistryFamilyLookup", lambda *_a, **_k: sdxl.SDXL_LOOKUP
    )
    backend, client, *_ = sdxl.make_backend(tmp_path, Models(tmp_path))
    return _run(record, tmp_path, backend, client)


def _comfy_klein(record: Any, tmp_path: Path, _monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    client = klein.FakeComfyClient(info=nag_info(), stats=system_stats(), image_size=(1024, 1024))
    backend, _manager = klein.make_backend(tmp_path, client)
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
    "global_negative_prompt": "bad hands",
}


@dataclass(frozen=True)
class Change:
    """Another value for a setting. ``given`` holds in both jobs (a setting may matter only beside another one)."""

    value: Any
    given: Mapping[str, Any] = field(default_factory=dict)
    #: The word the app's refusal or notice uses for the setting, when it is not the setting's own name.
    words: str = ""


#: Settings whose other value cannot be guessed from the default, or that need another setting beside them.
CHANGES: Mapping[str, Change] = {
    "txt2img.sampler_name": Change("Heun"),
    "txt2img.scheduler": Change("Karras"),
    "txt2img.vae": Change(sdxl.VAE),
    "txt2img.negative_prompt": Change("crowd", words="negative"),
    "txt2img.hypernetwork": Change("some_hypernetwork"),
    "txt2img.hypernetwork_strength": Change(
        0.5, {"txt2img.hypernetwork": "some_hypernetwork"}, "hypernetwork"
    ),
    "txt2img.styles": Change(["some_style"]),
    "txt2img.subseed": Change(9, {"txt2img.subseed_strength": 0.4}),
    "txt2img.subseed_strength": Change(0.4, {"txt2img.subseed": 9}),
    "txt2img.seed_resize_from_h": Change(512, {"txt2img.seed_resize_from_w": 512}),
    "txt2img.seed_resize_from_w": Change(512, {"txt2img.seed_resize_from_h": 512}),
    "txt2img.restore_faces": Change(True),
    "txt2img.tiling": Change(True),
    "global_positive_prompt": Change("sharp", {"pipeline.apply_global_positive_txt2img": True}),
    "global_negative_prompt": Change("fog", words="global negative"),
    "row.embeddings": Change(((GOOD, 1.0),), words="embeddings"),
    "row.negative_embeddings": Change(((BAD, 1.0),), words="embeddings"),
    "row.lora_tags": Change(((LORA, 0.7),), words="lora"),
    "row.quality_line": Change("sharp focus"),
    "row.subject_template": Change("a stone bridge"),
    "row.negative_phrases": Change(("fog",), words="negative"),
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
    "pipeline.txt2img_enabled": "the stage under test",
    "metadata": "the app's own record",
    "global_prompt_policy_source": "the app's own record",
}

#: (leg, setting) -> why it is lost today. A finding, not a permission: a repair makes the entry fail, and it goes.
KNOWN_GAPS: Mapping[tuple[str, str], str] = {}

FORGE, COMFY = "forge_webui", "comfyui"
LORAS = {"lora_resolver": evidence({LORA: KleinLoraStatus.COMPATIBLE})}
SDXL_RULES = {"model_family_lookup": sdxl.SDXL_LOOKUP, **LORAS}
LEGS = (
    Leg("sdxl-forge", sdxl.CKPT, FORGE, _forge, SDXL_RULES),
    Leg("sdxl-comfyui", sdxl.CKPT, COMFY, _comfy_sdxl, SDXL_RULES),
    Leg("klein4b-forge", KLEIN_PROFILE_V1.transformer.filename, FORGE, _forge, LORAS),
    Leg("klein4b-comfyui", KLEIN_COMFY_MODEL_NAME, COMFY, _comfy_klein, LORAS),
)


def _left_out(path: str) -> bool:
    tables = (*NOT_THIS_SLICE, *NOT_A_PICTURE_SETTING)
    return any(path == key or (key[-1] in "._" and path.startswith(key)) for key in tables)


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
        change = CHANGES.get(path) or Change(changed_value(BASE.get(path, default)))
        if change.value is None:
            faults.append(f"{path}: new setting; say in CHANGES what another value of it is")
            continue
        given = {**BASE, **change.given}
        key = repr(sorted(change.given.items()))
        if key not in seen:
            seen[key] = look(leg, {}, given, tmp_path / f"base-{number}", monkeypatch)
            assert not seen[key].refusal, f"the unchanged job was refused: {seen[key].refusal}"
        changed = look(leg, {path: change.value}, given, tmp_path / f"job-{number}", monkeypatch)
        result = outcome(path, seen[key], changed, change.words)
        gap = KNOWN_GAPS.get((leg.name, path))
        if result is Outcome.DROPPED and gap is None:
            why = changed.refusal or "the request stays the same and the app does not say so"
            faults.append(f"{path}: dropped ({why})")
        elif result is not Outcome.DROPPED and gap is not None:
            faults.append(f"{path}: {result.value} now; take it out of KNOWN_GAPS")
    assert not faults, f"{leg.name}:\n" + "\n".join(faults)


def test_the_tables_name_only_settings_that_exist(tmp_path: Path) -> None:
    found = set(settings(tmp_path))
    assert not set(CHANGES) - found
    assert not {path for _leg, path in KNOWN_GAPS} - found
    assert {leg for leg, _path in KNOWN_GAPS} <= {leg.name for leg in LEGS}
