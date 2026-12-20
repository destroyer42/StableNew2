"""VUX-9f: the "prompt-only shot after" option of the Driving video card (VIDEO-UX section 7.1).

Real Tk widgets over the production ``VideoWorkflowController``, sequence admission and NJR builder, with the VUX-7
card's scripted preparation and the recording ``JobService`` stand-in.  No GPU, Comfy process, model or app start.
"""

from __future__ import annotations

import pytest

from src.controller import video_sequence_controller
from src.gui.view_contracts.video_driver_card_contract import (
    SEGMENT_DRIVER,
    SEGMENT_PROMPT,
    TWO_SHOT_SIZE_NOTE,
    two_shot_view,
)
from src.gui.views.video_workflow_run_summary_v2 import two_shot_summary
from src.pipeline.njr_core_v26 import thaw_json
from src.video import pose_cache_default as host_default
from src.video.sequence_plan import SequencePlan
from src.video.two_shot_plan import (
    OFFERED_PAIRINGS,
    ORDER_DRIVEN_THEN_PROMPT,
    SEAM_PINNED,
    SHOT_DRIVEN,
    SHOT_PROMPT,
)
from tests.gui_v2.test_vux7_driver_card import _choose, _choose_driver, _tab
from tests.helpers.experimental_drive import offer_experimental_drive

pytestmark = pytest.mark.gui

TI2V = ("wan22_ti2v_5b_i2v_v1", "1.3.0")
ANIMATE = (
    "wan_animate2_drive_i2v_v1",
    "1.4.0",
)  # the picker's version since 2026-12-06 (121 frames; the driven shot is capped at 81)
ANIMATE_OLD = ("wan_animate2_drive_i2v_v1", "1.3.0")
# COMFY-0482-PICKER: the picker's drive is now its ComfyUI 0.48.2 copy; the prompt shot stays TI2V 1.3.0.
ANIMATE_048 = ("wan_animate2_drive_i2v_v1", "1.6.0")
LONGEST = "3.4 s (longest)"


@pytest.fixture
def experimental_drive(monkeypatch) -> None:
    offer_experimental_drive(monkeypatch)


@pytest.fixture
def env(tk_root, tmp_path, monkeypatch):
    # These cases start with the pose cache off; the 64 GB default is pinned with the whole-driver tests.
    monkeypatch.setattr(host_default, "declared_ram_class", lambda _file=None: "ram_48gb")
    built = _tab(tk_root, tmp_path, monkeypatch)
    yield built
    built.tab.destroy()


def _driver(env, seconds: float = 4.0) -> None:
    env.state.facts = env.state.facts.__class__(**_facts_fields(env.state.facts, seconds))
    _choose_driver(env)
    _driven_shot_of_81_frames(env)


def _driven_shot_of_81_frames(env) -> None:
    """The picker's Animate-2 is 1.4.0 (up to 121 frames) since 2026-12-06, but a two-shot clip's driven shot stays on
    1.3.0 and its 81 frames (no GPU evidence above that), so these tests set the 3.4 s the option allows."""

    env.tab.motion_intent_panel.enter_duration("3.4")
    env.runner.drain()


def _facts_fields(facts, seconds: float) -> dict:
    from dataclasses import asdict

    fields = asdict(facts)
    fields.update(duration_seconds=seconds, reported_frame_count=int(round(seconds * 30)))
    return fields


def _switch_on(env, *, words: str = "", length: str = "") -> None:
    option = env.card.two_shot
    option.toggle.invoke()
    if words:
        option.prompt_var.set(words)
    if length:
        option.length_var.set(length)
        option.length_combo.event_generate("<<ComboboxSelected>>")
        option._on_changed()


def _plan_of(njr) -> SequencePlan:
    stage = next(s for s in njr.stage_chain if s.stage_type == "video_workflow")
    return SequencePlan.from_dict(thaw_json(stage.extra)["sequence_metadata"])


def _summary(env) -> str:
    return env.tab._run_summary.summary_var.get()


def test_only_driven_then_prompt_is_offered_and_only_for_the_stage_a_engines() -> None:
    assert [(p.order, (p.driven_id, p.driven_version), (p.prompt_engine_id, p.prompt_version))
            for p in OFFERED_PAIRINGS] == [
        (ORDER_DRIVEN_THEN_PROMPT, ANIMATE_OLD, TI2V),
        (ORDER_DRIVEN_THEN_PROMPT, ANIMATE, TI2V),
        (ORDER_DRIVEN_THEN_PROMPT, ANIMATE_048, TI2V)
    ]  # fmt: skip


