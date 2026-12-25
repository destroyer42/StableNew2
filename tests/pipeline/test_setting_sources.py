"""UXM-05: the source map names the layer that won, and recording it changes nothing that runs.

The cases and the baseline are in ``tests/helpers/setting_sources_cases.py``; the baseline was written by the code from
before the map existed.
"""

from __future__ import annotations

import json
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.controller.app_controller_services.pack_draft_service import (
    build_pack_config,
    prepare_pack_draft,
)
from src.gui.app_state_v2 import AppStateV2
from src.pipeline.njr_core_v26 import NormalizedJobRecord
from src.pipeline.setting_sources import (
    APP,
    CHANGED,
    DRAWN,
    LEFT_OUT,
    PACK,
    PACK_MODEL,
    PAGE,
    PROGRAM,
    RECIPE,
    RULES,
    TYPED,
    Source,
    SourceCollector,
    SourceTrail,
    finish,
)
from src.utils.file_io import read_prompt_pack
from src.utils.prompt_packs import PromptPackInfo
from tests.helpers.setting_sources_cases import (
    BASELINE,
    CASES,
    FLAGS,
    KLEIN,
    NO_WORDS,
    RANDOMIZER,
    World,
    all_records,
    compile_case,
    frozen,
)
from tests.helpers.setting_sources_cases import (
    PAGE as PAGE_VALUES,
)

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "njr"


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def _sources(world: World, case: str, at_choice: dict[str, Any] | None = None) -> dict[str, Source]:
    """The map of the case's first job."""

    collector = SourceCollector()
    records = compile_case(world, case, trail=SourceTrail(at_choice), setting_sources=collector)
    assert set(collector.jobs) == {record.job_id for record in records}
    return collector.jobs[records[0].job_id]


# -- what runs is unchanged ----------------------------------------------------------------------------------------


def test_every_case_compiles_to_the_records_from_before_the_map(tmp_path: Path) -> None:
    before = json.loads(BASELINE.read_text(encoding="utf-8"))
    after = json.loads(json.dumps(all_records(tmp_path)))

    assert after.keys() == before.keys()
    assert [name for name in before if after[name] != before[name]] == []


@pytest.mark.parametrize("case", CASES)
def test_recording_the_sources_changes_no_record(world: World, tmp_path: Path, case: str) -> None:
    collector = SourceCollector()
    plain = compile_case(world, case)
    recorded = compile_case(world, case, trail=SourceTrail({}), setting_sources=collector)

    assert frozen(recorded, tmp_path) == frozen(plain, tmp_path)
    assert set(collector.jobs) == {record.job_id for record in recorded}
    for record in recorded:
        stored = json.loads(json.dumps(record.to_dict(), default=str))
        assert "setting_sources" not in json.dumps(stored)
        assert _survives(stored, _loaded(stored))


def _loaded(record: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(NormalizedJobRecord.from_dict(record).to_dict(), default=str))


def _survives(stored: Any, loaded: Any) -> bool:
    """Every stored value is still there after loading (which reads an empty text as none)."""

    if isinstance(stored, dict):
        return all(
            name in loaded and _survives(value, loaded[name]) for name, value in stored.items()
        )
    if isinstance(stored, list):
        return len(stored) == len(loaded) and all(map(_survives, stored, loaded))
    return stored == loaded or (stored == "" and loaded is None)


