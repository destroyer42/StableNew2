"""VUX-9a: the pure two-shot planner (VIDEO-UX section 7.1). CPU only; no file, queue or GUI."""

from __future__ import annotations

import itertools
from dataclasses import asdict, replace
from typing import Any

import pytest

from src.video.make_modes import DRIVER_LENGTH_CHOICES
from src.video.motion_intent import LengthPolicy
from src.video.motion_source_plan import LENGTH_MODES
from src.video.sequence_plan import MAX_SEQUENCE_SEGMENTS, MAX_SEQUENCE_TOTAL_FRAMES
from src.video.two_shot_plan import (
    CARRY_DECODED_VIDEO,
    CARRY_NATIVE_FRAMES,
    JOIN_DIRECT,
    JOIN_RIFE_X4_NEAREST,
    ORDER_DRIVEN_ONLY,
    ORDER_DRIVEN_THEN_PROMPT,
    ORDER_PROMPT_THEN_DRIVEN,
    SEAM_PINNED,
    SEAM_REFERENCE_ONLY,
    SHOT_DRIVEN,
    SHOT_PROMPT,
    ShotEngine,
    TwoShotPlan,
    TwoShotRefused,
    TwoShotRequest,
    offered_pairings,
    plan_driven_then_prompt,
    plan_two_shot,
    shot_engine,
)
from src.video.workflow_registry import build_default_workflow_registry

PORTRAIT = (480, 832)


def _engine(name: str, fps: int, default: int, maximum: int = 81, **over: Any) -> ShotEngine:
    fields: dict[str, Any] = {
        "workflow_id": name,
        "workflow_version": "1.0.0",
        "label": name,
        "policy": LengthPolicy(17, maximum, 4, 1, fps, default),
        "width": PORTRAIT[0],
        "height": PORTRAIT[1],
        "takes_driver": False,
        "pins_first_frame": True,
        "frames_out": True,
        "experimental": False,
    }
    fields.update(over)
    return ShotEngine(**fields)


TI2V = _engine("TI2V", 24, 49)
A14B = _engine("A14B", 16, 81, 121)
ANIMATE = _engine(
    "Animate",
    24,
    41,
    takes_driver=True,
    pins_first_frame=False,
    frames_out=False,
    experimental=True,
)
ANIMATE_PROMPT = _engine(
    "AnimatePrompt", 24, 41, pins_first_frame=False, frames_out=False, experimental=True
)


def _request(order: str, driver_frames: int, **over: Any) -> TwoShotRequest:
    fields: dict[str, Any] = {
        "order": order,
        "driven_engine": ANIMATE,
        "driver_frames": driver_frames,
        "prompt_engine": None if order == ORDER_DRIVEN_ONLY else TI2V,
    }
    fields.update(over)
    return TwoShotRequest(**fields)


def _shots(plan: TwoShotPlan) -> list[tuple[str, int, int, int, tuple[int, int] | None]]:
    """(kind, native frames, overlap, kept output frames, driver window) per shot."""

    return [
        (
            shot.kind,
            shot.frame_count,
            shot.overlap_frames,
            shot.output_frames,
            None if shot.driver_start is None else (shot.driver_start, shot.driver_end),
        )
        for shot in plan.shots
    ]


def _seams(plan: TwoShotPlan) -> list[tuple[int, int, int, str, str]]:
    return [
        (seam.after_shot, seam.carry_frame_index, seam.output_frame, seam.kind, seam.carry_basis)
        for seam in plan.seams
    ]


# ---------------------------------------------------------------- golden plans

