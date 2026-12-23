"""PMF-2-Q4: a pack without settings for the chosen model runs with that model's recommended settings.

Phone and PC runs go through the real compile; only the model's family is given, as no model file is on the test PC.
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from src.app.phone_control import run_pack
from src.app.site_pack_catalog import pack_digest
from src.contracts import PackJobEntry, PreviewRequest
from src.controller.app_controller_services import pack_run_settings as rule
from src.controller.app_controller_services.gui_config_service import (
    PackDraftConfig,
    build_stage_overrides,
)
from src.controller.app_controller_services.pack_draft_service import build_pack_config
from src.controller.app_controller_services.pack_model_batch_settings import (
    ModelFacts,
    decide_settings,
)
from src.learning.compatibility_probe import RECIPES
from src.utils.prompt_packs import PromptPackInfo
from tests.app.test_phone_control_packs import (  # noqa: F401 - the fixture
    compiled,
    same_job,
    site,
    write_pack,
)
from tests.controller.test_site_phone_admission import native  # noqa: F401 - the fixture

OTHER = "sub\\other-model.safetensors"
SDXL = "sdxl-fixture.safetensors"
SD15 = RECIPES["sd15"].settings
#: What an SDXL pack holds; no value is also a recommended one.
PACK = {
    "txt2img": {
        "model": SDXL,
        "sampler_name": "DPM++ 2M",
        "scheduler": "Karras",
        "steps": 33,
        "cfg_scale": 4.5,
        "width": 832,
        "height": 1216,
        "enable_hr": True,
        "use_refiner": True,
    }
}
CHOSEN = {"model": run_pack._choice_id(OTHER)}


def shape(record) -> tuple:
    return (
        record.sampler_name,
        record.scheduler,
        record.steps,
        record.cfg_scale,
        record.width,
        record.height,
    )


def passes(record) -> tuple[bool, bool]:
    """Whether the job runs the high-res pass and the refiner."""
    return bool(record.config["enable_hr"]), bool(record.config["use_refiner"])


def of(settings) -> tuple:
    keys = ("sampler_name", "scheduler", "steps", "cfg_scale", "width", "height")
    return tuple(settings[key] for key in keys)


@pytest.fixture
def family(monkeypatch):
    """The chosen model's family; ``family("sd1")`` unless a test says otherwise."""

    def give(name: str) -> None:
        monkeypatch.setattr(
            rule, "model_facts", lambda _context, model, _recipe: ModelFacts(model, name)
        )

    give("sd1")
    return give


@pytest.fixture
def pack(site, tmp_path):  # noqa: F811
    def write(**extra):
        path = write_pack(tmp_path, preset=PACK)
        document = json.loads(path.read_text(encoding="utf-8"))
        document["pack_data"].update(extra.pop("pack_data", {}))
        document.update(extra)
        path.write_text(json.dumps(document), encoding="utf-8")
        site.app.packs = [PromptPackInfo("forest", path)]
        site.target["digest"] = pack_digest(path)
        return path

    write()
    return write


def use_cards(app, at_choice=None, **values) -> None:
    """The PC's override box is on, with these stage-card values."""

    captured = replace(
        app._capture_pack_draft_config(),
        stage_overrides=build_stage_overrides({"txt2img": {"seed": -1, **values}}),
    )
    app._capture_pack_draft_config = lambda: captured
    app.generation_profiles.values_at_choice = at_choice


def pc_jobs(app):
    app.app_state.clear_job_draft()
    app.on_pipeline_add_packs_to_job(["forest"])
    entries = tuple(app.app_state.job_draft.packs)
    assert entries and all(isinstance(entry, PackJobEntry) for entry in entries)
    return app.pipeline_controller.get_preview_jobs_for_request(
        PreviewRequest(entries, use_state_fallback=False)
    )


# -- the phone -------------------------------------------------------------------------------------------------------


def test_phone_uses_the_recommended_settings_and_says_what_is_queued(site, pack, family):  # noqa: F811
    before = site.pack.read_bytes()
    run = compiled(site, rows=(1, 2), settings=CHOSEN)

    assert {shape(record) for record in run.records} == {of(SD15)}
    assert passes(run.records[0]) == (False, False)
    [line] = [line for line in run.lines if line.startswith(rule.RECOMMENDED_TEXT)]
    assert line == rule.with_values(rule.RECOMMENDED_TEXT, run.records)
    for value in (SD15["sampler_name"], f"{SD15['steps']} steps", f"{SD15['width']}×"):
        assert value in line
    defaults = {item["key"]: item.get("default") for item in run.adjustable["settings"]}
    assert defaults["steps"] == SD15["steps"]
    assert [change["key"] for change in run.changes] == ["model"]
    assert site.pack.read_bytes() == before


def test_a_value_set_for_the_run_wins(site, pack, family):  # noqa: F811
    run = compiled(site, rows=(1,), settings={**CHOSEN, "steps": 41})

    assert shape(run.records[0]) == of({**SD15, "steps": 41})
    [change] = [change for change in run.changes if change["key"] == "steps"]
    assert (change["from"], change["to"]) == (str(SD15["steps"]), "41")
    assert any("41 steps" in line and rule.RECOMMENDED_TEXT in line for line in run.lines)


