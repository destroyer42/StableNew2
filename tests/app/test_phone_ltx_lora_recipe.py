"""PHONE-LTX-LORA-RECIPE on the PC: "Save as recipe" from a finished clip keeps the LTX LoRA the clip ran with, or says
why it cannot. Fakes only: the LoRA fit check is an injected resolver (no model file, ComfyUI or GPU)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control import clip_ltx_lora, clips, recipe_forms, recipes
from src.app.phone_control.item_settings import clip_settings
from src.image_backends.forge_klein_lora import KleinLoraDecision, KleinLoraStatus
from src.video.ltx25_loras import LTX_LORAS_KEY, resolve_ltx_loras
from tests.app import test_phone_control_recipes as saved
from tests.app.test_phone_control_clips import LTX_ID, STANDARD_ID
from tests.app.test_phone_item_settings import _clip_job
from tests.helpers.review_gateway_fakes import validate_def

#: The recipe tests' own fixtures.
context, picture, service = saved.context, saved.picture, saved.service

FITS = "style/ltx_look.safetensors"
SHA = "a" * 64
FROZEN = [{"name": FITS, "strength": 0.6, "sha256": SHA}]


def _resolver(sha: str):
    def decide(name: str) -> KleinLoraDecision:
        if FITS.startswith(name):
            return KleinLoraDecision(
                name, KleinLoraStatus.COMPATIBLE, "ok", "embedded_metadata:x", "LTX-2", sha
            )
        return KleinLoraDecision(name, KleinLoraStatus.INCOMPATIBLE, "no such LoRA")

    return lambda spec, slots, _resolver=None: resolve_ltx_loras(spec, slots, decide)


@pytest.fixture(autouse=True)
def _installed(monkeypatch):
    rows = [{"name": FITS, "fits": True, "reason": ""}]
    monkeypatch.setattr(clips, "find_rife_executable", lambda *_args: None)
    monkeypatch.setattr(clip_ltx_lora, "available_ltx_loras", lambda: rows)
    monkeypatch.setattr(clip_ltx_lora, "resolve_ltx_loras", _resolver(SHA))
    monkeypatch.setattr(recipe_forms, "resolve_ltx_loras", _resolver(SHA))


def _ltx_job(**extra: Any) -> dict[str, Any]:
    return _clip_job(workflow_id=LTX_ID, helper_loras=[], **{LTX_LORAS_KEY: FROZEN}, **extra)


def test_more_info_names_the_lora_and_its_recipe_keeps_it() -> None:
    found = clip_settings(_ltx_job())

    validate_def(found, "control_result_item_settings")
    assert found["ltx_lora"] == {"name": FITS, "strength": 0.6}
    values = found["recipe"]["values"]
    assert (values["ltx_lora"], values["ltx_lora_strength"]) == (FITS, 0.6)
    assert "ltx_lora_sha256" not in values  # the PC's own, never the phone's


def test_more_info_says_why_a_changed_lora_is_not_kept(monkeypatch) -> None:
    monkeypatch.setattr(recipe_forms, "resolve_ltx_loras", _resolver("b" * 64))

    found = clip_settings(_ltx_job())

    validate_def(found, "control_result_item_settings")
    assert "has changed since" in found["ltx_lora"]["note"]
    assert "ltx_lora" not in found["recipe"]["values"]


@pytest.mark.parametrize(
    "frozen, workflow, why",
    [
        ([{"name": "gone.safetensors", "strength": 1.0, "sha256": SHA}], LTX_ID, "is not used"),
        (FROZEN, STANDARD_ID, "does not take a LoRA"),
        (FROZEN, "retired_engine_v0", "not an engine this PC offers"),
    ],
)
def test_a_lora_that_cannot_be_kept_says_why(frozen, workflow, why) -> None:
    values, note = recipe_forms.clip_ltx_lora_values(frozen, workflow)

    assert values == {} and why in note


def test_a_clip_without_a_lora_adds_nothing() -> None:
    assert recipe_forms.clip_ltx_lora_values([], LTX_ID) == ({}, "")


def test_a_finished_clips_settings_carry_its_lora(monkeypatch) -> None:
    clip = SimpleNamespace(
        workflow_id=LTX_ID,
        duration_seconds=None,
        preset_id="",
        motion_phrase="",
        ltx_loras=tuple(FROZEN),
    )
    monkeypatch.setattr(clips, "_finished_clip", lambda _context, _path: clip)

    assert recipes._clip(None, Path("walk.mp4"))[LTX_LORAS_KEY] == FROZEN


@pytest.mark.parametrize("sha, kept", [(SHA, True), ("b" * 64, False)])
def test_again_save_as_recipe_keeps_the_clips_lora_or_says_why(
    monkeypatch, service, context, picture, sha, kept
) -> None:
    monkeypatch.setattr(recipe_forms, "resolve_ltx_loras", _resolver(sha))
    monkeypatch.setattr(recipes, "_item_file", lambda _context, _item: Path("walk.mp4"))
    monkeypatch.setattr(
        recipes,
        "_clip",
        lambda _context, _path: {
            "workflow_id": LTX_ID,
            "motion": "she waves",
            LTX_LORAS_KEY: list(FROZEN),
        },
    )
    request = saved._save(**{"for": "rerun_clip", "values": {}, "item": saved._item(picture)})

    compiled = saved._compile(saved._handler(service), context, request)
    compiled.apply("receipt-lora")

    [recipe] = service.video_recipes.list_latest()
    said = " ".join(compiled.lines)
    assert SHA not in said
    if kept:
        assert recipe.values["ltx_lora"] == FITS
        assert recipe.values["ltx_lora_strength"] == 0.6
        assert recipe.values["ltx_lora_sha256"] == SHA
    else:
        assert "ltx_lora" not in recipe.values
        assert "has changed since" in said