GOLDEN: dict[str, tuple[TwoShotRequest, list, list, int]] = {
    "prompt then driven": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 81),
        [(SHOT_PROMPT, 49, 0, 49, None), (SHOT_DRIVEN, 81, 1, 80, (0, 81))],
        [(0, 48, 49, SEAM_REFERENCE_ONLY, CARRY_NATIVE_FRAMES)],
        129,
    ),
    "driven then prompt is pinned": (
        _request(ORDER_DRIVEN_THEN_PROMPT, 81),
        [(SHOT_DRIVEN, 81, 0, 81, (0, 81)), (SHOT_PROMPT, 49, 1, 48, None)],
        [(0, 80, 81, SEAM_PINNED, CARRY_DECODED_VIDEO)],
        129,
    ),
    "6.7 s driver split in two": (
        _request(ORDER_DRIVEN_ONLY, 161),
        [(SHOT_DRIVEN, 81, 0, 81, (0, 81)), (SHOT_DRIVEN, 81, 1, 80, (80, 161))],
        [(0, 80, 81, SEAM_REFERENCE_ONLY, CARRY_DECODED_VIDEO)],
        161,
    ),
    "10 s total": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 161, total_seconds=10),
        [
            (SHOT_PROMPT, 81, 0, 81, None),
            (SHOT_DRIVEN, 81, 1, 80, (0, 81)),
            (SHOT_DRIVEN, 81, 1, 80, (80, 161)),
        ],
        [
            (0, 80, 81, SEAM_REFERENCE_ONLY, CARRY_NATIVE_FRAMES),
            (1, 80, 161, SEAM_REFERENCE_ONLY, CARRY_DECODED_VIDEO),
        ],
        241,
    ),
    "driver starts at 2 s": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 81, driver_starts_at_s=2.0),
        [(SHOT_PROMPT, 49, 0, 49, None), (SHOT_DRIVEN, 81, 1, 80, (0, 81))],
        [(0, 48, 49, SEAM_REFERENCE_ONLY, CARRY_NATIVE_FRAMES)],
        129,
    ),
    "driver starts at 2 s of a 5 s clip": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 161, driver_starts_at_s=2.0, total_seconds=5),
        [(SHOT_PROMPT, 49, 0, 49, None), (SHOT_DRIVEN, 73, 1, 72, (0, 73))],
        [(0, 48, 49, SEAM_REFERENCE_ONLY, CARRY_NATIVE_FRAMES)],
        121,
    ),
    "16 fps prompt shot after the driver": (
        _request(ORDER_DRIVEN_THEN_PROMPT, 81, prompt_engine=A14B),
        [(SHOT_DRIVEN, 81, 0, 81, (0, 81)), (SHOT_PROMPT, 81, 1, 120, None)],
        [(0, 80, 81, SEAM_PINNED, CARRY_DECODED_VIDEO)],
        201,
    ),
    "16 fps prompt shot before the driver": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 81, prompt_engine=A14B),
        [(SHOT_PROMPT, 81, 0, 121, None), (SHOT_DRIVEN, 81, 1, 80, (0, 81))],
        [(0, 80, 121, SEAM_REFERENCE_ONLY, CARRY_NATIVE_FRAMES)],
        201,
    ),
    "Animate-2 prompt shot after the driver is not pinned": (
        _request(ORDER_DRIVEN_THEN_PROMPT, 81, prompt_engine=ANIMATE_PROMPT),
        [(SHOT_DRIVEN, 81, 0, 81, (0, 81)), (SHOT_PROMPT, 41, 1, 40, None)],
        [(0, 80, 81, SEAM_REFERENCE_ONLY, CARRY_DECODED_VIDEO)],
        121,
    ),
    "a short last window borrows from the one before": (
        _request(ORDER_DRIVEN_ONLY, 85),
        [(SHOT_DRIVEN, 69, 0, 69, (0, 69)), (SHOT_DRIVEN, 17, 1, 16, (68, 85))],
        [(0, 68, 69, SEAM_REFERENCE_ONLY, CARRY_DECODED_VIDEO)],
        85,
    ),
    "a driver under the shortest length is held": (
        _request(ORDER_DRIVEN_ONLY, 10),
        [(SHOT_DRIVEN, 17, 0, 17, (0, 17))],
        [],
        17,
    ),
    "loop fills the requested total": (
        _request(ORDER_DRIVEN_ONLY, 40, driver_length_mode="loop", total_seconds=6),
        [(SHOT_DRIVEN, 81, 0, 81, (0, 81)), (SHOT_DRIVEN, 65, 1, 64, (80, 145))],
        [(0, 80, 81, SEAM_REFERENCE_ONLY, CARRY_DECODED_VIDEO)],
        145,
    ),
    "slow stops at half speed": (
        _request(ORDER_DRIVEN_ONLY, 41, driver_length_mode="slow", total_seconds=5),
        [(SHOT_DRIVEN, 81, 0, 81, (0, 81))],
        [],
        81,
    ),
    "lead-in adds its still start to the movement": (
        _request(ORDER_DRIVEN_ONLY, 61, driver_length_mode="lead_in", driver_lead_in_s=1.0),
        [(SHOT_DRIVEN, 69, 0, 69, (0, 69)), (SHOT_DRIVEN, 17, 1, 16, (68, 85))],
        [(0, 68, 69, SEAM_REFERENCE_ONLY, CARRY_DECODED_VIDEO)],
        85,
    ),
    "hold with a total keeps the prompt shot at its default": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 30, driver_length_mode="hold", total_seconds=5),
        [(SHOT_PROMPT, 49, 0, 49, None), (SHOT_DRIVEN, 73, 1, 72, (0, 73))],
        [(0, 48, 49, SEAM_REFERENCE_ONLY, CARRY_NATIVE_FRAMES)],
        121,
    ),
}


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_golden_plan(name: str) -> None:
    request, shots, seams, total = GOLDEN[name]
    plan = plan_two_shot(request)
    assert _shots(plan) == shots
    assert _seams(plan) == seams
    assert plan.total_frames == total
    assert plan.output_fps == 24
    assert (plan.width, plan.height) == PORTRAIT


