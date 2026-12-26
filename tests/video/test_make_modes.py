"""VUX-1: the shared table of Make modes (``docs/work_packages/VIDEO-UX_video_workflow_redesign.md`` 4.3, 4.15).

The engine facts come from the real catalog records the desktop and the phone are given.
"""

from __future__ import annotations

import json

import pytest

from src.controller.video_workflow_controller import VideoWorkflowController
from src.video import make_modes as mm
from src.video.clip_finishing import FINISH_LOOP_MODES
from src.video.sequence_admission import workflow_segment_errors
from src.video.workflow_catalog import build_builtin_workflow_specs
from src.video.workflow_registry import build_default_workflow_registry
from src.video.workflow_tasks import TASKS, eligible_workflows

MODE_IDS = ("animate", "follow_clip", "between_images", "continue_clip", "sequence")

DRIVE_ENGINE = "wan_animate2_drive_i2v_v1"
RETIRED_ENGINE = "wan_animate2_prompt_i2v_v1"
HUNYUAN = ("hunyuan_video15_i2v_480p_12step_v1", "hunyuan_video15_i2v_480p_8step_v1")
RETIRED = {RETIRED_ENGINE, *HUNYUAN}
PATH_ENGINE = "wan21_wanmove_i2v_v1"  # MOVE-A: excluded until a drawing screen exists


@pytest.fixture(scope="module")
def records() -> list[dict]:
    return VideoWorkflowController(app_controller=None).list_workflow_specs()


def _record(records: list[dict], workflow_id: str) -> dict:
    return next(record for record in records if record["workflow_id"] == workflow_id)


def _control_ids(task_id: str, record: dict) -> set[str]:
    return {
        control.control_id for card in mm.cards_for(task_id, record) for control in card.controls
    }


# ---------------------------------------------------------------- table invariants


def test_the_five_make_modes_in_bar_order() -> None:
    assert mm.MAKE_MODES_VERSION == 1
    assert tuple(mode.task_id for mode in mm.MAKE_MODES) == MODE_IDS
    assert set(MODE_IDS) < {task.task_id for task in TASKS}  # saved task ids are unchanged


def test_phone_tokens_are_stable() -> None:
    assert {mode.task_id: mode.phone_token for mode in mm.MAKE_MODES} == {
        "animate": "prompt",
        "follow_clip": "driver",
        "between_images": "end_image",
        "continue_clip": "continue",
        "sequence": "",  # not on the phone yet
    }
    assert mm.mode_for_phone_token("driver").task_id == "follow_clip"
    for token in ("", "variants", "nope"):
        with pytest.raises(KeyError):
            mm.mode_for_phone_token(token)


def test_many_images_is_a_switch_on_prompt_only_motion() -> None:
    assert mm.mode_for_task("batch").task_id == "animate"
    for task in TASKS:
        mm.mode_for_task(task.task_id)  # every persisted task id still resolves
    with pytest.raises(KeyError):
        mm.mode_for_task("experiment")  # D1: no Experiment mode


@pytest.mark.parametrize("task_id", MODE_IDS)
def test_controls_are_unique_and_every_card_has_one(task_id: str) -> None:
    mode = mm.mode_for_task(task_id)
    ids = [control.control_id for card in mode.cards for control in card.controls]
    assert len(ids) == len(set(ids))
    assert len({card.card_id for card in mode.cards}) == len(mode.cards)
    assert all(card.controls and card.title for card in mode.cards if card.card_id != "run")
    for card in mode.cards:
        for control in card.controls:
            assert control.label
            assert control.placement in (mm.SHOWN, mm.FINISH, mm.ADVANCED)
            assert control.descriptor_key in ("", *mm.DESCRIPTOR_KEYS)


def test_descriptor_vocabulary_is_the_designs_and_all_of_it_is_used() -> None:
    assert mm.DESCRIPTOR_KEYS == (
        "prompt",
        "motion",
        "preset",
        "duration_seconds",
        "seed",
        "workflow_id",
        "aspect",
        "smooth",
        "finish.loop",
        "finish.trim_start_s",
        "finish.trim_end_s",
        "finish.upscale",
        "driver.asset_id",
        "driver.length_mode",
        "driver.start_s",
        "driver.lead_in_s",
        "two_shot.order",
        "two_shot.prompt_engine",
        "two_shot.prompt",
        "align.move_x_pct",
        "align.move_y_pct",
        "align.size_pct",
        "align.mirror",
    )
    used = {key for mode in mm.MAKE_MODES for key in mode.descriptor_keys}
    assert used == set(mm.DESCRIPTOR_KEYS)


