"""A plain checkpoint recipe in the batch inbox: every setting it names is in the job, or the batch is refused."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.app.batch_inbox import parse_batch_bytes
from src.app.batch_inbox.planning import ImageRecipePlanner
from src.generation_profiles.contract import RECIPE_FLOW_SHIFT
from src.generation_profiles.extras import RecipeExtras
from src.image_backends import forge_flux1_profile as flux1
from src.image_backends.comfy_qwen_image_catalog import QWEN_IMAGE_21_PROFILE_V3 as QWEN
from src.pipeline import image_edit_inputs

PLAIN = "juggernaut.safetensors"
DEV = "flux1-dev-Q4_K_S.gguf"
SCHNELL = "flux1-schnell-Q4_K_S.gguf"


@pytest.fixture(autouse=True)
def _flux_variants_without_model_files() -> Any:
    variants = {
        DEV: (flux1.FLUX1_DEV_PROFILE_V1.transformer_variant, False),
        SCHNELL: (flux1.FLUX1_SCHNELL_PROFILE_V3.transformer_variant, False),
    }
    previous = flux1.install_variant_lookup(variants.get)
    yield
    flux1.install_variant_lookup(previous)


def recipe(
    model: str = PLAIN,
    *,
    flow_shift: float | None = None,
    extras: RecipeExtras | None = None,
    phone_values: dict[str, Any] | None = None,
    **settings: Any,
) -> Any:
    return SimpleNamespace(
        model=SimpleNamespace(kind="model", display_name=model),
        settings=settings,
        phone_values=phone_values or {},
        flow_shift=flow_shift,
        extras=extras or RecipeExtras(),
    )


def plan(inbox: Any, saved: Any, **intent: Any) -> Any:
    batch = inbox.batch(intents=[inbox.recipe(**intent)])
    parsed = parse_batch_bytes(inbox.encode(batch), source_roots=[inbox.root])
    planner = ImageRecipePlanner(
        lambda name, revision: saved,
        lambda: [saved.model.display_name],
        output_dir=lambda: str(inbox.root / "out"),
    )
    (record,) = planner.plan(parsed, 0, parsed.intents[0])
    return record


def own_settings(profile: Any) -> dict[str, Any]:
    width, height = profile.geometries[0]
    return {
        "sampler_name": profile.sampler,
        "scheduler": profile.scheduler,
        "steps": profile.steps,
        "cfg_scale": profile.cfg_scale,
        "width": width,
        "height": height,
    }


MODELS = [
    pytest.param(QWEN.model_name, QWEN, id="qwen-image"),
    pytest.param(DEV, flux1.FLUX1_DEV_PROFILE_V1, id="flux1-dev"),
    pytest.param(SCHNELL, flux1.FLUX1_SCHNELL_PROFILE_V3, id="flux1-schnell"),
]


@pytest.mark.parametrize(("model", "profile"), MODELS)
def test_settings_the_model_runs_are_in_the_job(inbox, model, profile) -> None:
    saved = own_settings(profile)

    record = plan(inbox, recipe(model, **saved), seed=7)

    (stage,) = record.stage_chain
    for key in ("sampler_name", "scheduler", "steps", "cfg_scale"):
        assert getattr(stage, key) == saved[key]
    assert (record.config["width"], record.config["height"]) == profile.geometries[0]


@pytest.mark.parametrize(("model", "profile"), MODELS)
@pytest.mark.parametrize(
    ("saved", "words"),
    [
        ({"sampler_name": "DPM++ 2M"}, "(?i)sampler"),
        ({"scheduler": "Karras"}, "(?i)scheduler"),
        ({"cfg_scale": 6.5}, "(?i)cfg"),
        ({"vae": "other.safetensors"}, "(?i)vae"),
        ({"flow_shift": 3.0}, "flow shift"),
    ],
)
def test_a_setting_the_model_would_not_run_is_refused_by_name(
    inbox, model, profile, saved, words
) -> None:
    with pytest.raises(ValueError, match=words):
        plan(inbox, recipe(model, **{**own_settings(profile), **saved}))


@pytest.mark.parametrize(("model", "profile"), MODELS)
def test_added_text_loras_and_a_negative_prompt_are_refused(inbox, model, profile) -> None:
    for extras in (
        RecipeExtras(positive="film grain"),
        RecipeExtras(loras=(("detail", 0.6),)),
    ):
        with pytest.raises(ValueError, match="added prompt text or LoRAs"):
            plan(inbox, recipe(model, extras=extras, **own_settings(profile)))
    with pytest.raises(ValueError, match="(?i)negative"):
        plan(inbox, recipe(model, **own_settings(profile)), negative_prompt="blurry")


def test_an_ordinary_checkpoint_carries_its_flow_shift(inbox) -> None:
    record = plan(inbox, recipe(flow_shift=3.0, steps=20), negative_prompt="blurry")

    assert record.stage_chain[0].extra[RECIPE_FLOW_SHIFT] == 3.0
    assert record.negative_prompt == "blurry"


@pytest.mark.parametrize(
    ("values", "key"),
    [({"denoise": 0.4}, "denoise"), ({"ad_denoise": 0.3}, "ad_denoise")],
)
def test_a_phone_value_the_job_has_no_place_for_is_refused(inbox, values, key) -> None:
    with pytest.raises(ValueError, match=key):
        plan(inbox, recipe(phone_values=values))
    plan(inbox, recipe(phone_values={"adetailer": False}))  # switched off: nothing to lose


def test_an_edit_takes_its_size_from_the_source_and_refuses_what_it_drops(
    inbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        image_edit_inputs, "default_snapshot_root", lambda: inbox.root / "snapshots"
    )
    Image.new("RGB", (768, 768), (40, 90, 140)).save(inbox.source)
    mask = Image.new("L", (768, 768), 0)
    mask.paste(255, (256, 256, 512, 512))
    mask.save(inbox.root / "mask.png")
    edit = {"source": str(inbox.source), "mask": {"path": str(inbox.root / "mask.png")}}
    sized = recipe(steps=20, width=832, height=1216)

    assert plan(inbox, sized, **edit).config["width"] == 768
    with pytest.raises(ValueError, match="width"):
        plan(inbox, sized, width=640, **edit)
    with pytest.raises(ValueError, match="flow shift"):
        plan(inbox, recipe(flow_shift=3.0), source=str(inbox.source))
    with pytest.raises(ValueError, match="denoise"):
        plan(inbox, recipe(phone_values={"denoise": 0.4}), **edit)
    img2img = plan(inbox, recipe(phone_values={"denoise": 0.4}), source=str(inbox.source))
    assert img2img.stage_chain[0].denoising_strength == 0.4