def test_the_option_is_shown_for_a_long_enough_driver_and_hidden_elsewhere(env):
    tab, option = env.tab, env.card.two_shot
    _driver(env)  # covers the clip, so VUX-7's choices are hidden
    assert not env.card.choices_frame.winfo_manager()
    assert option.winfo_manager() and not option.body.winfo_manager()
    assert tuple(option.engine_combo["values"]) == ("TI2V-5B",)
    # Preview plan freezes one clip; the engine the option is offered on declares no preview.
    assert not tab._preview_offered(tab._queue_route())

    tab.several_images_var.set(True)
    tab._refresh_queue_gate()
    assert not option.winfo_manager() and not option.view.offered
    tab.several_images_var.set(False)
    tab._refresh_queue_gate()
    assert option.winfo_manager()

    other = next(
        workflow_id
        for workflow_id, meta in tab._workflow_map.items()
        if workflow_id != ANIMATE[0]
        and (meta.get("motion_readiness") or {}).get("accepts_driving_video")
    )
    tab.workflow_var.set(other)
    tab._refresh_queue_gate()
    assert not option.winfo_manager() and not option.view.offered


def test_the_option_is_offered_on_the_121_frame_engine_and_refuses_a_longer_driven_shot_with_the_reason(
    env,
):
    tab, option = env.tab, env.card.two_shot
    assert tab._workflow_map[tab.workflow_var.get().strip()]["workflow_version"] == "1.6.0"
    _driver(env, 6.0)
    tab.motion_intent_panel.enter_duration(
        "5"
    )  # 5 s: a legal single clip (121 frames), too long for a driven shot
    env.runner.drain()
    assert env.requests[-1]["frame_count"] == 121
    _switch_on(env)

    assert option.view.offered and option.view.plan is None
    assert "A driven shot is at most 81 frames (3.4 s)" in option.view.refusal
    assert str(tab.queue_workflow_button.cget("state")) == "disabled"

    tab.motion_intent_panel.enter_duration("3.4")
    env.runner.drain()
    assert option.view.plan is not None and option.view.plan.shots[0].frame_count == 81
    assert str(tab.queue_workflow_button.cget("state")) == "normal"


def test_the_timeline_and_summary_come_from_the_9a_plan(experimental_drive, env):
    tab, card, option = env.tab, env.card, env.card.two_shot
    _driver(env)
    single = _summary(env)
    _switch_on(env, length=LONGEST)

    plan = option.view.plan
    assert [(s.kind, s.frame_count) for s in plan.shots] == [(SHOT_DRIVEN, 81), (SHOT_PROMPT, 81)]
    assert [seam.kind for seam in plan.seams] == [SEAM_PINNED]
    assert option.view.timeline.segments[0].kind == SEGMENT_DRIVER
    assert [(s.kind, s.frames) for s in option.view.timeline.segments] == [
        (SEGMENT_DRIVER, 81),
        (SEGMENT_PROMPT, 80),
    ]
    assert option.canvas.find_withtag(SEGMENT_PROMPT)
    assert option.line_var.get().startswith("Driven 3.4 s, then prompt 3.4 s: 6.7 s in all.")
    assert option.line_var.get().endswith(TWO_SHOT_SIZE_NOTE)
    assert _summary(env).startswith("Animate-2 ⚠ → TI2V-5B · 6.7 s · ")
    assert "driver 'walk' then prompt 3.4 s" in _summary(env)
    assert str(tab.queue_workflow_button.cget("state")) == "normal"
    assert card.two_shot_slot.winfo_manager()

    option.toggle.invoke()
    assert _summary(env) == single and not option.body.winfo_manager()


def test_the_prompt_length_starts_at_the_engine_default_and_follows_the_choice(env):
    option = env.card.two_shot
    _driver(env)
    _switch_on(env)
    assert tuple(option.length_combo["values"]) == ("2.0 s", "3.0 s", LONGEST)
    assert option.length_var.get() == "2.0 s"
    assert option.view.plan.shots[1].frame_count == 49
    option.length_var.set("3.0 s")
    option._on_changed()
    assert option.view.plan.shots[1].frame_count == 73
    assert "then prompt 3.0 s" in _summary(env)


def test_the_plan_follows_the_driven_shots_length(env):
    tab, option = env.tab, env.card.two_shot
    _driver(env)
    _switch_on(env)
    tab.motion_intent_panel.enter_duration("2")
    env.runner.drain()

    frames = env.requests[-1]["frame_count"]
    assert frames < 81
    assert option.view.plan.shots[0].frame_count == frames
    assert f"· {(frames + 48) / 24:.1f} s ·" in _summary(env)