def test_descriptor_keys_per_mode() -> None:
    common = {"prompt", "smooth", "finish.loop", "finish.trim_start_s", "finish.trim_end_s"}
    common |= {"finish.upscale", "seed"}
    driver = {"driver.asset_id", "driver.length_mode", "driver.start_s", "driver.lead_in_s"}
    driver |= {"align.move_x_pct", "align.move_y_pct", "align.size_pct", "align.mirror"}
    driver |= {"two_shot.order", "two_shot.prompt_engine", "two_shot.prompt"}  # VUX-9f
    sized = {"duration_seconds", "aspect", "workflow_id"}
    assert {mode.task_id: set(mode.descriptor_keys) for mode in mm.MAKE_MODES} == {
        "animate": common | sized | {"motion", "preset"},
        "follow_clip": common | sized | {"preset"} | driver,
        "between_images": common | sized,
        # a continuation inherits its engine and shape
        "continue_clip": common | {"duration_seconds", "motion", "preset"},
        # a sequence's movement and length are per shot
        "sequence": common | {"aspect", "workflow_id"},
    }


# ---------------------------------------------------------------- the 4.3 matrix and the words

# (card id, card title, [(control id, label, placement[, "read_only"])]), exactly the design's 4.3 table.
_FINISH = [
    ("loop", "Loop", "finish"),
    ("trim_start", "Trim start (s)", "finish"),
    ("trim_end", "Trim end (s)", "finish"),
    ("upscale", "Upscale ×2 (experimental)", "finish"),
]
_ENGINE = [
    ("engine", "Engine", "advanced"),
    ("show_experimental", "Show experimental", "advanced"),
    ("seed", "Seed", "advanced"),
    ("avoid", "Avoid", "advanced"),
]
_LENGTH = ("length", "Length", "shown")
_SHAPE = ("shape", "Shape", "shown")
_SMOOTH = ("smooth", "Smooth playback", "shown")
_RUN = ("run", "", [("preview_plan", "Preview plan", "shown"), ("queue", "Queue", "shown")])
_VARIANTS = ("try_variants", "Try variants", [("vary", "Vary", "shown")])

EXPECTED = {
    "animate": [
        (
            "source",
            "Source image",
            [
                ("source_image", "Source image", "shown"),
                ("several_images", "Several images", "shown"),
            ],
        ),
        (
            "what_happens",
            "What happens",
            [
                ("prompt", "What happens", "shown"),
                ("movement", "Movement", "shown"),
                ("motion_words", "Motion words", "shown"),
                ("suggest", "Suggest", "shown"),
            ],
        ),
        (
            "length_size",
            "Length and size",
            [
                _LENGTH,
                _SHAPE,
                _SMOOTH,
                *_FINISH,
                *_ENGINE,
                ("camera_move", "Camera move", "advanced"),
                ("camera_distance", "How far", "advanced"),
                ("camera_speed", "How fast", "advanced"),
            ],
        ),
        _VARIANTS,
        _RUN,
    ],
    "follow_clip": [
        (
            "source",
            "Source image",
            [
                ("source_image", "Source image", "shown"),
                ("several_images", "Several images", "shown"),
            ],
        ),
        (
            "driver_video",
            "Driving video",
            [
                ("driving_video", "Driving video", "shown"),
                ("driver_length", "When the driver runs out", "shown"),
                ("driver_lead_in", "Start the driver at (s)", "shown"),
                ("driver_start", "Start the driver from (s)", "advanced"),
                ("driver_end", "Stop the driver at (s)", "advanced"),
                ("motion_timing", "Motion timing", "advanced"),
                ("two_shot_order", "Add a prompt-only shot after", "shown"),
                ("two_shot_engine", "Prompt shot engine", "shown"),
                ("two_shot_prompt", "Prompt shot words", "shown"),
                ("two_shot_length", "Prompt shot length", "shown"),
            ],
        ),
        (
            "line_up",
            "Line up the movement",
            [
                ("alignment_overlay", "Drag to line up", "shown"),
                ("centre", "Centre", "shown"),
                ("mirror", "Mirror", "shown"),
                ("crop_driver", "Crop driver…", "shown"),
                ("reset_alignment", "Reset", "shown"),
                ("move_right", "Move right", "advanced"),
                ("move_down", "Move down", "advanced"),
                ("size", "Size", "advanced"),
            ],
        ),
        (
            "what_happens",
            "Scene and look",
            [("prompt", "Scene and look", "shown"), ("movement", "Movement", "shown")],
        ),
        (
            "length_size",
            "Length and size",
            [
                _LENGTH,
                _SHAPE,
                _SMOOTH,
                *_FINISH,
                *_ENGINE,
                ("follow_strength", "Follow strength", "advanced"),
                ("likeness_strength", "Likeness strength", "advanced"),
                ("follow_starts", "When following starts", "advanced"),
                ("follow_ends", "When following ends", "advanced"),
            ],
        ),
        _VARIANTS,
        _RUN,
    ],
    "between_images": [
        ("source", "Start and end images", [("start_end_images", "Start and end images", "shown")]),
        (
            "what_happens",
            "What happens between the pictures",
            [("prompt", "What happens between the pictures", "shown")],
        ),
        ("length_size", "Length and size", [_LENGTH, _SHAPE, _SMOOTH, *_FINISH, *_ENGINE]),
        _VARIANTS,
        _RUN,
    ],
    "continue_clip": [
        ("source", "Clip to continue", [("continue_from", "Continue from", "shown")]),
        (
            "what_happens",
            "What happens next",
            [
                ("prompt", "What happens next", "shown"),
                ("movement", "Movement", "shown"),
                ("motion_words", "Motion words", "shown"),
                ("suggest", "Suggest", "shown"),
            ],
        ),
        (
            "length_size",
            "Length",
            [
                ("length", "Add", "shown"),
                ("shape", "Shape", "shown", "read_only"),
                _SMOOTH,
                *_FINISH,
                ("engine", "Engine", "advanced", "read_only"),
                ("seed", "Seed", "advanced"),
            ],
        ),
        ("run", "", [("queue", "Queue", "shown")]),
    ],
    "sequence": [
        ("source", "First shot's image", [("source_image", "First shot's image", "shown")]),
        ("shots", "Shots", [("shots", "Shots", "shown")]),
        ("what_happens", "Style", [("prompt", "Shared words", "shown")]),
        (
            "length_size",
            "Length and size",
            [("length", "Total length", "shown", "read_only"), _SHAPE, _SMOOTH, *_FINISH, *_ENGINE],
        ),
        _RUN,
    ],
}