def _stored_records(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        if "job_id" in value and "schema_version" in value and "workload_kind" in value:
            return [value]
        return [found for item in value.values() for found in _stored_records(item)]
    if isinstance(value, list):
        return [found for item in value for found in _stored_records(item)]
    return []


def test_stored_records_still_load_unchanged() -> None:
    stored = [
        record
        for path in sorted(GOLDEN.glob("*.json"))
        for record in _stored_records(json.loads(path.read_text(encoding="utf-8")))
    ]
    assert len(stored) > 20
    for record in stored:
        loaded = _loaded(record)
        assert loaded.keys() == record.keys()
        assert _survives(record, loaded), record["job_id"]
        assert _loaded(loaded) == loaded


# -- one test per layer, weakest first -------------------------------------------------------------------------------


def test_layer_1_the_programs_default(world: World) -> None:
    sources = _sources(world, "defaults")
    assert sources["steps"] == Source(20, PROGRAM)
    assert sources["width"].layer == PROGRAM


def test_layer_2_the_apps_own_setting(world: World) -> None:
    source = _sources(world, "plain")["output_dir"]
    assert source.layer == APP and source.was_layer == ""


def test_layer_3_the_page_supplies_what_the_pack_does_not_say(world: World) -> None:
    trail = SourceTrail()
    draft = world.draft(PAGE_VALUES, False, NO_WORDS)
    build_pack_config(draft, {"pipeline": {}}, dict(FLAGS), dict(RANDOMIZER), trail=trail)

    assert trail.sources["cfg_scale"] == Source(5.5, PAGE)
    assert trail.sources["steps"] == Source(22, PAGE)


def test_layer_4_the_packs_saved_settings(world: World) -> None:
    assert _sources(world, "plain")["steps"] == Source(30, PACK, 22, PAGE)


def test_layer_5_the_packs_settings_for_the_family_and_the_models_recipe(world: World) -> None:
    assert _sources(world, "family")["width"] == Source(896, PACK_MODEL, 832, PACK)
    assert _sources(world, "recommended")["steps"] == Source(25, RECIPE, 30, PACK)


def test_layer_6_the_stage_cards_when_override_is_ticked(world: World) -> None:
    at_choice = {**PAGE_VALUES["txt2img"], "steps": 28}
    sources = _sources(world, "override", at_choice)

    assert sources["steps"] == Source(22, CHANGED, 30, PACK)  # touched since the model was picked
    assert sources["cfg_scale"] == Source(5.5, PAGE, 7.0, PACK)  # as the page had it
    assert _sources(world, "override")["steps"].layer == PAGE  # not known: never "changed here"


def test_layer_7_the_global_words_as_they_are_at_compile(world: World) -> None:
    sources = _sources(world, "words")
    assert sources["global_positive"] == Source(True, APP)
    assert sources["global_negative"] == Source(True, APP)


def test_layer_8_values_typed_for_this_run(world: World) -> None:
    sources = _sources(world, "phone")
    assert sources["steps"] == Source(41, TYPED, 30, PACK)
    assert sources["sampler"].layer == PACK


def test_layer_9_the_stage_switches(world: World) -> None:
    sources = _sources(world, "face")
    assert (sources["adetailer"].value, sources["adetailer"].layer) == (True, PAGE)
    assert (sources["img2img"].value, sources["img2img"].layer) == (False, PAGE)


@pytest.mark.parametrize(("case", "steps"), [("klein", 4), ("zimage", 9)])
def test_layer_10_the_models_rules_replace_and_ignore(world: World, case: str, steps: int) -> None:
    sources = _sources(world, case)
    assert sources["steps"] == Source(steps, RULES, 30, PACK)
    assert sources["cfg_scale"] == Source(1.0, RULES, 7.0, PACK)
    assert sources["negative_prompt"].unused and sources["global_negative"].unused
    assert not sources["global_positive"].unused


def test_layer_11_the_recipes_words_and_loras_and_what_is_left_out(world: World) -> None:
    sources = _sources(world, "recipe")
    assert sources["recipe_words"] == Source(True, RECIPE)
    assert sources["recipe_loras"] == Source(("detail",), RECIPE)

    (record,) = compile_case(world, "recipe")
    extras = {"loras_left_out": [{"name": "wrong-family", "reason": "made for another model"}]}
    stand_in = SimpleNamespace(
        config=record.config,
        stages=record.stages,
        backend_options=record.backend_options,
        provenance=SimpleNamespace(metadata={"model_recipe_extras": extras}),
    )
    left = finish({}, requested={}, pack=None, app={}, record=stand_in)
    assert left["loras_left_out"] == Source(("wrong-family",), LEFT_OUT)


def test_layer_12_matrix_words_and_the_drawn_seed(world: World) -> None:
    assert _sources(world, "matrix")["matrix"] == Source(True, DRAWN)
    assert _sources(world, "defaults")["seed"] == Source(-1, DRAWN)
    assert _sources(world, "plain")["seed"] == Source(77, PACK, 1234, PAGE)


# -- the batch, whose order differs ----------------------------------------------------------------------------------


def _batch(world: World, override: bool) -> tuple[Any, dict[tuple[str, str], dict[str, Source]]]:
    collector = SourceCollector()
    build = partial(world.builder.build_jobs, setting_sources=collector)
    plan = world.batch(override=override, compile_entries=build)
    maps = {
        (cell.pack_id, cell.model): collector.jobs[cell.records[0].job_id]
        for cell in plan.cells
        if cell.records
    }
    return plan, maps


def test_a_batch_puts_the_packs_family_settings_over_the_models_recipe(world: World) -> None:
    _plan, maps = _batch(world, override=False)

    assert maps["family", KLEIN]["width"].layer == PACK_MODEL
    assert maps["plain", KLEIN]["width"].layer != PACK_MODEL
    glow = maps["plain", "pony.safetensors"]["steps"]
    assert (glow.value, glow.layer) == (28, RECIPE)
    assert maps["plain", "juggernaut.safetensors"]["steps"].layer == PACK


def test_override_over_several_models_is_the_first_thing_the_batch_says(world: World) -> None:
    """23 December 2026: jobs were queued with the page's settings where each model's recipe was expected."""

    plan, maps = _batch(world, override=True)

    assert plan.summary_lines()[0] == (
        "The Pipeline page's settings will run on all 2 ordinary SDXL models, not each model's recipe "
        '("Override pack configs" is ticked). sd15.safetensors, FLUX.2 Klein and Z-Image keep their own.'
    )
    reached = {model for (_pack, model), found in maps.items() if found["steps"].layer == PAGE}
    assert reached == {"juggernaut.safetensors", "pony.safetensors"}

    without, _maps = _batch(world, override=False)
    assert without.summary_lines()[0].startswith('Batch "cases"')


# -- every way in gives the same map -----------------------------------------------------------------------------------


@pytest.mark.parametrize("override", [False, True])
def test_add_to_job_gives_the_map_the_shared_steps_give(world: World, override: bool) -> None:
    """``prepare_pack_draft`` against the steps every other caller shares (``World.entries``)."""

    state = AppStateV2()
    pack = PromptPackInfo(name="plain", path=world.path("plain"))
    app = SimpleNamespace(
        app_state=state,
        threaded=False,
        _config_manager=world.config,
        _build_stage_flags=lambda: dict(FLAGS),
        _build_randomizer_metadata=lambda: dict(RANDOMIZER),
        _capture_pack_draft_config=lambda: world.draft(PAGE_VALUES, override, NO_WORDS),
        _find_pack_by_id=lambda _name: pack,
        _ui_dispatch=lambda call: call(),
        _append_log=lambda _message: None,
        _update_status=lambda message: pytest.fail(message),
        _clear_active_operation=lambda _action: None,
        _mark_ui_dirty=lambda **_flags: None,
        generation_profiles=SimpleNamespace(note_draft_built=lambda _notes: None),
    )
    prepare_pack_draft(app, ["plain"], read_prompt_pack)

    expected = world.entries(name="plain", override=override, trail=SourceTrail())
    assert len(state.job_draft.packs) == len(expected) == 1
    assert state.job_draft.packs[0].setting_sources == expected[0].setting_sources
    assert state.job_draft.packs[0].setting_sources["steps"].layer == (PAGE if override else PACK)
