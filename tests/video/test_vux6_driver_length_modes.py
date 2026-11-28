"""VUX-6: what happens when a driving video is shorter than the clip (the driver length modes).

Pure plans first (golden frame lists for known lengths), then real FFmpeg preparation (decoded frames must equal the
planned source frames), then the controller and NJR builder (round trip, replay, re-run, refusals, unchanged
default).  FFmpeg cases are skipped when it is absent.  No Comfy, GPU, model or network.
"""

from __future__ import annotations

import hashlib
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from src.pipeline.njr_core_v26 import NormalizedJobRecord, thaw_json
from src.pipeline.replay_input_verification import frozen_input_checks, verify_inputs
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from src.video import motion_source_preparation as prep
from src.video.driver_intent import plan_driver_clip
from src.video.motion_alignment import AlignmentIntent
from src.video.motion_alignment_preparation import (
    AlignedMotionRequest,
    aligned_request_for_form,
    prepare_aligned_motion_source,
    validate_aligned_record,
)
from src.video.motion_intent import LengthPolicy
from src.video.motion_rerun import (
    DRIVER_REPREPARE,
    DRIVER_REUSE,
    driver_rerun_plan,
    intent_snapshot,
    rerun_edits,
    rerun_form_state,
    rerun_submission_form,
)
from src.video.motion_source_plan import (
    DRIVER_LEAD_IN_FIELD,
    DRIVER_LENGTH_MODE_FIELD,
    FPS_CONVERSION_NONE,
    FPS_CONVERSION_WORKFLOW_RATE,
    LENGTH_FIT_DRIVER,
    LENGTH_HOLD,
    LENGTH_LEAD_IN,
    LENGTH_LOOP,
    LENGTH_MODES,
    LENGTH_PING_PONG,
    LENGTH_SLOW,
    MotionSourceContract,
    MotionSourceSettings,
    build_frame_plan,
    explain_plan,
    ffmpeg_filter_chain,
    last_source_frame_needed,
    length_mode_refusal,
    parse_driver_length,
)
from src.video.motion_source_preparation import (
    MotionSourceRequest,
    prepare_for_form,
    prepare_motion_source,
    validate_prepared_record,
)
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_DRIVE_ID,
    WAN_ANIMATE2_RUNTIME_VERSION,
)
from tests.video.motion_420_support import (
    SOURCE_POLICY,
    decode_rgb_frames,
    moving_square_clip,
    source_image,
)
from tests.video.motion_420_support import contract as aligned_contract
from tests.video.test_pr_vid_motion_210_admission import (
    PROMPT_ID,
    _form,
    _inputs,
    _record,
    _stack,
    _submit,
)
from tests.video.test_pr_vid_motion_210_preparation import _clip, _digests, needs_ffmpeg

NONE, CONVERT = FPS_CONVERSION_NONE, FPS_CONVERSION_WORKFLOW_RATE
FUN_ID = "wan22_fun_control_5b_canny_i2v_v1"
ANIMATE = LengthPolicy(minimum=17, maximum=81, step=4, offset=1, fps=24, default=41)


def _contract(frames: int = 17) -> MotionSourceContract:
    return MotionSourceContract(WAN_ANIMATE2_DRIVE_ID, "1.3.0", frames, 24, "rev", "rule")


def _plan(
    mode: str,
    *,
    available: int,
    rate: int = 24,
    conversion: str = CONVERT,
    start: int = 0,
    lead: float | None = None,
    frames: int = 17,
):
    settings = MotionSourceSettings(
        start_frame=start, fps_conversion=conversion, length_mode=mode, driver_lead_in_s=lead
    )
    return build_frame_plan(
        settings, _contract(frames), rate=Fraction(rate), available_frames=available
    )


# ------------------------------------------------------------------ frame sequences per mode


def test_the_six_modes_are_the_designs_names():
    assert LENGTH_MODES == ("fit_driver", "hold", "loop", "ping_pong", "slow", "lead_in")