@pytest.mark.parametrize("task_id", MODE_IDS)
def test_each_mode_shows_exactly_the_designs_cards_and_words(task_id: str) -> None:
    actual = [
        (
            card.card_id,
            card.title,
            [
                (c.control_id, c.label, c.placement, *(("read_only",) if c.read_only else ()))
                for c in card.controls
            ],
        )
        for card in mm.mode_for_task(task_id).cards
    ]
    assert actual == EXPECTED[task_id]


def test_mode_labels_and_descriptions() -> None:
    assert [(mode.label, mode.description) for mode in mm.MAKE_MODES] == [
        ("Prompt-only motion", "One image, moved by the prompt and a movement preset."),
        (
            "Follow a driving video",
            "Copy the movement of a short video onto the person in your image.",
        ),
        ("Start & end image", "The clip that goes from one picture to another."),
        (
            "Continue a clip",
            "Take a finished clip further from its last frame. It joins the clip's Storyboard.",
        ),
        (
            "Multi-shot",
            "Several shots chained into one longer clip, each with its own words and length.",
        ),
    ]


def test_choice_labels() -> None:
    assert mm.DRIVER_LENGTH_CHOICES == (
        ("fit_driver", "Make the clip as long as the driver"),
        ("hold", "Hold the last pose"),
        ("loop", "Loop the driver"),
        ("ping_pong", "Play it back and forth"),
        ("slow", "Slow the driver to fit"),
        ("lead_in", "Hold still, then start the driver"),
    )
    assert mm.FINISH_LOOP_CHOICES == (
        ("off", "Off"),
        ("ping_pong", "Back and forth"),
        ("crossfade", "Crossfade"),
    )
    assert tuple(value for value, _ in mm.FINISH_LOOP_CHOICES) == FINISH_LOOP_MODES


def test_removed_controls_stay_removed() -> None:  # D7
    words = " ".join(
        f"{control.control_id} {control.label}".lower()
        for mode in mm.MAKE_MODES
        for card in mode.cards
        for control in card.controls
    )
    for gone in ("keyframe", "anchor", "motion_profile", "motion profile", "svd", "output route"):
        assert gone not in words


# ---------------------------------------------------------------- engines, from the real catalog