@pytest.mark.parametrize(
    "asked, prompt_frames, actual",
    [(0.8, 21, 20 / 24), (1.5, 37, 1.5), (2.0, 49, 2.0)],
)
def test_driver_starts_at_is_the_clip_time_of_the_join(
    asked: float, prompt_frames: int, actual: float
) -> None:
    plan = plan_two_shot(_request(ORDER_PROMPT_THEN_DRIVEN, 81, driver_starts_at_s=asked))
    assert plan.shots[0].frame_count == prompt_frames
    assert plan.driver_starts_at_s == pytest.approx(actual)
    assert any("asked" in note for note in plan.warnings) == (abs(actual - asked) > 0.02)


def test_the_join_plan_converts_only_the_16_fps_shot() -> None:
    plan = plan_two_shot(_request(ORDER_DRIVEN_THEN_PROMPT, 81, prompt_engine=A14B))
    assert plan.requires_frame_rate_join
    assert [
        (
            step.shot,
            step.method,
            step.native_fps,
            step.output_fps,
            step.native_frames,
            step.converted_frames,
            step.dropped_frames,
        )
        for step in plan.join
    ] == [
        (0, JOIN_DIRECT, 24, 24, 81, 81, 0),
        (1, JOIN_RIFE_X4_NEAREST, 16, 24, 81, 121, 1),
    ]
    assert any("RIFE" in note for note in plan.warnings)
    direct = plan_two_shot(_request(ORDER_DRIVEN_THEN_PROMPT, 81))
    assert not direct.requires_frame_rate_join
    assert [step.method for step in direct.join] == [JOIN_DIRECT, JOIN_DIRECT]


def test_words_say_what_will_happen() -> None:
    plan = plan_two_shot(_request(ORDER_PROMPT_THEN_DRIVEN, 161, total_seconds=10))
    assert plan.timeline == (
        "0.0-3.4 s: prompt shot (TI2V), 81 frames at 24 fps",
        "3.4-6.7 s: driven shot (Animate), driver frames 0-80",
        "6.7-10.0 s: driven shot (Animate), driver frames 80-160",
    )
    text = " ".join(plan.warnings)
    assert "not pinned" in text
    assert plan.experimental
    assert not plan_two_shot(
        _request(ORDER_DRIVEN_THEN_PROMPT, 81, driven_engine=replace(ANIMATE, experimental=False))
    ).experimental


def test_a_held_driver_and_a_shortened_total_are_said() -> None:
    held = plan_two_shot(_request(ORDER_DRIVEN_ONLY, 10))
    assert any("held" in note for note in held.warnings)
    short = plan_two_shot(
        _request(ORDER_PROMPT_THEN_DRIVEN, 41, driver_starts_at_s=2.0, total_seconds=8)
    )
    assert short.total_frames == 49 + 40
    assert any("8.0 s" in note for note in short.warnings)
    # a lead-in takes room from the movement: 61 driver frames, 24 held still, a 2 s clip shows 25 of them
    cut = plan_two_shot(
        _request(
            ORDER_DRIVEN_ONLY,
            61,
            driver_length_mode="lead_in",
            driver_lead_in_s=1.0,
            total_seconds=2,
        )
    )
    assert "The last 36 driver frame(s) are not used." in cut.warnings


# ---------------------------------------------------------------- refusals