def test_the_lead_in_has_its_own_key_apart_from_the_offset_into_the_driver():
    """The mode table (VUX-1) uses ``driver.start_s`` for the position inside the driver video."""

    assert (DRIVER_LENGTH_MODE_FIELD, DRIVER_LEAD_IN_FIELD) == (
        "driver_length_mode",
        "driver_lead_in_s",
    )
    with pytest.raises(ValueError, match="needs a lead-in"):
        parse_driver_length("lead_in", None)


@pytest.mark.parametrize("mode", [LENGTH_FIT_DRIVER, LENGTH_HOLD])
def test_fit_and_hold_hold_the_last_frame(mode):
    plan = _plan(mode, available=5)
    assert list(plan.source_indices) == [0, 1, 2, 3, 4] + [4] * 12
    assert plan.held_frames == 12


def test_loop_plays_the_movement_again_from_its_start():
    plan = _plan(LENGTH_LOOP, available=5)
    assert list(plan.source_indices) == [0, 1, 2, 3, 4] * 3 + [0, 1]
    assert plan.held_frames == 0


def test_ping_pong_plays_forward_then_back_without_doubling_the_ends():
    plan = _plan(LENGTH_PING_PONG, available=5)
    assert list(plan.source_indices) == [0, 1, 2, 3, 4, 3, 2, 1] * 2 + [0]
    assert plan.held_frames == 0


@pytest.mark.parametrize("mode", [LENGTH_LOOP, LENGTH_PING_PONG, LENGTH_SLOW])
def test_a_one_frame_driver_is_a_still(mode):
    assert set(_plan(mode, available=1).source_indices) == {0}


def test_slow_stretches_the_driver_over_the_clip_by_repeating_frames():
    plan = _plan(LENGTH_SLOW, available=12)
    expected = [0, 1, 1, 2, 3, 4, 4, 5, 6, 6, 7, 8, 8, 9, 10, 11, 11]
    assert list(plan.source_indices) == expected
    assert plan.held_frames == 0
    assert plan.speed == Fraction(12, 17)


def test_slow_never_goes_below_half_speed_and_holds_the_rest_with_a_warning():
    plan = _plan(LENGTH_SLOW, available=5)
    assert list(plan.source_indices) == [0, 1, 1, 2, 2, 3, 3, 4, 4] + [4] * 8
    assert plan.held_frames == 8
    assert plan.speed == Fraction(1, 2)
    assert any(line.startswith("Warning:") for line in explain_plan(plan, _contract()))


def test_lead_in_holds_the_first_frame_then_plays_the_driver():
    plan = _plan(LENGTH_LEAD_IN, available=5, lead=0.25)  # 6 frames at 24 fps
    assert list(plan.source_indices) == [0] * 6 + [0, 1, 2, 3, 4] + [4] * 6
    assert plan.held_frames == 6


def test_loop_repeats_the_converted_movement_not_the_raw_source_frames():
    # 3 frames at 12 fps are 6 frames of movement at 24 fps.
    plan = _plan(LENGTH_LOOP, available=3, rate=12)
    assert list(plan.source_indices) == ([0, 1, 1, 2, 2, 2] * 3)[:17]


def test_without_conversion_the_loop_period_is_the_source_frames():
    plan = _plan(LENGTH_LOOP, available=4, rate=12, conversion=NONE)
    assert list(plan.source_indices) == ([0, 1, 2, 3] * 5)[:17]


@pytest.mark.parametrize("mode", [LENGTH_HOLD, LENGTH_LOOP, LENGTH_PING_PONG, LENGTH_SLOW])
@pytest.mark.parametrize("rate", [24, 12, 30, 60])
def test_a_driver_that_covers_the_clip_gives_the_default_frames(mode, rate):
    settings = MotionSourceSettings(fps_conversion=CONVERT)
    needed = last_source_frame_needed(settings, _contract(81), Fraction(rate)) + 1
    default = _plan(LENGTH_FIT_DRIVER, available=needed, rate=rate, frames=81)
    plan = _plan(mode, available=needed, rate=rate, frames=81)
    assert plan.source_indices == default.source_indices
    assert plan.held_frames == 0


@pytest.mark.parametrize("mode", LENGTH_MODES)
def test_every_mode_keeps_the_operator_window_start(mode):
    lead = 0.25 if mode == LENGTH_LEAD_IN else None
    base = _plan(mode, available=5, lead=lead)
    shifted = _plan(mode, available=5, lead=lead, start=3)
    assert list(shifted.source_indices) == [index + 3 for index in base.source_indices]


