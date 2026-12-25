"""MODEL-RECIPE-EXTRAS: a saved recipe's prompt text and LoRAs, checked on compiled jobs."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.controller.app_controller_services import pack_model_batch_service as batch
from src.controller.pipeline_controller import PipelineController
from src.controller.recipe_extras_service import RecipeFit, build_lookup, recipe_compile_options
from src.generation_profiles.contract import GenerationProfile, ProfileError
from src.generation_profiles.extras import RecipeExtras, RecipeExtrasError
from src.gui_v2.adaptation_notice import job_notice
from src.pipeline.recipe_extras import (
    AppliedRecipe,
    add_recipe_extras,
    add_to_entry,
    describe_extras,
    record_extras_lines,
)
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from src.pipeline.resolution_layer import PackPromptIntent
from src.prompting.prompt_adaptation import LoraContribution
from src.utils.lora_scanner import LoRAResource
from tests.controller.test_generation_profile_controller_630 import FakeHost, FakePanel
from tests.controller.test_pack_model_batch_n5 import Harness, _write_native_pack
from tests.generation_profiles.test_profile_service import (
    KLEIN,
    OTHER_SDXL,
    SDXL_MODEL,
    WORKING,
    _service,
)

EXTRAS = RecipeExtras("golden light, a castle on a hill", "blurry", (("detail", 0.6),))


def _resource(name: str) -> LoRAResource:
    return LoRAResource(name, Path("/unused") / f"{name}.safetensors", 12, [], "none")


def _fit(*names: str) -> RecipeFit:
    found = {name: _resource(name) for name in names}
    return RecipeFit(scan=lambda: (found, SimpleNamespace(records_for=lambda _kind: ())))


def _saved(tmp_path: Path, extras: RecipeExtras | None = EXTRAS) -> Any:
    service = _service(tmp_path)
    profile = service.save_custom("Glow", SDXL_MODEL, WORKING, extras=extras)
    service.set_favorite(SDXL_MODEL, profile.ref)
    return service


def _entries(harness: Harness, model: str) -> list[Any]:
    captured: list[Any] = []
    request = batch.BatchRequest("x", ("castles",), (model,))
    harness.plan(request, lambda entries, **_fit: captured.extend(entries) or [])
    assert captured
    return captured


def _compile(harness: Harness, model: str = SDXL_MODEL, lookup: Any = None) -> Any:
    (record,) = harness.builder.build_jobs(_entries(harness, model), recipe_extras=lookup)
    return record


def _app(lookup: Any) -> Any:
    return SimpleNamespace(generation_profiles=SimpleNamespace(recipe_extras_lookup=lookup))


def _loras(record: Any) -> list[tuple[str, float]]:
    return [(tag.name, tag.weight) for tag in record.lora_tags]


# ---- the saved file


def test_old_recipes_load_and_are_written_as_before(tmp_path: Path):
    plain = _service(tmp_path).save_custom("Plain", SDXL_MODEL, WORKING).to_dict()
    assert plain["schema_version"] == 1 and "extras" not in plain
    assert not GenerationProfile.from_dict(plain).extras


def test_extras_are_a_new_schema_and_survive_a_settings_only_save(tmp_path: Path):
    service = _saved(tmp_path)
    ref = service.recipe_in_use(SDXL_MODEL).ref
    data = json.loads(json.dumps(service.recipe_in_use(SDXL_MODEL).to_dict()))
    assert data["schema_version"] == 2  # an older app: "unsupported profile schema 2"
    assert GenerationProfile.from_dict(data).extras == EXTRAS
    with pytest.raises(ProfileError):
        GenerationProfile.from_dict({**data, "schema_version": 1})

    updated = service.save_custom("", SDXL_MODEL, {**WORKING, "steps": 12}, update_ref=ref)
    assert updated.extras == EXTRAS and updated.settings["steps"] == 12
    cleared = service.save_custom(
        "", SDXL_MODEL, WORKING, update_ref=updated.ref, extras=RecipeExtras()
    )
    assert cleared.schema_version == 1 and not cleared.extras


@pytest.mark.parametrize(
    "bad",
    [
        {"loras": (("a", 9.0),)},
        {"loras": (("a", 1.0), ("A", 0.5))},
        {"loras": (("a", float("nan")),)},
        {"positive": "x <lora:a:1>"},
    ],
)
def test_unusable_extras_are_refused(bad: dict[str, Any]):
    with pytest.raises(RecipeExtrasError):
        RecipeExtras(**bad)


# ---- compiled jobs


def test_the_extras_are_added_once_and_frozen_in_the_job(tmp_path: Path):
    lookup = build_lookup(_saved(tmp_path), _fit("detail"))
    harness = Harness(tmp_path)
    plain, record = _compile(harness), _compile(harness, lookup=lookup)

    assert "golden light" in record.positive_prompt
    assert record.positive_prompt.count("a castle on a hill") == plain.positive_prompt.count(
        "a castle on a hill"
    )
    assert "blurry" in record.negative_prompt
    assert _loras(record) == [*_loras(plain), ("detail", 0.6)]
    (line,) = record_extras_lines(record)
    assert "golden light" in line and "blurry" in line and "LoRA detail at 0.6" in line


def test_app_wide_text_stays_and_a_repeat_is_not_added_twice(tmp_path: Path):
    harness = Harness(tmp_path)
    policy = {
        "positive_enabled": True,
        "positive_text": "golden light",
        "negative_enabled": True,
        "negative_text": "blurry, watermark",
    }
    pipeline = SimpleNamespace(get_current_global_prompt_policy=lambda: policy)
    from src.controller.global_prompt_policy_service import overlay_current_policy

    entries = overlay_current_policy(pipeline, _entries(harness, SDXL_MODEL))
    lookup = build_lookup(_saved(tmp_path), _fit("detail"))
    (record,) = harness.builder.build_jobs(entries, recipe_extras=lookup)
    assert record.negative_prompt.count("blurry") == 1 and "watermark" in record.negative_prompt
    assert "golden light" not in record.positive_prompt  # the app-wide text brings it at run time


def test_the_recipes_lora_strength_wins_and_preview_says_so(tmp_path: Path):
    harness = Harness(tmp_path)
    _write_native_pack(harness.packs["castles"].path, text="a castle on a hill\n<lora:Detail:0.3>")
    record = _compile(harness, lookup=build_lookup(_saved(tmp_path), _fit("detail")))
    assert record.positive_prompt.lower().count("<lora:detail") == 1
    assert "<lora:Detail:0.6>" in record.positive_prompt
    (line,) = [line for line in record_extras_lines(record) if "instead of" in line]
    assert line == "LoRA Detail runs at the recipe's 0.6 instead of the PromptPack's 0.3."


@pytest.mark.parametrize("tag", ["<lora:Detail>", "<lora:Detail:0.3>", "<lora:DETAIL:0.3:0.2>"])
def test_a_lora_typed_into_the_packs_words_gets_the_recipes_strength(tag: str):
    recipe = AppliedRecipe("Mine", {}, RecipeExtras(loras=(("detail", 0.6),)))
    typed = PackPromptIntent(quality="", subject=f"a hill {tag} <lora:other:0.4>")
    changed, note = add_recipe_extras(typed, recipe)
    assert ":0.6" in changed.subject and "<lora:other:0.4>" in changed.subject
    assert changed.loras == () and note["loras"] == [] and len(note["loras_replaced"]) == 1


def test_a_lora_in_the_packs_list_keeps_its_place_and_takes_the_recipes_strength():
    recipe = AppliedRecipe("Mine", {}, RecipeExtras(loras=(("detail", 0.6),)))
    listed = PackPromptIntent(
        quality="",
        subject="a hill",
        loras=(LoraContribution("Detail", 0.3, "pack"), LoraContribution("other", 0.4, "pack")),
    )
    changed, _note = add_recipe_extras(listed, recipe)
    assert [(lora.name, lora.weight, lora.kind) for lora in changed.loras] == [
        ("Detail", 0.6, "pack"),
        ("other", 0.4, "pack"),
    ]
    same, note = add_recipe_extras(changed, recipe)
    assert same == changed and note["loras_replaced"] == []


def test_a_job_made_before_the_rule_changed_still_says_what_it_did():
    lines = describe_extras({"recipe": "R", "pack_loras_kept": ["a"]})
    assert any("the pack's strength is kept" in line for line in lines)


def test_without_extras_the_job_is_exactly_the_same(tmp_path: Path):
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    harness, other = Harness(tmp_path / "a"), Harness(tmp_path / "b")
    lookup = build_lookup(_saved(tmp_path, None), _fit())
    for model in (SDXL_MODEL, OTHER_SDXL):
        plain, record = _compile(harness, model), _compile(other, model, lookup)
        assert json.dumps(record.to_dict(), sort_keys=True, default=str).replace(
            json.dumps(str(tmp_path / "b"))[1:-1], json.dumps(str(tmp_path / "a"))[1:-1]
        ) == json.dumps(plain.to_dict(), sort_keys=True, default=str)


def test_a_learning_trial_gets_no_extras():
    asked: list[str] = []
    intent: Any = object()
    metadata: dict[str, Any] = {}
    lookup: Any = asked.append
    assert add_to_entry(lookup, "learning_x", SDXL_MODEL, intent, metadata, tuple) is intent  # type: ignore[arg-type]
    assert asked == [] and metadata == {}


def test_preview_shows_the_note_and_a_replayed_job_is_unchanged(tmp_path: Path):
    record = _compile(Harness(tmp_path), lookup=build_lookup(_saved(tmp_path), _fit("detail")))
    assert "Recipe 'Glow' added" in job_notice(record)
    again = compile_replay_intent(ReplayIntent(record))
    assert again.positive_prompt == record.positive_prompt
    assert again.negative_prompt == record.negative_prompt
    assert _loras(again) == _loras(record)


# ---- the three ways a job starts


@pytest.mark.parametrize("off", [False, True])
def test_add_to_job_and_the_phone_use_the_switch(tmp_path: Path, off: bool):
    """Add to Job and a phone pack run compile through ``_build_njrs_from_pack_bundle``."""

    harness = Harness(tmp_path)
    lookup = build_lookup(_saved(tmp_path), _fit("detail"))
    pipeline = object.__new__(PipelineController)
    pipeline._get_prompt_pack_builder = lambda: harness.builder
    switch = {"on": True}
    pipeline._app_controller = _app(
        lambda enabled=None: lookup if (switch["on"] if enabled is None else enabled) else None
    )
    entries = _entries(harness, SDXL_MODEL)
    (by_run,) = pipeline._build_njrs_from_pack_bundle(entries, (("recipe_extras", not off),))
    switch["on"] = not off
    (by_switch,) = pipeline._build_njrs_from_pack_bundle(entries)
    for record in (by_run, by_switch):
        assert ("detail" in dict(_loras(record))) is not off


@pytest.mark.parametrize("use_recipes", [False, True])
@pytest.mark.parametrize("extras", [False, True])
def test_a_batch_adds_them_whichever_settings_it_uses(
    tmp_path: Path, use_recipes: bool, extras: bool
):
    harness = Harness(tmp_path)
    lookup = build_lookup(_saved(tmp_path), _fit("detail"))
    pipeline = SimpleNamespace(_app_controller=_app(lambda on: lookup if on else None))
    options = recipe_compile_options(pipeline, extras)
    request = batch.BatchRequest(
        "b", ("castles",), (SDXL_MODEL,), use_recipes=use_recipes, use_recipe_extras=extras
    )
    plan = harness.plan(
        request, lambda entries, **fit: harness.builder.build_jobs(entries, **options, **fit)
    )
    (record,) = plan.cells[0].records
    assert ("detail" in dict(_loras(record))) is extras
    text = "\n".join(plan.summary_lines())
    assert ("Recipe 'Glow' added" in text) is extras
    assert ("are off for this batch" in text) is not extras


# ---- refusals and the editor


def test_a_missing_lora_is_refused_before_queueing(tmp_path: Path):
    harness = Harness(tmp_path)
    lookup = build_lookup(_saved(tmp_path), _fit())
    with pytest.raises(RecipeExtrasError, match="'detail' was not found"):
        _compile(harness, lookup=lookup)
    plan = harness.plan(
        batch.BatchRequest("b", ("castles",), (SDXL_MODEL,)),
        lambda entries, **fit: harness.builder.build_jobs(entries, recipe_extras=lookup, **fit),
    )
    assert "was not found" in plan.cells[0].problem


def test_a_lora_that_does_not_fit_an_exact_model_is_refused():
    (problem,) = _fit("detail").problems(KLEIN, RecipeExtras(loras=(("detail", 1.0),)))
    assert "does not fit this model" in problem


def test_the_editor_copies_a_research_recipe_and_then_edits_it(tmp_path: Path):
    panel = FakePanel()
    host = FakeHost(panel, tmp_path)
    controller = host.profiles
    controller._recipe_fit = _fit("detail")
    controller.on_model_chosen(SDXL_MODEL)
    controller.working_values = lambda: {**WORKING, "model": SDXL_MODEL}  # type: ignore[method-assign]
    edit = controller.recipe_edit()
    assert edit is not None and not edit.update
    ref = controller.state().selected
    ok, message = controller.on_save_recipe_extras(
        edit, ref, "Mine", RecipeExtras(loras=(("gone", 1.0),))
    )
    assert not ok and "'gone' was not found" in message
    ok, message = controller.on_save_recipe_extras(edit, ref, "Mine", EXTRAS)
    assert ok, message

    edit = controller.recipe_edit()
    assert edit is not None and edit.update and edit.extras == EXTRAS
    ok, message = controller.on_save_recipe_extras(
        edit, controller.state().selected, "Mine", replace(EXTRAS, negative="")
    )
    assert ok, message
    recipe = controller.service.recipe_in_use(SDXL_MODEL)
    assert recipe.revision == 2 and recipe.extras.negative == ""
    controller.set_recipe_extras_enabled(False)
    assert controller.recipe_extras_lookup() is None
    assert controller.recipe_extras_lookup(True) is not None


def test_add_to_job_leaves_out_what_the_model_cannot_use_and_preview_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """PHONE-SINGLE-LORA-FILTER: the PC's Add to Job uses the pack runs' filter."""

    from src.controller.app_controller_services import add_to_job_extras
    from src.pipeline.batch_extras_fit import ExtrasFit

    harness = Harness(tmp_path)
    _write_native_pack(
        harness.packs["castles"].path, text="a castle on a hill", loras=[["made_up_style", 0.8]]
    )
    pipeline = object.__new__(PipelineController)
    pipeline._get_prompt_pack_builder = lambda: harness.builder
    pipeline._app_controller = _app(lambda enabled=None: None)
    entries = _entries(harness, SDXL_MODEL)

    (kept,) = pipeline._build_njrs_from_pack_bundle(entries)
    assert dict(_loras(kept)) == {"made_up_style": 0.8}
    assert "Left out" not in job_notice(kept)

    monkeypatch.setattr(
        add_to_job_extras, "run_extras_fit", lambda _context, _model: ExtrasFit("z_image")
    )
    (filtered,) = pipeline._build_njrs_from_pack_bundle(entries)
    assert _loras(filtered) == []
    assert "<lora:" not in filtered.positive_prompt
    assert "made_up_style" in job_notice(filtered)


def test_add_to_job_names_a_lora_that_is_not_on_the_pc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """LORA-FITS-LEFT: Forge would skip it without a word."""

    from src.controller.app_controller_services import pack_run_settings
    from src.pipeline.batch_extras_fit import NOT_ON_PC

    monkeypatch.setattr(pack_run_settings, "MissingLoras", lambda: {"gone_style"}.__contains__)
    monkeypatch.setattr(pack_run_settings, "engine_refuses_missing", lambda *_args: False)
    harness = Harness(tmp_path)
    _write_native_pack(
        harness.packs["castles"].path,
        text="a castle on a hill",
        loras=[["gone_style", 0.8], ["made_up_style", 0.5]],
    )
    pipeline = object.__new__(PipelineController)
    pipeline._get_prompt_pack_builder = lambda: harness.builder
    pipeline._app_controller = _app(lambda enabled=None: None)

    (record,) = pipeline._build_njrs_from_pack_bundle(_entries(harness, SDXL_MODEL))
    assert dict(_loras(record)) == {"made_up_style": 0.5}
    assert "gone_style" in job_notice(record) and NOT_ON_PC in job_notice(record)


@pytest.mark.parametrize("where", ["face_prompt", "app_wide_positive"])
def test_a_missing_lora_outside_the_packs_words_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
):
    """LORA-FITS-2: the ADetailer prompt and the app-wide positive text of a pack run."""

    from src.controller.app_controller_services import pack_run_settings
    from src.pipeline.batch_extras_fit import NOT_ON_PC

    monkeypatch.setattr(pack_run_settings, "MissingLoras", lambda: {"gone_style"}.__contains__)
    monkeypatch.setattr(pack_run_settings, "engine_refuses_missing", lambda *_args: False)
    harness = Harness(tmp_path)
    words = "sharp eyes <lora:gone_style:0.8>"
    face = where == "face_prompt"
    if face:
        base = harness.base.draft_config.base_config
        base["adetailer"] = {**base.get("adetailer", {}), "adetailer_prompt": words}
        harness.base = replace(
            harness.base, stage_flags={**harness.base.stage_flags, "adetailer": True}
        )
    pipeline = object.__new__(PipelineController)
    pipeline._get_prompt_pack_builder = lambda: harness.builder
    pipeline._app_controller = _app(lambda enabled=None: None)
    if not face:
        policy = {
            "positive_enabled": True,
            "positive_text": words,
            "negative_enabled": False,
            "negative_text": "",
        }
        pipeline.get_current_global_prompt_policy = lambda: policy
    entries = _entries(harness, SDXL_MODEL)

    (record,) = pipeline._build_njrs_from_pack_bundle(entries)
    assert "gone_style" in job_notice(record) and NOT_ON_PC in job_notice(record)
    assert "gone_style" not in json.dumps(record.to_queue_snapshot()["normalized_job"]["workload"])
    if not face:
        assert "sharp eyes" in record.positive_prompt