def test_every_catalog_engine_is_in_a_mode_or_excluded_with_a_reason(records: list[dict]) -> None:
    mapped = {
        engine.workflow_id for task_id in MODE_IDS for engine in mm.engines_for(task_id, records)
    }
    excluded = {item.workflow_id: item.reason for item in mm.excluded_engines(records)}
    assert all(excluded.values())
    assert not mapped & set(excluded)
    # The whole catalog, so an engine that never reaches the form (disabled, say) cannot slip past.
    # ANIM-LONG: a sequence-only continuation segment is in no mode (it is never offered on its own).
    sequence_only = {
        spec.workflow_id
        for spec in build_builtin_workflow_specs()
        if spec.backend_defaults.get("sequence_only")
    }
    assert {spec.workflow_id for spec in build_builtin_workflow_specs()} == (
        mapped | set(excluded) | sequence_only
    )


def test_retired_engines_are_excluded_with_the_pickers_reasons(records: list[dict]) -> None:
    reasons = {item.workflow_id: item.reason for item in mm.excluded_engines(records)}
    assert set(reasons) == RETIRED | {PATH_ENGINE}
    assert reasons[PATH_ENGINE] == mm.NEEDS_PATHS_REASON
    assert "failed 31 of 31" in reasons[RETIRED_ENGINE]
    assert all("retired by the owner" in reasons[workflow_id] for workflow_id in HUNYUAN)


@pytest.mark.parametrize("task_id", MODE_IDS)
def test_engines_follow_todays_eligibility_minus_the_retired(
    task_id: str, records: list[dict]
) -> None:
    expected = [
        record["workflow_id"]
        for record in eligible_workflows(task_id, records)
        if record["workflow_id"] not in RETIRED
    ]
    assert [engine.workflow_id for engine in mm.engines_for(task_id, records)] == expected


def test_engine_flags_come_from_the_catalog(records: list[dict]) -> None:
    animate = {e.workflow_id: e for e in mm.engines_for("animate", records)}
    default = animate["wan22_i2v_a14b_4step_full_picture_v1"]
    assert default.approved and not default.experimental and not default.needs_show_experimental
    assert default.workflow_version == "1.3.0"  # COMFY-0482-PICKER: the 0.48.2 copy of 1.2.0
    assert default.label == _record(records, default.workflow_id)["display_name"]
    ltx = animate["ltx25_distilled_i2v_v1"]
    # Owner decision 2026-11-28: LTX-2.5 silent is a standard choice (no Show experimental), never approved.
    assert ltx.experimental and not ltx.needs_show_experimental and not ltx.approved
    driver = {e.workflow_id: e for e in mm.engines_for("follow_clip", records)}
    # The only engines of their kind are offered without Show experimental (N13).
    assert (
        driver[DRIVE_ENGINE].approved and not driver[DRIVE_ENGINE].needs_show_experimental
    )  # COMFY-0482-APPROVE
    # LTX-CONTROL-1: the LTX-2.5 start-and-end-image engine joins A14B's; both are experimental engines of their kind.
    between = {e.workflow_id: e for e in mm.engines_for("between_images", records)}
    assert sorted(between) == ["ltx25_distilled_flf_v1", "wan22_i2v_a14b_flf_v1"]
    assert not between["ltx25_distilled_flf_v1"].needs_show_experimental


@pytest.mark.parametrize("task_id", ("continue_clip", "sequence"))
def test_chained_modes_only_offer_engines_sequence_admission_accepts(
    task_id: str, records: list[dict]
) -> None:
    registry = build_default_workflow_registry()
    for engine in mm.engines_for(task_id, records):
        spec = registry.get_offerable(engine.workflow_id, engine.workflow_version)
        policy = spec.backend_defaults["frame_count_policy"]
        assert (
            workflow_segment_errors(
                spec, spec, policy["default"], policy["fps"], experimental_opt_in=True
            )
            == []
        ), engine.workflow_id


# ---------------------------------------------------------------- cards_for


def test_driver_engine_adds_its_declared_strengths(records: list[dict]) -> None:
    strengths = {"follow_strength", "likeness_strength", "follow_starts", "follow_ends"}
    assert strengths <= _control_ids("follow_clip", _record(records, DRIVE_ENGINE))
    fun_control = _record(records, "wan22_fun_control_5b_canny_i2v_v1")
    assert not strengths & _control_ids("follow_clip", fun_control)
    assert "driving_video" in _control_ids("follow_clip", fun_control)