@pytest.mark.parametrize("mode", LENGTH_MODES)
def test_the_window_read_never_goes_past_what_the_default_reads(mode):
    lead = 0.25 if mode == LENGTH_LEAD_IN else None
    settings = MotionSourceSettings(fps_conversion=CONVERT, length_mode=mode, driver_lead_in_s=lead)
    default = MotionSourceSettings(fps_conversion=CONVERT)
    contract = _contract(81)
    assert last_source_frame_needed(settings, contract, Fraction(30)) == last_source_frame_needed(
        default, contract, Fraction(30)
    )


def test_a_lead_in_that_leaves_no_room_for_the_driver_is_refused():
    with pytest.raises(ValueError, match="never start"):
        _plan(LENGTH_LEAD_IN, available=5, lead=1.0)  # 24 frames of a 17-frame clip
    with pytest.raises(ValueError, match="never start"):
        last_source_frame_needed(
            MotionSourceSettings(length_mode=LENGTH_LEAD_IN, driver_lead_in_s=1.0),
            _contract(),
            Fraction(24),
        )


@pytest.mark.parametrize(
    "bad",
    [
        {"length_mode": "bounce"},
        {"length_mode": LENGTH_LEAD_IN},  # no lead-in time
        {"length_mode": LENGTH_LEAD_IN, "driver_lead_in_s": 0.0},
        {"length_mode": LENGTH_LEAD_IN, "driver_lead_in_s": 0.01},  # not even one frame
        {"length_mode": LENGTH_LEAD_IN, "driver_lead_in_s": float("nan")},
        {"length_mode": LENGTH_LOOP, "driver_lead_in_s": 0.5},
    ],
)
def test_bad_length_settings_are_refused(bad):
    with pytest.raises(ValueError):
        build_frame_plan(
            MotionSourceSettings(**bad), _contract(), rate=Fraction(24), available_frames=5
        )


def test_the_form_values_are_parsed_and_the_start_only_matters_for_lead_in():
    assert parse_driver_length(None, None) == (LENGTH_FIT_DRIVER, None)
    assert parse_driver_length("", "") == (LENGTH_FIT_DRIVER, None)
    assert parse_driver_length("loop", "0.8") == (LENGTH_LOOP, None)
    assert parse_driver_length("lead_in", "0.8") == (LENGTH_LEAD_IN, 0.8)
    for mode, start in (("bounce", None), ("lead_in", None), ("lead_in", "soon"), ("lead_in", -1)):
        with pytest.raises(ValueError):
            parse_driver_length(mode, start)


def test_the_default_settings_and_filter_chain_are_what_they_were():
    settings = MotionSourceSettings()
    assert settings.to_record() == {"start_frame": 0, "end_frame": None, "fps_conversion": "none"}
    plan = _plan(LENGTH_FIT_DRIVER, available=5)
    assert set(plan.to_record()) == {
        "source_indices",
        "window_frames",
        "held_frames",
        "output_fps",
        "output_rate",
    }
    assert "shuffleframes" not in ffmpeg_filter_chain(plan)


def test_a_non_default_mode_is_recorded_in_the_settings_and_plan():
    plan = _plan(LENGTH_LEAD_IN, available=5, lead=0.25)
    assert plan.settings.to_record()["length_mode"] == "lead_in"
    assert plan.settings.to_record()["driver_lead_in_s"] == 0.25
    assert plan.to_record()["lead_in_frames"] == 6
    assert _plan(LENGTH_LOOP, available=5).to_record()["movement_frames"] == 5
    assert _plan(LENGTH_SLOW, available=12).to_record()["speed"] == round(12 / 17, 4)


def test_only_a_sequence_that_goes_back_needs_the_reordering_filter():
    assert "shuffleframes" in ffmpeg_filter_chain(_plan(LENGTH_LOOP, available=5))
    assert "shuffleframes" in ffmpeg_filter_chain(_plan(LENGTH_PING_PONG, available=5))
    assert "shuffleframes" not in ffmpeg_filter_chain(_plan(LENGTH_SLOW, available=12))
    assert "shuffleframes" not in ffmpeg_filter_chain(_plan(LENGTH_LEAD_IN, available=5, lead=0.25))


