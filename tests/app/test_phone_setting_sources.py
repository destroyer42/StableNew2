"""UXM-05 on the phone: the check before queueing says what will run, and why.

The PC's Add to Job and the phone's pack run are compiled from one made-up installation (``setting_sources_cases``)
and must name the same layer for every setting.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control.clip_assembly import Clip, assemble
from src.app.review_gateway_protocol import encode_json, utc_now
from src.app.review_gateway_setting_lines import MAX_SOURCES_BYTES, MAX_SOURCES_FULL, CheckedSummary
from src.app.review_gateway_sync import SOURCES_FEATURE, ReviewGatewaySync
from src.app.site_pack_catalog import PreparePack, pack_digest
from src.app.site_phone_preview_host import PhonePreviewHost
from src.controller.app_controller_services.pack_draft_service import (
    SitePackDraft,
    prepare_pack_draft,
)
from src.controller.recipe_extras_service import build_with_recipes
from src.gui.app_state_v2 import AppStateV2
from src.gui.view_contracts.video_control_copy import settings_title
from src.pipeline.setting_source_lines import PHONE_PAGE, SourceLines, source_lines
from src.pipeline.setting_sources import PACK, PAGE, RULES, TYPED, Source, SourceCollector
from src.utils.file_io import read_prompt_pack
from src.utils.prompt_packs import PromptPackInfo
from src.video.clip_setting_sources import FORM, SourceLine, clip_source_lines, combined_lines
from src.video.clip_setting_sources import RULES as CLIP_RULES
from src.video.motion_presets import NO_PRESET_ID, intent_suggestions
from src.video.rife_runtime import find_rife_executable
from src.video.workflow_tasks import TASK_ANIMATE, suggest_settings
from tests.app.test_phone_clip_files_engine import _clip as real_clip
from tests.app.test_phone_control_flow import env  # noqa: F401 - the fixture
from tests.app.test_phone_control_packs import compiled, site  # noqa: F401 - the fixture
from tests.controller.test_site_phone_admission import native  # noqa: F401 - the fixture
from tests.helpers.make_video_313 import RECOMMENDED_ID
from tests.helpers.review_gateway_fakes import validate_def
from tests.helpers.setting_sources_cases import (
    FLAGS,
    KLEIN,
    NO_WORDS,
    RANDOMIZER,
    WORDS,
    World,
)
from tests.helpers.setting_sources_cases import PAGE as PAGE_VALUES


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def _app(world: World, name: str, override: bool, words: dict[str, Any]) -> Any:
    pack = PromptPackInfo(name=name, path=world.path(name))
    pipeline = SimpleNamespace(get_current_global_prompt_policy=lambda: dict(words))
    pipeline.get_preview_jobs_for_request = lambda asked: build_with_recipes(
        pipeline, world.builder, list(asked.pack_entries), dict(asked.global_policy)
    )
    return SimpleNamespace(
        app_state=AppStateV2(),
        threaded=False,
        packs=[pack],
        pipeline_controller=pipeline,
        _is_shutting_down=False,
        _config_manager=world.config,
        _build_stage_flags=lambda: dict(FLAGS),
        _build_randomizer_metadata=lambda: dict(RANDOMIZER),
        _capture_pack_draft_config=lambda: world.draft(PAGE_VALUES, override, words),
        _find_pack_by_id=lambda _name: pack,
        _ui_dispatch=lambda call: call(),
        _append_log=lambda _message: None,
        _update_status=lambda message: pytest.fail(message),
        _clear_active_operation=lambda _action: None,
        _mark_ui_dirty=lambda **_flags: None,
        generation_profiles=SimpleNamespace(note_draft_built=lambda _notes: None),
    )


def _on_the_pc(app: Any, typed: tuple[tuple[str, Any], ...] = ()) -> list[Any]:
    chosen = SitePackDraft((0,), 0, lambda: True, lambda _state: None, overrides=typed)
    prepare_pack_draft(app, [app.packs[0].name], read_prompt_pack, chosen if typed else None)
    collector = SourceCollector()
    options = (("setting_sources", collector),)
    jobs = app.pipeline_controller.get_preview_jobs_for_request(
        SimpleNamespace(pack_entries=app.app_state.job_draft.packs, global_policy=options)
    )
    return [collector.jobs[job.job_id] for job in jobs]


def _on_the_phone(app: Any, tmp_path: Path, **run: Any) -> Any:
    pack = app.packs[0]
    command = PreparePack("a" * 32, pack, pack_digest(pack.path), (0,), explain=True)
    return PhonePreviewHost(app, None, tmp_path).compile_pack(replace(command, **run))  # type: ignore[arg-type]


@pytest.mark.parametrize("override", [False, True])
@pytest.mark.parametrize("name", ["plain", "bare", "klein", "zimage", "matrix"])
def test_the_pc_and_the_phone_give_the_same_map(
    world: World, tmp_path: Path, name: str, override: bool
) -> None:
    app = _app(world, name, override, WORDS)

    phone = _on_the_phone(app, tmp_path)

    assert len(phone.sources) == len(phone.records) > 0
    assert list(phone.sources) == _on_the_pc(app)


def test_the_same_typed_values_give_the_same_map(world: World, tmp_path: Path) -> None:
    app = _app(world, "plain", False, NO_WORDS)
    typed = (("steps", 41), ("cfg_scale", 3.5))

    phone = _on_the_phone(app, tmp_path, overrides=typed)

    assert list(phone.sources) == _on_the_pc(app, typed)
    assert phone.sources[0]["steps"] == Source(41, TYPED, 30, PACK)


def test_a_stage_and_global_words_set_on_the_phone_are_typed_there(
    world: World, tmp_path: Path
) -> None:
    app = _app(world, "plain", False, NO_WORDS)
    words = (("negative_enabled", True), ("negative_text", "watermark"))

    phone = _on_the_phone(app, tmp_path, stages=(("adetailer", True),), global_policy=words)

    found = phone.sources[0]
    assert (found["adetailer"].value, found["adetailer"].layer) == (True, TYPED)
    assert (found["global_negative"].value, found["global_negative"].layer) == (True, TYPED)
    assert found["global_positive"].layer != TYPED and found["upscale"].layer == PAGE


def test_nothing_is_recorded_unless_the_check_asks(world: World, tmp_path: Path) -> None:
    app = _app(world, "plain", False, NO_WORDS)
    assert _on_the_phone(app, tmp_path, explain=False).sources == ()


# -- the words --------------------------------------------------------------------------------------------------------


def test_the_phone_names_the_pcs_page_and_otherwise_says_what_the_pc_says() -> None:
    maps = [
        {
            "cfg_scale": Source(5.5, PAGE, 7, PACK),
            "steps": Source(35, TYPED, 22, PAGE),
            "sampler": Source("Euler", RULES, "DPM++ 2M", PAGE),
        }
    ]
    pc, phone = source_lines(maps), source_lines(maps, page=PHONE_PAGE)

    assert "CFG 5.5: from the PC's page (the pack says 7)" in phone.short
    assert "Steps 35: typed here (the PC's page says 22)" in phone.full
    assert (
        "Sampler Euler: replaced by the model's rules (the PC's page says DPM++ 2M)" in phone.full
    )
    assert "Pipeline page" not in " ".join(phone.full) and "you set DPM++ 2M" in " ".join(pc.full)


def test_a_klein_run_says_what_the_models_rules_replaced(world: World, tmp_path: Path) -> None:
    phone = _on_the_phone(_app(world, "klein", False, WORDS), tmp_path)
    lines = source_lines(phone.sources, page=PHONE_PAGE)
    assert phone.records[0].base_model == KLEIN
    assert any("the model's rules" in line for line in lines.short)


# -- the pack run -----------------------------------------------------------------------------------------------------


def test_a_pack_run_carries_the_list_for_a_check_only(site: Any) -> None:  # noqa: F811
    assert compiled(site, settings={"steps": 35}).sources is None

    site.context = replace(site.context, explain=True)
    checked = compiled(site, settings={"steps": 35})

    assert any(line.startswith("Steps 35: typed here") for line in checked.sources.short)
    assert len(checked.sources.full) > len(checked.sources.short)


def test_hidden_content_mode_hides_lora_names_on_the_phone(site: Any, monkeypatch: Any) -> None:  # noqa: F811
    from src.app import review_gateway_setting_lines

    seen: list[bool] = []

    def lines(maps: Any, *, visible: bool, page: str) -> SourceLines:
        seen.append(visible)
        return source_lines(maps, visible=visible, page=page)

    monkeypatch.setattr(review_gateway_setting_lines, "source_lines", lines)
    site.context = replace(site.context, explain=True)
    for mode in ("sfw", "nsfw"):
        monkeypatch.setattr(site.app.app_state, "content_visibility_mode", mode, raising=False)
        compiled(site)
    assert seen == [False, True]


# -- the answer -------------------------------------------------------------------------------------------------------


def _payload(sources: SourceLines | None) -> dict[str, Any]:
    now = utc_now()
    return CheckedSummary(
        "run_pack", "a" * 64, "Run forest", ("One",), 1, "last", (), now, sources=sources
    ).payload()


def test_the_summary_carries_the_lines_and_leaves_them_out_when_there_are_none() -> None:
    shown = _payload(
        SourceLines(("Steps 35: typed here",), ("Steps 35: typed here", "CFG 7: the pack"))
    )
    validate_def(shown, "action_summary")
    assert shown["settings_sources"] == {
        "short": ["Steps 35: typed here"],
        "full": ["Steps 35: typed here", "CFG 7: the pack"],
    }
    for empty in (None, SourceLines()):
        assert "settings_sources" not in _payload(empty)


def test_a_list_that_does_not_fit_ends_with_a_line_that_says_so() -> None:
    words = "ä" * 270
    many = tuple(f"Setting {number} {words}: the pack" for number in range(60))

    shown = _payload(SourceLines(many[:11], many))
    validate_def(shown, "action_summary")
    lines = shown["settings_sources"]

    assert len(encode_json(lines)) <= MAX_SOURCES_BYTES and len(lines["full"]) <= MAX_SOURCES_FULL
    kept = lines["full"][:-1]
    assert kept == list(many[: len(kept)])  # whole lines, in order
    assert lines["full"][-1] == f"{60 - len(kept)} more settings are not listed here."


def test_a_very_long_line_ends_at_a_whole_word() -> None:
    names = ", ".join(f"lora_{number}" for number in range(100))
    (line,) = _payload(SourceLines((), (f"Recipe LoRAs {names}: the model's recipe",)))[
        "settings_sources"
    ]["full"]
    assert len(line) <= 300 and line.endswith(" …")
    assert line.removesuffix(" …").split()[-1].rstrip(",") in names.split(", ")


def test_a_gateway_that_does_not_know_the_list_is_not_sent_it() -> None:
    receipt = {"action_summary": _payload(SourceLines(("One",), ("One",)))}
    known = frozenset({"rework_settings", "control_requests"})
    trim = ReviewGatewaySync._for_gateway

    older: Any = SimpleNamespace(_gateway_features=known)
    newer: Any = SimpleNamespace(_gateway_features=known | {SOURCES_FEATURE})

    assert "settings_sources" not in trim(older, receipt)["action_summary"]
    assert "settings_sources" in trim(newer, receipt)["action_summary"]
    assert "settings_sources" in receipt["action_summary"]


def test_only_the_check_carries_the_list_and_it_does_not_change_the_revision(env: Any) -> None:  # noqa: F811
    env.gateway.features = [*env.gateway.features, SOURCES_FEATURE]
    asked: list[bool] = []
    compile_plain = env.handler.compile

    def compile_with_list(context: Any, *args: Any) -> Any:
        asked.append(context.explain)
        found = compile_plain(context, *args)
        return replace(found, sources=SourceLines(("One",), ("One",)))

    env.handler.compile = compile_with_list
    prepared = env.control("run_pack", rows=[1])
    summary = env.answer(prepared)["receipt"]["action_summary"]
    assert summary["settings_sources"] == {"short": ["One"], "full": ["One"]}

    done = env.answer(env.confirm_control(prepared, summary["revision"]))
    assert done["outcome"] == "applied" and asked == [True, False]
    assert "settings_sources" not in done["receipt"]["action_summary"]


# -- clips ------------------------------------------------------------------------------------------------------------


def _clip(*lines: SourceLine) -> Clip:
    record = SimpleNamespace(extra_metadata={})
    return Clip(record, lambda: None, ("x",), {}, {}, {}, (), "A clip.", sources=lines)


def test_clips_show_the_forms_words_and_say_which_setting_differs() -> None:
    length = SourceLine("Length", FORM, "Length 49 frames: set in this form")
    other = SourceLine("Length", CLIP_RULES, "Length 25 frames: replaced (you set 9 s)")
    seed = SourceLine("Seed", "the engine's default", "Seed: the engine's default. Drawn")

    one = combined_lines([[length, seed]])
    assert one.short == (
        length.text,
        "1 more setting is the engine's default or a suggested value.",
    )
    assert one.full == (length.text, seed.text)
    assert combined_lines([[length, seed], [other, seed]]).full == (
        "Length: differs per clip",
        seed.text,
    )
    assert assemble([_clip(length, seed)], "", ()).sources == one
    assert assemble([_clip()], "", ()).sources is None


def test_a_clip_names_what_the_phone_set_and_what_the_engine_limits(tmp_path: Path) -> None:
    clip = real_clip(tmp_path, RECOMMENDED_ID, {"seed": 5, "duration_seconds": 999})[0]
    lines = [line.text for line in clip.sources]

    assert "Engine: Your choice." in lines
    assert "Seed 5: set in this form" in lines
    (length,) = [line for line in lines if line.startswith("Length ")]
    assert length == f"Length {clip.frames} frames: {CLIP_RULES} (you set 999 s)"


def test_a_clip_with_nothing_set_shows_the_same_lines_as_the_pc_form(tmp_path: Path) -> None:
    clip, _image, _digest, _root, _assets, catalog = real_clip(tmp_path, RECOMMENDED_ID, {})
    record = catalog.default.record
    found = find_rife_executable() is not None
    suggestions = suggest_settings(TASK_ANIMATE, record, rife_available=found)
    overlay, _notes = intent_suggestions(TASK_ANIMATE, NO_PRESET_ID, record)
    suggestions.update(overlay)

    on_the_pc = clip_source_lines(suggestions, overlay, (), suggestions, None, settings_title)

    assert [line.text for line in clip.sources][1:] == on_the_pc