REFUSALS: dict[str, tuple[TwoShotRequest, str, str]] = {
    "mismatched sizes": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 81, prompt_engine=replace(TI2V, width=832, height=480)),
        "sizes",
        "832x480",
    ),
    "a prompt engine as the driven engine": (
        _request(ORDER_DRIVEN_ONLY, 81, driven_engine=TI2V),
        "engine",
        "no driving video",
    ),
    "a driving engine as the prompt engine": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 81, prompt_engine=ANIMATE),
        "engine",
        "driving video",
    ),
    "no prompt engine": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 81, prompt_engine=None),
        "engine",
        "prompt shot",
    ),
    "a prompt engine with nothing to prompt": (
        _request(ORDER_DRIVEN_ONLY, 81, prompt_engine=TI2V),
        "engine",
        "prompt shot",
    ),
    "a rate that cannot reach the 24 fps grid": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 81, prompt_engine=_engine("Thirty", 30, 49)),
        "frame_rate",
        "30 fps",
    ),
    "driven shot over Animate-2's maximum without splitting": (
        _request(ORDER_DRIVEN_ONLY, 161, split_driven=False),
        "driven_too_long",
        "81 frames",
    ),
    "too many shots": (_request(ORDER_DRIVEN_ONLY, 2000), "too_long", "shots"),
    "a total too short for two shots": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 81, total_seconds=1.0),
        "too_short",
        "1.0 s",
    ),
    "a prompt shot longer than its engine makes": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 41, total_seconds=10),
        "prompt_length",
        "TI2V",
    ),
    "a driver start past the longest prompt shot": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 81, driver_starts_at_s=5.0),
        "prompt_length",
        "TI2V",
    ),
    "a driver start before the shortest prompt shot": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 81, driver_starts_at_s=0.1),
        "prompt_length",
        "TI2V",
    ),
    "a driver start when the driver goes first": (
        _request(ORDER_DRIVEN_THEN_PROMPT, 81, driver_starts_at_s=2.0),
        "request",
        "first",
    ),
    "no room after the driver starts": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 81, driver_starts_at_s=3.0, total_seconds=3.2),
        "too_short",
        "3.2 s",
    ),
    "unknown order": (_request("sideways", 81), "request", "order"),
    "zero total": (_request(ORDER_DRIVEN_ONLY, 81, total_seconds=0), "request", "positive"),
    "total not a number": (
        _request(ORDER_DRIVEN_ONLY, 81, total_seconds=float("nan")),
        "request",
        "positive",
    ),
    "negative driver start": (
        _request(ORDER_PROMPT_THEN_DRIVEN, 81, driver_starts_at_s=-1),
        "request",
        "driver starts",
    ),
    "empty driver": (_request(ORDER_DRIVEN_ONLY, 0), "driver", "driving video"),
    "unknown length mode": (
        _request(ORDER_DRIVEN_ONLY, 81, driver_length_mode="stretch"),
        "driver",
        "stretch",
    ),
    "lead-in without a time": (
        _request(ORDER_DRIVEN_ONLY, 81, driver_length_mode="lead_in"),
        "driver",
        "lead-in",
    ),
    "lead-in past the driven part": (
        _request(
            ORDER_DRIVEN_ONLY,
            81,
            driver_length_mode="lead_in",
            driver_lead_in_s=3.0,
            total_seconds=2,
        ),
        "driver",
        "never start",
    ),
}


@pytest.mark.parametrize("name", sorted(REFUSALS))
def test_refusal(name: str) -> None:
    request, code, words = REFUSALS[name]
    with pytest.raises(TwoShotRefused) as raised:
        plan_two_shot(request)
    assert raised.value.code == code, str(raised.value)
    assert words in str(raised.value)


def test_the_sequence_frame_budget_is_refused() -> None:
    # 12 shots of 81 frames is the budget (972): a prompt shot plus eleven full driven shots is within the shot count,
    # one more driven window is not.
    plan = plan_two_shot(_request(ORDER_DRIVEN_ONLY, 961))
    assert len(plan.shots) == MAX_SEQUENCE_SEGMENTS
    assert sum(shot.frame_count for shot in plan.shots) == MAX_SEQUENCE_TOTAL_FRAMES
    with pytest.raises(TwoShotRefused) as raised:
        plan_two_shot(_request(ORDER_PROMPT_THEN_DRIVEN, 961))
    assert raised.value.code == "too_long"


# ---------------------------------------------------------------- determinism and totals