@pytest.mark.parametrize("mode", [LENGTH_LOOP, LENGTH_PING_PONG, LENGTH_SLOW, LENGTH_LEAD_IN])
def test_the_explanation_names_the_mode_and_never_claims_nothing_is_repeated(mode):
    lead = 0.25 if mode == LENGTH_LEAD_IN else None
    text = " ".join(
        explain_plan(_plan(mode, available=12, conversion=NONE, lead=lead), _contract())
    )
    word = {
        LENGTH_LOOP: "Loop:",
        LENGTH_PING_PONG: "Back and forth:",
        LENGTH_SLOW: "Slowed:",
        LENGTH_LEAD_IN: "Lead-in:",
    }[mode]
    assert word in text
    assert "nothing is omitted or repeated" not in text


# ------------------------------------------------------------------ the driver intent (seconds)


@pytest.mark.parametrize(
    ("mode", "requested", "window", "start", "frames", "line"),
    [
        ("fit_driver", None, 2.0, None, 45, "Driver 2.0 s · clip 1.9 s"),
        ("hold", None, 2.0, None, 81, "Driver 2.0 s · clip 3.4 s · holds the last pose"),
        ("loop", None, 2.0, None, 81, "Driver 2.0 s · clip 3.4 s · looped"),
        ("ping_pong", None, 2.0, None, 81, "Driver 2.0 s · clip 3.4 s · back and forth"),
        ("slow", None, 2.0, None, 81, "Driver 2.0 s · clip 3.4 s · slowed to 59% speed"),
        ("loop", 2.0, 1.0, None, 49, "Driver 1.0 s · clip 2.0 s · looped"),
        (
            "slow",
            None,
            1.0,
            None,
            45,
            "Driver 1.0 s · clip 1.9 s (slowest is 50% speed) · slowed to 53% speed",
        ),
        (
            "lead_in",
            None,
            2.0,
            0.8,
            65,
            "Driver 2.0 s · clip 2.7 s · still for 0.8 s, then the driver",
        ),
        ("loop", 2.0, 5.0, None, 49, "Driver 5.0 s · clip 2.0 s"),  # long enough: nothing repeats
    ],
)
def test_the_mode_decides_how_long_a_short_drivers_clip_is(
    mode, requested, window, start, frames, line
):
    plan = plan_driver_clip(requested, ANIMATE, window, length_mode=mode, driver_lead_in_s=start)
    assert (plan.frames, plan.line) == (frames, line)
    assert plan.length_mode == mode
    assert plan.choice.requested_seconds == requested


def test_a_lead_in_at_or_after_the_end_of_the_clip_is_refused_in_words():
    with pytest.raises(ValueError, match="never start"):
        plan_driver_clip(2.0, ANIMATE, 3.0, length_mode="lead_in", driver_lead_in_s=2.5)


# ------------------------------------------------------------------ real preparation

SOURCE_FRAMES = 5


def _expected_for(mode: str) -> tuple[list[int], float | None]:
    lead = 0.25 if mode == LENGTH_LEAD_IN else None
    return list(_plan(mode, available=SOURCE_FRAMES, lead=lead).source_indices), lead


def _prepare_mode(clip: Path, tmp_path: Path, mode: str, lead: float | None = None, **kw: Any):
    return prepare_motion_source(
        MotionSourceRequest(
            str(clip),
            _contract(),
            unit="frames",
            fps_conversion=CONVERT,
            length_mode=mode,
            driver_lead_in_s=lead,
            **kw,
        ),
        output_root=tmp_path / "out",
    )