def test_queue_calls_the_facade_with_the_9a_plan_and_queues_one_sequence_job(env, monkeypatch):
    tab, option = env.tab, env.card.two_shot
    _driver(env)
    prompt = tab.prompt_text
    prompt.delete("1.0", "end")
    prompt.insert("1.0", "she dances in a studio")
    _switch_on(env, words="she stops and smiles", length=LONGEST)
    tab.smooth_var.set(False)
    seen: list[dict] = []
    real = video_sequence_controller.build_two_shot_njr

    def spy(**kwargs):
        seen.append(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(video_sequence_controller, "build_two_shot_njr", spy)
    shown = option.view.plan

    tab._on_queue()

    assert len(env.service.submitted) == 1, tab.status_var.get()
    assert tab.status_var.get().startswith("Queued two-shot clip job ")
    assert seen[0]["plan"] == shown and seen[0]["prompt_shot_prompt"] == "she stops and smiles"
    assert set(seen[0]["prepared"]) == {0}
    assert seen[0]["prepared"][0]["plan"] == tab.motion_prep_panel.prepared_plan()

    njr = env.service.submitted[0]
    plan = _plan_of(njr)
    assert [(s.workflow_id, s.workflow_version) for s in plan.segments] == [ANIMATE_048, TI2V]
    assert [s.frame_count for s in plan.segments] == [81, 81]
    assert [s.overlap_frames for s in plan.segments] == [0, 1]
    assert plan.assembled_frames == shown.total_frames == 161
    driven, after = plan.segments
    assert driven.driver is not None and after.driver is None
    assert (driven.driver.window_start, driven.driver.window_end) == (0, 81)
    assert driven.driver.pose_path == seen[0]["prepared"][0]["derived"]["path"]
    assert [s.prompt for s in plan.segments] == ["she dances in a studio", "she stops and smiles"]
    stage = thaw_json(next(s for s in njr.stage_chain if s.stage_type == "video_workflow").extra)
    assert not (stage.get("cut_interpolation") or {}).get("enabled")  # Smooth playback is off


def test_empty_words_use_the_clips_own_and_smooth_playback_is_kept(env):
    tab = env.tab
    _driver(env)
    tab.smooth_var.set(True)
    _switch_on(env)
    tab._on_queue()

    njr = env.service.submitted[0]
    plan = _plan_of(njr)
    assert plan.segments[0].prompt == plan.segments[1].prompt != ""
    stage = thaw_json(next(s for s in njr.stage_chain if s.stage_type == "video_workflow").extra)
    assert stage["cut_interpolation"]["enabled"] is True


def test_a_short_driver_keeps_its_length_choice_in_the_driven_shot(env):
    _choose_driver(env)  # 2 s of movement
    _driven_shot_of_81_frames(env)
    _choose(env, "hold")
    _switch_on(env)
    env.tab._on_queue()

    plan = _plan_of(env.service.submitted[0])
    assert plan.segments[0].driver.prepared_motion_source["settings"]["length_mode"] == "hold"
    assert plan.segments[0].frame_count == env.requests[-1]["frame_count"]


def test_a_preparation_still_running_or_blocked_is_never_queued(env, monkeypatch):
    tab = env.tab
    _driver(env)
    _switch_on(env)
    monkeypatch.setattr(
        tab.motion_prep_panel,
        "submission_fields",
        lambda: {"motion_source_preparation_blocked": "The preparation is out of date."},
    )
    tab._on_queue()
    assert env.service.submitted == []
    assert "out of date" in tab.status_var.get()


def test_finishing_stops_a_two_shot_clip_before_queue(env, monkeypatch):
    tab = env.tab
    _driver(env)
    monkeypatch.setattr(tab, "_finishing_fields", lambda: {"finishing": {"loop": "ping_pong"}})
    _switch_on(env)
    assert str(tab.queue_workflow_button.cget("state")) == "disabled"
    assert "single clips" in tab.queue_block_reason_var.get()


def test_leaving_the_task_or_restoring_a_form_forgets_the_option(env):
    tab, option = env.tab, env.card.two_shot
    _driver(env)
    _switch_on(env, words="she waves")
    saved = tab.get_video_workflow_state()
    assert not [key for key in saved if key.startswith("two_shot")]  # session only

    assert tab.select_task("animate")
    assert not option.enabled_var.get() and not option.view.active
    assert "→" not in _summary(env)

    assert tab.select_task("follow_clip")
    _driver(env)
    assert not option.enabled_var.get() and option.prompt_var.get() == ""
    _switch_on(env)
    tab.restore_video_workflow_state(saved)
    assert not option.enabled_var.get()


def test_with_the_option_off_the_job_and_the_saved_form_are_as_before(env):
    tab = env.tab
    _driver(env)
    before = tab.get_video_workflow_state()
    _switch_on(env, words="x")
    assert tab.get_video_workflow_state() == before
    env.card.two_shot.toggle.invoke()

    tab._on_queue()
    stage = thaw_json(
        next(
            s for s in env.service.submitted[0].stage_chain if s.stage_type == "video_workflow"
        ).extra
    )
    assert "sequence_metadata" not in stage


def test_the_summary_words(env):
    option = env.card.two_shot
    _driver(env)
    _switch_on(env, length=LONGEST)
    view = option.view

    assert " · ".join(two_shot_summary(view, driver_name="dance", driven_experimental=False)) == (
        "Animate-2 → TI2V-5B · 6.7 s · driver 'dance' then prompt 3.4 s"
    )
    refused = two_shot_view(view.pairing, enabled=True, refusal="no")
    assert two_shot_summary(refused, driver_name="", driven_experimental=True) == (
        "Animate-2 ⚠ → TI2V-5B",
        "",
        "no driving video",
    )