@pytest.mark.parametrize(
    ("name", "written_for"), [("sdxl", None), ("unknown", None), ("z_image", "z_image")]
)
def test_the_packs_own_family_or_an_unknown_one_changes_nothing(
    site,  # noqa: F811
    pack,
    family,
    name,
    written_for,
):
    family(name)
    pack(pack_data={"written_for": written_for} if written_for else {})
    run = compiled(site, rows=(1,), settings=CHOSEN)

    assert shape(run.records[0]) == of(PACK["txt2img"])
    assert not any("recommended" in line for line in run.lines)


def test_no_chosen_model_or_the_packs_own_changes_nothing(site, pack, family):  # noqa: F811
    plain = compiled(site, rows=(1,))
    own = compiled(site, rows=(1,), settings={"model": run_pack._choice_id(SDXL)})

    assert shape(plain.records[0]) == of(PACK["txt2img"])
    assert passes(plain.records[0]) == (True, True)
    same_job(plain.records[0], own.records[0])


def test_a_model_without_recommended_settings_keeps_the_packs_and_says_so(site, pack, family):  # noqa: F811
    family("qwen_image")
    run = compiled(site, rows=(1,), settings=CHOSEN)

    assert shape(run.records[0]) == of(PACK["txt2img"])
    assert rule.with_values(rule.NONE_KNOWN_TEXT, run.records) in run.lines


def test_the_packs_settings_for_the_family_beat_its_basic_ones(site, pack, family, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rule, "_policy_family", lambda _model: "z_image")
    pack(model_settings={"z_image": {"txt2img": {"steps": 9}}})
    run = compiled(site, rows=(1,), settings={**CHOSEN, "cfg_scale": 2.0})

    assert shape(run.records[0]) == of({**PACK["txt2img"], "steps": 9, "cfg_scale": 2.0})
    assert not any("recommended" in line for line in run.lines)


def test_the_pc_cards_of_another_model_do_not_reach_the_phones_model(site, pack, family):  # noqa: F811
    use_cards(site.app, model=SDXL, steps=50, cfg_scale=9.0, width=1024, height=1024)
    run = compiled(site, rows=(1,), settings=CHOSEN)

    assert shape(run.records[0]) == of(SD15)


# -- the PC ----------------------------------------------------------------------------------------------------------


def test_pc_replaces_values_left_from_the_last_model_and_keeps_typed_ones(site, pack, family):  # noqa: F811
    left = {"sampler_name": "DPM++ 2M", "scheduler": "Karras", "steps": 33, "cfg_scale": 4.5}
    at_choice = {**left, "width": 832, "height": 1216, "model": OTHER}
    use_cards(site.app, at_choice, **{**at_choice, "steps": 41})
    jobs = pc_jobs(site.app)

    assert {shape(job) for job in jobs} == {of({**SD15, "steps": 41})}
    revision = site.app.app_state.snapshot_accepted_preview
    site.app.app_state.snapshot_accepted_preview = lambda: (revision()[0], tuple(jobs))
    [notice] = [n for n in site.app.generation_profiles.draft_notices() if "recommended" in n]
    assert notice == f"forest: {rule.with_values(rule.RECOMMENDED_TEXT, jobs)}"
    assert "41 steps" in notice
    site.app.generation_profiles.clear_draft_record()
    assert not any("recommended" in n for n in site.app.generation_profiles.draft_notices())


def test_pc_cards_set_by_hand_all_win(site, pack, family):  # noqa: F811
    typed = {"sampler_name": "Euler a", "scheduler": "Karras", "steps": 50, "cfg_scale": 9.0}
    use_cards(site.app, None, model=OTHER, width=768, height=640, **typed)

    assert {shape(job) for job in pc_jobs(site.app)} == {of({**typed, "width": 768, "height": 640})}


def test_pc_without_the_override_box_keeps_the_packs_settings(site, pack, family):  # noqa: F811
    assert {shape(job) for job in pc_jobs(site.app)} == {of(PACK["txt2img"])}
    assert site.app.generation_profiles.draft_notices() == ()


# -- one rule, and nothing else moves --------------------------------------------------------------------------------


def test_the_values_are_the_batch_rules_own(tmp_path, family):
    draft = PackDraftConfig({}, {}, None)
    got = rule.decide_run_settings(
        rule.RunContext(), tmp_path / "p.txt", PACK, draft, [("model", OTHER)]
    )
    batch = decide_settings(ModelFacts(OTHER, "sd1"), use_recipes=True, override=False)
    assert (got.recommended, got.drop_variation) == (batch.values, batch.drop_variation)


def test_a_route_that_passes_no_run_settings_builds_the_same_configuration(site, pack):  # noqa: F811
    """The batch and every other caller of ``build_pack_config``."""

    draft = site.app._capture_pack_draft_config()
    flags, randomizer = {"txt2img": True}, {"enabled": False}
    plain = build_pack_config(draft, dict(PACK), flags, randomizer)
    empty = build_pack_config(draft, dict(PACK), flags, randomizer, run_settings=rule.RunSettings())
    assert plain == empty
    assert of(plain["txt2img"]) == of(PACK["txt2img"])