@needs_ffmpeg
@pytest.mark.parametrize("mode", LENGTH_MODES)
def test_the_prepared_file_holds_exactly_the_modes_frames_in_order(tmp_path, mode):
    clip = _clip(tmp_path, rate="24", frames=SOURCE_FRAMES)
    source = _digests(clip)
    expected, lead = _expected_for(mode)
    outcome = _prepare_mode(clip, tmp_path, mode, lead)

    assert outcome.prepared, outcome.message
    record = outcome.record
    derived = Path(record["derived"]["path"])
    assert _digests(derived) == [source[index] for index in expected]
    assert record["plan"]["source_indices"] == expected
    assert record["processing"]["lossless"] is True  # the clip's own pixels, only reordered
    assert record["derived"]["frame_rate"] == "24/1"
    assert derived.stem == hashlib.sha256(derived.read_bytes()).hexdigest()
    assert record["settings"].get("length_mode", "fit_driver") == mode
    validate_prepared_record(record, original_path=clip, contract=_contract())

    again = _prepare_mode(clip, tmp_path, mode, lead)
    assert again.record == record  # deterministic: same bytes, same name, same record


@needs_ffmpeg
@pytest.mark.parametrize("mode", [LENGTH_LOOP, LENGTH_PING_PONG, LENGTH_SLOW])
def test_a_full_length_clip_from_a_two_second_driver_is_exact(tmp_path, mode):
    clip = _clip(tmp_path, rate="30", frames=60)
    source = _digests(clip)
    outcome = prepare_motion_source(
        MotionSourceRequest(str(clip), _contract(81), fps_conversion=CONVERT, length_mode=mode),
        output_root=tmp_path / "out",
    )
    assert outcome.prepared, outcome.message
    indices = outcome.record["plan"]["source_indices"]
    assert len(indices) == 81 and outcome.record["plan"]["held_frames"] == 0
    assert _digests(Path(outcome.record["derived"]["path"])) == [source[i] for i in indices]


@needs_ffmpeg
def test_a_ten_bit_driver_is_looped_without_changing_its_pixels(tmp_path):
    clip = _clip(tmp_path, rate="24", frames=SOURCE_FRAMES, pix_fmt="yuv420p10le")
    source = _digests(clip, "yuv420p10le")
    expected, _ = _expected_for(LENGTH_PING_PONG)
    outcome = _prepare_mode(clip, tmp_path, LENGTH_PING_PONG)
    assert outcome.prepared, outcome.message
    assert _digests(Path(outcome.record["derived"]["path"]), "yuv420p10le") == [
        source[index] for index in expected
    ]


@needs_ffmpeg
def test_a_large_driver_is_scaled_to_cover_and_looped(tmp_path):
    clip = _clip(tmp_path, rate="24", frames=SOURCE_FRAMES, size="320x240")
    outcome = _prepare_mode(clip, tmp_path, LENGTH_LOOP, cover=(64, 96))
    assert outcome.prepared, outcome.message
    assert (outcome.record["derived"]["width"], outcome.record["derived"]["height"]) == (128, 96)
    digests = _digests(Path(outcome.record["derived"]["path"]))
    assert digests == (digests[:5] * 4)[:17] and len(set(digests)) == 5


@needs_ffmpeg
@pytest.mark.parametrize("mode", LENGTH_MODES)
def test_an_aligned_preparation_follows_the_same_frame_plan(tmp_path, mode):
    clip = moving_square_clip(tmp_path / "square.mp4", frames=SOURCE_FRAMES)
    image = source_image(tmp_path / "source.png")
    expected, lead = _expected_for(mode)
    request = AlignedMotionRequest(
        str(clip),
        aligned_contract(17),
        str(image),
        SOURCE_POLICY,
        AlignmentIntent(scale=0.9),
        unit="frames",
        fps_conversion=CONVERT,
        length_mode=mode,
        driver_lead_in_s=lead,
    )
    outcome = prepare_aligned_motion_source(request, output_root=tmp_path / "out")

    assert outcome.prepared, outcome.message
    record = outcome.record
    assert record["plan"]["source_indices"] == expected
    assert record["settings"].get("length_mode", "fit_driver") == mode
    frames = decode_rgb_frames(Path(record["derived"]["path"]))
    assert len(frames) == 17
    for slot, index in enumerate(expected):  # equal source frames give equal output frames
        assert (frames[slot] == frames[expected.index(index)]).all()
    validate_aligned_record(record, original_path=clip, contract=aligned_contract(17))


# ------------------------------------------------------------------ the engine refuses what it cannot do