def _sweep() -> list[TwoShotRequest]:
    orders = (ORDER_PROMPT_THEN_DRIVEN, ORDER_DRIVEN_THEN_PROMPT, ORDER_DRIVEN_ONLY)
    requests = []
    for order, frames, mode, total, prompt, starts in itertools.product(
        orders,
        (5, 17, 40, 81, 84, 85, 93, 161, 250, 401),
        LENGTH_MODES,
        (None, 2, 4.3, 6.7, 10),
        (TI2V, A14B),
        (None, 1.9),
    ):
        if order == ORDER_DRIVEN_ONLY and prompt is not TI2V:
            continue
        if order != ORDER_PROMPT_THEN_DRIVEN and starts is not None:
            continue
        requests.append(
            _request(
                order,
                frames,
                driver_length_mode=mode,
                driver_lead_in_s=0.5 if mode == "lead_in" else None,
                total_seconds=total,
                prompt_engine=None if order == ORDER_DRIVEN_ONLY else prompt,
                driver_starts_at_s=starts,
            )
        )
    return requests


def test_every_plan_adds_up() -> None:
    planned = 0
    for request in _sweep():
        try:
            plan = plan_two_shot(request)
        except TwoShotRefused as refused:
            assert str(refused)
            continue
        planned += 1
        assert plan.total_frames == sum(shot.output_frames for shot in plan.shots)
        assert plan.total_frames == sum(
            step.converted_frames - step.dropped_frames for step in plan.join
        )
        position, driver_next = 0, 0
        for index, (shot, step) in enumerate(zip(plan.shots, plan.join, strict=True)):
            engine = request.prompt_engine if shot.kind == SHOT_PROMPT else request.driven_engine
            assert engine is not None
            assert shot.index == step.shot == index
            assert shot.frame_count in engine.policy.legal()
            assert shot.native_fps == engine.policy.fps
            assert shot.overlap_frames == step.dropped_frames == (0 if index == 0 else 1)
            assert shot.output_start == position
            position += shot.output_frames
            if shot.kind == SHOT_DRIVEN:
                assert shot.driver_start == driver_next
                assert shot.driver_end == shot.driver_start + shot.frame_count
                driver_next = shot.driver_end - 1  # the next window repeats this one's last frame
        assert driver_next + 1 == plan.driven_frames
        assert [seam.output_frame for seam in plan.seams] == [
            shot.output_start for shot in plan.shots[1:]
        ]
        assert [seam.carry_frame_index for seam in plan.seams] == [
            shot.frame_count - 1 for shot in plan.shots[:-1]
        ]
        if not plan.requires_frame_rate_join:
            # the sequence assembly's own rule: generated frames less the dropped overlaps
            assert plan.total_frames == sum(s.frame_count - s.overlap_frames for s in plan.shots)
    assert planned > 500


def test_the_same_request_gives_the_same_plan() -> None:
    for request in _sweep()[::7]:
        outcomes = []
        for _ in range(2):
            try:
                outcomes.append(asdict(plan_two_shot(replace(request))))
            except TwoShotRefused as refused:
                outcomes.append((refused.code, str(refused)))
        assert outcomes[0] == outcomes[1]


# ---------------------------------------------------------------- engines read from the catalog


def _spec(workflow_id: str, version: str) -> Any:
    registry = build_default_workflow_registry()
    return next(
        spec
        for spec in registry.list_offerable_specs("comfy")
        if (spec.workflow_id, spec.workflow_version) == (workflow_id, version)
    )


@pytest.mark.parametrize(
    "workflow_id, version, fps, maximum, takes_driver, pins, frames_out",
    [
        ("wan22_ti2v_5b_i2v_v1", "1.3.0", 24, 81, False, True, True),
        ("wan22_i2v_a14b_4step_v1", "1.0.0", 16, 121, False, True, True),
        ("wan_animate2_drive_i2v_v1", "1.3.0", 24, 81, True, False, False),
        ("wan_animate2_prompt_i2v_v1", "1.2.0", 24, 81, False, False, False),
    ],
)
def test_catalog_engines(
    workflow_id: str,
    version: str,
    fps: int,
    maximum: int,
    takes_driver: bool,
    pins: bool,
    frames_out: bool,
) -> None:
    engine = shot_engine(_spec(workflow_id, version), PORTRAIT)
    assert (engine.workflow_id, engine.workflow_version) == (workflow_id, version)
    assert (engine.policy.fps, engine.policy.maximum) == (fps, maximum)
    assert (engine.takes_driver, engine.pins_first_frame, engine.frames_out) == (
        takes_driver,
        pins,
        frames_out,
    )