def test_every_declared_engine_control_is_shown_or_deliberately_not(records: list[dict]) -> None:
    shown = {
        control.requires.removeprefix("control:")
        for mode in mm.MAKE_MODES
        for card in mode.cards
        for control in card.controls
        if control.requires.startswith("control:")
    }
    declared = {
        control["name"] for record in records for control in record.get("operator_controls") or ()
    }
    assert declared <= shown | set(mm.OPERATOR_CONTROLS_NOT_SHOWN)
    assert all(mm.OPERATOR_CONTROLS_NOT_SHOWN.values())


def test_avoid_seed_and_length_follow_the_engines_declarations(records: list[dict]) -> None:
    record = _record(records, "wan22_i2v_a14b_4step_full_picture_v1")
    assert {"avoid", "seed", "length"} <= _control_ids("animate", record)
    quiet = {**record, "form_visibility": {"frame_count": False}, "frame_count": None}
    assert not {"avoid", "seed", "length"} & _control_ids("animate", quiet)
    assert {"prompt", "engine", "queue"} <= _control_ids("animate", quiet)


def test_cards_for_covers_every_mode_and_engine_pair(records: list[dict]) -> None:
    for task_id in MODE_IDS:
        for engine in mm.engines_for(task_id, records):
            cards = mm.cards_for(task_id, _record(records, engine.workflow_id))
            assert [card.card_id for card in cards] == [
                card.card_id for card in mm.mode_for_task(task_id).cards
            ]
    batch = mm.cards_for("batch", _record(records, "wan22_i2v_a14b_4step_full_picture_v1"))
    assert batch == mm.cards_for(
        "animate", _record(records, "wan22_i2v_a14b_4step_full_picture_v1")
    )


# ---------------------------------------------------------------- length options


def test_length_options_come_from_the_engines_policy(records: list[dict]) -> None:
    def labels(workflow_id: str) -> list[str]:
        return [option.label for option in mm.length_options(_record(records, workflow_id))]

    assert labels("wan22_i2v_a14b_4step_full_picture_v1")[-1] == "15.1 s (longest)"
    assert labels(DRIVE_ENGINE) == ["2.0 s", "3.0 s", "5.0 s (longest)"]
    assert mm.length_options({"frame_count": None}) == ()


# ---------------------------------------------------------------- the phone


def test_phone_supports_tokens(records: list[dict]) -> None:
    def supports(workflow_id: str) -> tuple[str, ...]:
        return mm.phone_supports(_record(records, workflow_id))

    assert supports("wan22_i2v_a14b_4step_full_picture_v1") == ("prompt", "continue", "variants")
    assert supports(DRIVE_ENGINE) == ("driver", "variants")
    assert supports("wan22_i2v_a14b_flf_v1") == ("end_image", "variants")
    assert supports("ltx25_distilled_flf_v1") == ("end_image", "variants")
    assert [supports(workflow_id) for workflow_id in sorted(RETIRED)] == [(), (), ()]


# ---------------------------------------------------------------- the serializer


def test_the_catalog_round_trips_through_json(records: list[dict]) -> None:
    catalog = mm.build_mode_catalog(records)
    assert catalog.version == mm.MAKE_MODES_VERSION
    assert [entry.mode for entry in catalog.modes] == list(mm.MAKE_MODES)
    document = json.loads(json.dumps(catalog.to_dict()))
    assert document["schema"] == "stablenew.make-modes.v1"
    assert mm.ModeCatalog.from_dict(document) == catalog


def test_the_document_carries_what_a_phone_renders(records: list[dict]) -> None:
    document = mm.build_mode_catalog(records).to_dict()
    driver = document["modes"][1]
    assert (driver["task_id"], driver["phone_token"]) == ("follow_clip", "driver")
    assert driver["label"] == "Follow a driving video"
    assert "driver.length_mode" in driver["descriptor_keys"]
    assert DRIVE_ENGINE in [engine["workflow_id"] for engine in driver["engines"]]
    assert document["driver_length_choices"][0] == {
        "id": "fit_driver",
        "label": "Make the clip as long as the driver",
    }
    assert {item["workflow_id"] for item in document["excluded"]} == RETIRED | {PATH_ENGINE}


@pytest.mark.parametrize(
    "change",
    ({"schema": "stablenew.make-modes.v2"}, {"version": 2}, {"modes": None}),
)
def test_an_unknown_document_is_refused(change: dict, records: list[dict]) -> None:
    document = {**mm.build_mode_catalog(records).to_dict(), **change}
    with pytest.raises(ValueError):
        mm.ModeCatalog.from_dict(document)