def _spec(controller: Any, workflow_id: str, version: str) -> Any:
    return controller._njr_builder.spec_for(
        {"workflow_id": workflow_id, "workflow_version": version, "experimental_opt_in": True}
    )


def test_only_the_animate_driver_offers_the_new_modes(tmp_path):
    controller, _service = _stack(tmp_path)
    animate = _spec(controller, WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_RUNTIME_VERSION)
    fun = _spec(controller, FUN_ID, "1.0.0")
    prompt = _spec(controller, PROMPT_ID, WAN_ANIMATE2_RUNTIME_VERSION)
    for mode in LENGTH_MODES:
        assert length_mode_refusal(animate, mode) == ""
    assert length_mode_refusal(fun, LENGTH_FIT_DRIVER) == ""
    assert length_mode_refusal(prompt, LENGTH_FIT_DRIVER) == ""
    for mode in LENGTH_MODES[1:]:
        assert "Loop the driver" in length_mode_refusal(fun, LENGTH_LOOP)
        assert length_mode_refusal(fun, mode)
        assert "no driving video" in length_mode_refusal(prompt, mode)


def test_preparing_a_mode_the_engine_cannot_run_fails_with_the_reason(tmp_path):
    controller, _service = _stack(tmp_path)
    fun = _spec(controller, FUN_ID, "1.0.0")
    request = {"driver_length_mode": "loop", "fps_conversion": CONVERT}
    outcome = prepare_for_form(
        fun, {"pose_video_path": "x.mp4", "frame_count": 17}, request, tmp_path / "out"
    )
    assert not outcome.prepared and outcome.code == "unavailable"
    assert "Loop the driver" in outcome.message
    animate = _spec(controller, WAN_ANIMATE2_DRIVE_ID, "1.2.0")
    aligned = aligned_request_for_form(
        animate,
        {"pose_video_path": "x.mp4", "frame_count": 17, "source_image_path": "y.png"},
        {"driver_length_mode": "lead_in", "driver_lead_in_s": 0.5, "intent": AlignmentIntent()},
    )
    assert (aligned.window().length_mode, aligned.window().driver_lead_in_s) == ("lead_in", 0.5)


def test_the_form_request_carries_the_mode_into_the_preparation(tmp_path, monkeypatch):
    controller, _service = _stack(tmp_path)
    animate = _spec(controller, WAN_ANIMATE2_DRIVE_ID, WAN_ANIMATE2_RUNTIME_VERSION)
    seen: list[MotionSourceRequest] = []

    def fake(request, **_kwargs):
        seen.append(request)
        return prep.PreparationOutcome(status="failed")

    monkeypatch.setattr(prep, "prepare_motion_source", fake)
    form = {"pose_video_path": "x.mp4", "frame_count": 17}
    prepare_for_form(animate, form, {"driver_length_mode": "lead_in", "driver_lead_in_s": 0.5}, "o")
    prepare_for_form(animate, form, {"driver_length_mode": "loop", "driver_lead_in_s": 0.5}, "o")
    prepare_for_form(animate, form, {}, "o")
    assert [(r.length_mode, r.driver_lead_in_s) for r in seen] == [
        ("lead_in", 0.5),
        ("loop", None),
        ("fit_driver", None),
    ]


# ------------------------------------------------------------------ NJR, replay, re-run, refusal


def _mode_record(
    tmp_path: Path, clip: Path, mode: str, lead: float | None = None
) -> dict[str, Any]:
    record = _record(tmp_path, clip, conversion=CONVERT)
    record["settings"]["length_mode"] = mode
    record["settings"]["requested"] = {"start": 0.0, "end": None, "unit": "seconds"}
    if lead is not None:
        record["settings"]["driver_lead_in_s"] = lead
    return record


def _settings(njr: Any) -> dict[str, Any]:
    return thaw_json(njr.config["video_workflow"]["motion_source_preparation"]["settings"])