@pytest.mark.parametrize(
    "workflow_id, version, words",
    [
        ("wan22_i2v_a14b_flf_v1", "1.0.0", "end_anchor"),
        ("wan22_fun_control_5b_canny_i2v_v1", "1.1.0", "exactly as prepared"),
        ("wan22_ti2v_5b_i2v_v1", "1.0.0", "length"),
    ],
)
def test_engines_that_cannot_pair(workflow_id: str, version: str, words: str) -> None:
    with pytest.raises(TwoShotRefused) as raised:
        shot_engine(_spec(workflow_id, version), PORTRAIT)
    assert raised.value.code == "engine"
    assert words in str(raised.value)


def test_the_v1_pairing_plans_from_the_real_catalog() -> None:
    plan = plan_two_shot(
        TwoShotRequest(
            order=ORDER_DRIVEN_THEN_PROMPT,
            driven_engine=shot_engine(_spec("wan_animate2_drive_i2v_v1", "1.3.0"), PORTRAIT),
            prompt_engine=shot_engine(_spec("wan22_ti2v_5b_i2v_v1", "1.3.0"), PORTRAIT),
            driver_frames=81,
        )
    )
    assert plan.total_frames == 129
    assert [seam.kind for seam in plan.seams] == [SEAM_PINNED]
    assert not plan.requires_frame_rate_join


# ---------------------------------------------------------------- names shared with VUX-1 and VUX-6


@pytest.mark.parametrize("mode", [value for value, _label in DRIVER_LENGTH_CHOICES])
def test_every_make_modes_length_choice_plans(mode: str) -> None:
    lead = 0.5 if mode == "lead_in" else None
    plan = plan_two_shot(
        _request(ORDER_DRIVEN_ONLY, 49, driver_length_mode=mode, driver_lead_in_s=lead)
    )
    assert (plan.driver_length_mode, plan.driver_lead_in_s) == (mode, lead)
    assert mode in LENGTH_MODES


def test_an_empty_length_mode_is_the_default() -> None:
    plan = plan_two_shot(_request(ORDER_DRIVEN_ONLY, 49, driver_length_mode=""))
    assert plan.driver_length_mode == "fit_driver"


# ---------------------------------------------------------------- what the card offers (VUX-9f)


def test_the_offered_plan_keeps_both_chosen_lengths_exactly() -> None:
    for driven, prompt in itertools.product(range(17, 82, 4), (17, 49, 73, 81)):
        plan = plan_driven_then_prompt(ANIMATE, TI2V, driven_frames=driven, prompt_frames=prompt)

        assert [(shot.kind, shot.frame_count) for shot in plan.shots] == [
            (SHOT_DRIVEN, driven),
            (SHOT_PROMPT, prompt),
        ]
        assert plan.total_frames == driven + prompt - 1
        assert [seam.kind for seam in plan.seams] == [SEAM_PINNED]


def test_the_offered_clip_never_splits_the_driven_shot() -> None:
    with pytest.raises(TwoShotRefused) as refused:
        plan_driven_then_prompt(ANIMATE, TI2V, driven_frames=121, prompt_frames=49)
    assert refused.value.code == "driven_too_long"


def test_the_option_is_offered_on_animate2_1_4_0_with_the_driven_shot_capped_at_81_frames() -> None:
    """ANIM-121-DEFAULT: 1.4.0 is the picker's Animate-2 (up to 121 frames), so the card must still offer the option on
    it; no two-shot clip with a driven shot over 81 frames has GPU evidence, so the pairing caps the driven shot."""

    (old,) = offered_pairings("wan_animate2_drive_i2v_v1", "1.3.0")
    (new,) = offered_pairings("wan_animate2_drive_i2v_v1", "1.4.0")
    assert (old.driven_max_frames, new.driven_max_frames) == (None, 81)
    assert (new.driven_version, new.prompt_engine_id, new.prompt_version) == (
        "1.4.0", old.prompt_engine_id, old.prompt_version
    )  # fmt: skip
    assert offered_pairings("wan_animate2_drive_i2v_v1", "1.5.0") == ()


def test_nothing_is_offered_after_another_engine_or_version() -> None:
    assert offered_pairings("wan_animate2_drive_i2v_v1", "1.3.0")
    assert not offered_pairings("wan_animate2_drive_i2v_v1", "1.2.0")
    assert not offered_pairings("wan22_ti2v_5b_i2v_v1", "1.3.0")