@pytest.mark.parametrize(("mode", "lead"), [("loop", None), ("lead_in", 0.5)])
def test_the_job_records_the_mode_and_it_survives_serialisation_and_replay(tmp_path, mode, lead):
    controller, service = _stack(tmp_path)
    source, clip = _inputs(tmp_path)
    record = _mode_record(tmp_path, clip, mode, lead)
    extra = {"driver_length_mode": mode}
    if lead is not None:
        extra["driver_lead_in_s"] = lead
    njr = _submit(controller, service, source, _form(clip, record, **extra))

    wanted = {"length_mode": mode, **({"driver_lead_in_s": lead} if lead is not None else {})}
    assert wanted.items() <= _settings(njr).items()
    provenance = njr.extra_metadata["video_workflow"]["motion_source_preparation"]["settings"]
    assert wanted.items() <= thaw_json(provenance).items()

    loaded = NormalizedJobRecord.from_dict(njr.to_dict())
    assert _settings(loaded) == _settings(njr)
    replay = compile_replay_intent(ReplayIntent(loaded))
    assert replay.job_id != njr.job_id
    assert thaw_json(replay.config["video_workflow"]) == thaw_json(njr.config["video_workflow"])
    assert verify_inputs(frozen_input_checks(replay)) == []


def test_a_record_made_with_a_mode_keeps_it_when_the_form_does_not_say(tmp_path):
    controller, service = _stack(tmp_path)
    source, clip = _inputs(tmp_path)
    record = _mode_record(tmp_path, clip, "ping_pong")
    njr = _submit(controller, service, source, _form(clip, record))
    assert _settings(njr)["length_mode"] == "ping_pong"


@pytest.mark.parametrize(
    ("recorded", "form", "words"),
    [
        (None, {"driver_length_mode": "loop"}, "Prepare the driver"),
        (("fit_driver", None), {"driver_length_mode": "loop"}, "Prepare the driver again"),
        (("loop", None), {"driver_length_mode": "fit_driver"}, "Prepare the driver again"),
        (("lead_in", 0.5), {"driver_length_mode": "lead_in", "driver_lead_in_s": 0.8}, "again"),
        (("loop", None), {"driver_length_mode": "sideways"}, "Unknown driver length mode"),
        (("sideways", None), {}, "Unknown driver length mode"),
    ],
)
def test_a_job_is_never_admitted_with_another_mode_than_it_was_asked_for(
    tmp_path, recorded, form, words
):
    controller, service = _stack(tmp_path)
    source, clip = _inputs(tmp_path)
    record = None
    if recorded is not None:
        record = _mode_record(tmp_path, clip, *recorded)
    with pytest.raises(ValueError, match=words):
        controller.submit_video_workflow_job(
            source_image_path=source, form_data=_form(clip, record, **form)
        )
    assert service.calls == []


def test_a_workflow_without_a_driving_video_refuses_a_mode(tmp_path):
    controller, service = _stack(tmp_path)
    source, clip = _inputs(tmp_path)
    form = _form(
        clip,
        workflow_id=PROMPT_ID,
        operator_controls={},
        pose_video_path="",
        driver_length_mode="loop",
    )
    with pytest.raises(ValueError, match="no driving video"):
        controller.submit_video_workflow_job(source_image_path=source, form_data=form)
    assert service.calls == []


def test_saying_the_default_changes_nothing_about_the_job(tmp_path):
    controller, service = _stack(tmp_path)
    source, clip = _inputs(tmp_path)
    for record in (None, _record(tmp_path, clip)):
        plain = _submit(controller, service, source, _form(clip, record))
        said = _submit(
            controller,
            service,
            source,
            _form(clip, record, driver_length_mode="fit_driver", driver_lead_in_s=""),
        )
        assert thaw_json(said.config) == thaw_json(plain.config)
        assert thaw_json(said.extra_metadata) == thaw_json(plain.extra_metadata)
        assert "length_mode" not in str(thaw_json(plain.config))


@pytest.mark.parametrize(("mode", "lead"), [("loop", None), ("lead_in", 0.5)])
def test_a_re_run_reuses_or_re_prepares_with_the_same_mode(tmp_path, mode, lead):
    controller, service = _stack(tmp_path)
    source, clip = _inputs(tmp_path)
    record = _mode_record(tmp_path, clip, mode, lead)
    parent = _submit(controller, service, source, _form(clip, record))
    snapshot = intent_snapshot(parent)
    form = rerun_form_state(snapshot)
    assert form["driver_length_mode"] == mode and form.get("driver_lead_in_s") == lead
    assert rerun_edits(snapshot, form) == ()
    # The desktop tab holds no widget for the mode (VUX-7): leaving it out is not an edit.
    unsaid = {k: v for k, v in form.items() if k not in ("driver_length_mode", "driver_lead_in_s")}
    assert rerun_edits(snapshot, unsaid) == ()

    reuse = driver_rerun_plan(snapshot, snapshot.frame_count, verify=lambda p, s: True)
    assert reuse.action == DRIVER_REUSE
    again = driver_rerun_plan(snapshot, 65, verify=lambda p, s: p == snapshot.driver.path)
    assert again.action == DRIVER_REPREPARE
    assert again.request["driver_length_mode"] == mode
    assert again.request.get("driver_lead_in_s") == lead

    submission = rerun_submission_form(
        snapshot, snapshot, ANIMATE, driver=reuse, experimental_opt_in=True
    )
    submission["seed"] = "7"
    controller.submit_video_workflow_job(
        source_image_path=snapshot.source_image_path, form_data=submission
    )
    assert _settings(service.calls[-1][0])["length_mode"] == mode


def test_a_re_run_of_a_prepared_driver_job_points_at_the_original_clip(tmp_path):
    controller, service = _stack(tmp_path)
    source, clip = _inputs(tmp_path)
    record = _record(tmp_path, clip)
    parent = _submit(controller, service, source, _form(clip, record))
    snapshot = intent_snapshot(parent)

    # The job runs the prepared copy; a re-run starts again from the operator's own clip.
    assert snapshot.driver.path == record["original"]["path"]
    assert snapshot.driver.sha256 == record["original"]["sha256"]
    checked: list[str] = []
    driver_rerun_plan(
        snapshot, 65, verify=lambda p, s: bool(checked.append(p)) or "prepared" not in p
    )
    assert record["original"]["path"] in checked

    plan = driver_rerun_plan(snapshot, snapshot.frame_count, verify=lambda p, s: True)
    submission = rerun_submission_form(
        snapshot, snapshot, ANIMATE, driver=plan, experimental_opt_in=True
    )
    submission["seed"] = "7"
    controller.submit_video_workflow_job(
        source_image_path=snapshot.source_image_path, form_data=submission
    )
    child = service.calls[-1][0]
    assert child.config["video_workflow"]["pose_video_path"] == record["derived"]["path"]


def test_a_re_run_of_a_default_driver_job_says_nothing_new(tmp_path):
    controller, service = _stack(tmp_path)
    source, clip = _inputs(tmp_path)
    parent = _submit(controller, service, source, _form(clip, _record(tmp_path, clip)))
    snapshot = intent_snapshot(parent)
    assert not {"driver_length_mode", "driver_lead_in_s"} & set(rerun_form_state(snapshot))
    plan = driver_rerun_plan(snapshot, 65, verify=lambda p, s: p == snapshot.driver.path)
    assert "driver_length_mode" not in plan.request


def test_the_preparation_panel_session_asks_for_the_mode_and_goes_stale_when_it_changes():
    from src.gui.view_contracts.video_motion_prep_contract import (
        MotionPreparationSession,
        PrepInputs,
    )

    session = MotionPreparationSession(prepare=lambda *_a: None)
    inputs = PrepInputs(
        available=True,
        clip_path="a.mp4",
        frame_count=41,
        length_mode="lead_in",
        driver_lead_in_s=0.5,
    )
    work = session.begin(inputs)
    assert work.request["driver_length_mode"] == "lead_in"
    assert work.request["driver_lead_in_s"] == 0.5
    session.clear()
    plain = session.begin(PrepInputs(available=True, clip_path="a.mp4", frame_count=41))
    assert not {"driver_length_mode", "driver_lead_in_s"} & set(plain.request)
    assert plain.request == {"start": 0.0, "end": None, "unit": "seconds", "fps_conversion": "none"}
    assert inputs.key() != PrepInputs(available=True, clip_path="a.mp4", frame_count=41).key()
