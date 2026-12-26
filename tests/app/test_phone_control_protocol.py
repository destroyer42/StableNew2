"""PHONE-CONTROL P0a: the sync schema and the PC codec for the control layer (design 5.3, 5.5, 5.8)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest
from jsonschema import Draft202012Validator, ValidationError

from src.app import review_gateway_protocol as protocol
from src.app.review_gateway_protocol import ProtocolError, parse_record, utc_text
from tests.review_gateway_service.conftest import SCHEMA_PATH

SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
ITEM = {"library_id": "a" * 32, "sha256": "b" * 64}
PACK = {"pack": "0123456789abcdef", "digest": "c" * 64}
#: Every declared one (docs/schemas/phone_contract/): a new control needs an example below.
CONTROLS = tuple(sorted(protocol.CONTROLS))
#: The design's own examples (5.3), and one for each control it gives none for.
EXAMPLES = {
    "run_pack": (
        PACK,
        {
            "step": "prepare",
            "rows": [1, 2],
            "row_edits": {"1": {"positive": "misty path"}},
            "settings": {"steps": 30},
            "settings_version": 2,
            "recipe": {"id": "custom-soft", "revision": 3},
        },
    ),
    "recipe_save": (
        {"recipe": None},
        {
            "step": "queue",
            "name": "Soft skin",
            "for": "another_model",
            "values": {"denoise": 0.45},
            "settings_version": 3,
        },
    ),
    "recipe_delete": ({"recipe": "custom-soft"}, {"step": "prepare"}),
    "recipe_extras": (
        {"recipe": "custom-soft"},
        {
            "step": "queue",
            "revision": 2,
            "positive": "golden light",
            "loras": [{"name": "detail", "strength": 0.6}],
            "favorite": True,
        },
    ),
    "recipe_order": (
        {"recipe": None},
        {"step": "queue", "order": ["custom-soft", "clip-0123456789ab"], "order_revision": 0},
    ),
    "learning_experiment": (
        {"item": ITEM},
        {"step": "prepare", "variable": "cfg_scale", "values": [5, 6.5, 8], "images_per_value": 2},
    ),
    "learning_proposal": ({"proposal": "proposal-1"}, {"step": "queue"}),
    "assist": (
        {"item": ITEM},
        {"step": "prepare", "ask": "rework_advice", "text": "more contrast"},
    ),
    "queue_op": ({"job": "0f" * 16}, {"step": "prepare", "op": "cancel"}),
    "lane_op": ({"lane": "rate", "items": [ITEM]}, {"step": "queue", "op": "rate_sitting"}),
    "learned": (
        {"proposal": "prp-0123456789abcdef"},
        {"step": "prepare", "act": "accept", "revision": "a" * 24},
    ),
    "motion_harvest": (
        {"item": ITEM},
        {"step": "queue", "first_s": 1.2, "last_s": 3.1, "name": "wave", "label": "wave"},
    ),
    # MOTION-SCENE: the clip's whole row, under a name.
    "motion_scene_save": ({"item": ITEM}, {"step": "queue", "name": "Window walk"}),
    # CLIP-REVIEW CR-4: Frame. The phone sends the paused time; the PC rounds it to a frame.
    "use_frame": ({"item": ITEM}, {"step": "prepare", "frame": "at", "time_s": 3}),
    # MORE-INFO-2: More info's full prompt and settings; read only, so prepare only.
    "item_settings": ({"item": ITEM}, {"step": "prepare"}),
    # REFPACK-POSE-SET: no target; ids of the set's bodies and angles, and a size.
    "pose_set": (
        {},
        {
            "step": "prepare",
            "bodies": ["stand"],
            "angles": ["yaw00", "yawm30"],
            "size": [768, 1024],
        },
    ),
    # PMF-5: a pack row's own words for a model family; prepared, then confirmed.
    "pack_words_save": (
        PACK,
        {
            "step": "prepare",
            "row": 2,
            "family": "z_image",
            "text": "An old oak.\nLow sun.",
            "use_basic": ["negative"],
        },
    ),
    # CTW-1: what is trained for one character; no target.
    "character_plan": (
        {},
        {
            "step": "queue",
            "character": "char-a",
            "revision": 2,
            "focus": ["face", "hands"],
            "use": "stills",
        },
    ),
    # CHAR-TRAIN-3B1: one batch of a character's training pictures; no target.
    "character_pictures": (
        {},
        {
            "step": "prepare",
            "character": "char-a",
            "act": "queue",
            "run": "run-0001",
            "rows": ["r001", "r002"],
        },
    ),
    # CTW-2: a character's reference pictures, each by id and digest; no target.
    "character_reference": (
        {},
        {
            "step": "prepare",
            "act": "add",
            "character": "char-a",
            "revision": 2,
            "pictures": [{"library_id": "d" * 32, "sha256": "e" * 64}],
        },
    ),
    # CTW-3: more pictures of one angle, as the button was shown; no target.
    "character_angles": (
        {},
        {
            "step": "prepare",
            "character": "char-a",
            "act": "more",
            "run": "run-0001",
            "angle": "side_left",
            "editor": "",
            "rows": ["side_left-3", "side_left-4"],
        },
    ),
    # LORA-LABEL-IN-APP: one LoRA's model, picked from the list; no target.
    "lora_labels": (
        {},
        {"step": "prepare", "act": "set", "lora": "0123456789abcdef", "family": "sdxl"},
    ),
    # PHONE-UPLOAD: made by the gateway for a finished upload; no target.
    # NIGHTLY-RUN-PHONE: one model of the nightly check, by id; no target.
    "nightly_check": (
        {},
        {"step": "queue", "act": "name", "name": "lora", "choice": "0123456789abcdef"},
    ),
    # PHONE-UPLOAD: made by the gateway for a finished upload; no target.
    "file_upload": (
        {},
        {
            "step": "queue",
            "upload_id": "0f6e2b1c-7a53-4d6e-9c1b-2f0a8d3e5b71",
            "purpose": "start_picture",
            "media_type": "image/png",
            "size": 1234,
            "sha256": "a" * 64,
        },
    ),
    "clip_batch": (
        {"items": [ITEM, {"library_id": "d" * 32, "sha256": "e" * 64}]},
        {
            "step": "prepare",
            "settings": {"duration_seconds": 3, "smooth": False},
            "settings_version": 1,
        },
    ),
}


def _record(control: str, target=None, params=None, **extra) -> dict:
    example_target, example_params = EXAMPLES.get(control, (None, None))
    return {
        "record_id": str(uuid.uuid4()),
        "idempotency_key": uuid.uuid4().hex,
        "device_id": "phone-device-01",
        "created_at": utc_text(datetime.now(UTC)),
        "kind": "control_request",
        "control_request": {
            "control": control,
            "target": example_target if target is None else target,
            "params": example_params if params is None else params,
        },
        **extra,
    }


def _valid(payload, name: str) -> None:
    Draft202012Validator({"$defs": SCHEMA["$defs"], "$ref": f"#/$defs/{name}"}).validate(payload)


def _confirm(**extra) -> dict:
    return {
        "step": "confirm",
        "prepared_record": str(uuid.uuid4()),
        "summary_revision": "d" * 64,
        **extra,
    }


def test_the_lists_of_the_pc_and_the_schema_are_the_same():
    defs = SCHEMA["$defs"]
    assert set(defs["control_name"]["enum"]) == protocol.CONTROLS == set(CONTROLS)
    assert set(defs["action_name"]["enum"]) == protocol.ACTIONS
    assert {"prompt_edit", "rerun_clip"} <= protocol.PHONE_ACTIONS
    assert set(defs["outbox_record"]["properties"]["kind"]["enum"]) == protocol.RECORD_KINDS
    receipt = defs["acknowledgement"]["properties"]["receipt"]["properties"]
    assert set(receipt["detail"]["enum"]) == protocol.DETAILS
    assert {"control_unavailable", "attest_required", "settings_stale", "assist_unavailable"} <= (
        protocol.DETAILS
    )
    summary = defs["action_summary"]["properties"]
    assert set(summary["queue_position"]["enum"]) == protocol.QUEUE_POSITIONS
    assert summary["job_count"]["maximum"] == protocol.MAX_SUMMARY_JOBS
    assert receipt["job_ids"]["maxItems"] == protocol.MAX_RECEIPT_JOBS
    # PHONE-MOTION PM-3: an item action that refuses with a closed code is the one result that is not a control's.
    # PB-3a: and the fixes, which answer how many queued jobs they run before; PB-3b: and a batched Tweak prompt, which
    # answers what an edit could not do to the picture's prompt. PHONE-STORYBOARD: and the two actions that save a
    # Storyboard, which answer which one. PHONE-RERUN: and Run this again, which answers why a job is not registered.
    # PHONE-PICTURE-TOOLS: and Use this picture, which answers in one sentence why a tool cannot run.
    assert set(receipt["result"]["properties"]) == set(CONTROLS) | {
        "follow_motion",
        "replay_job",
        "use_picture",
        "motion_scene",  # MOTION-SCENE: why a saved movement cannot run with this picture
        "storyboard_from_image",
        "storyboard_from_clip",
        *protocol.BATCH_ACTIONS,
        *protocol.TWEAK_BATCH_ACTIONS,
    }
    for control in CONTROLS:
        assert f"control_params_{control}" in defs and f"control_result_{control}" in defs
        params = set(defs[f"control_params_{control}"]["properties"])
        own = params - {"step", "prepared_record", "summary_revision"}
        assert own == protocol.CONTROL_PARAMS[control], control


@pytest.mark.parametrize("control", CONTROLS)
def test_every_control_example_is_accepted_by_the_schema_and_the_pc(control):
    raw = _record(control)

    _valid(raw, "outbox_record")
    record = parse_record(raw)

    assert record.kind == "control_request" and record.request.control == control
    assert record.request.step == raw["control_request"]["params"]["step"]
    item = raw["control_request"]["target"].get("item")
    assert (record.target is None) == (item is None)


def test_the_common_members_are_typed_and_the_rest_stay_the_controls_own():
    request = parse_record(_record("run_pack")).request

    assert request.settings == (("steps", 30),) and request.settings_version == 2
    assert request.recipe == ("custom-soft", 3)
    assert dict(request.params) == {"rows": [1, 2], "row_edits": {"1": {"positive": "misty path"}}}
    assert dict(request.target) == PACK


def test_a_confirm_names_only_its_prepare_and_a_queue_op_may_repeat_its_op():
    for control, extra in (("run_pack", {}), ("queue_op", {"op": "cancel"})):
        raw = _record(control, params=_confirm(**extra))
        _valid(raw, "outbox_record")
        request = parse_record(raw).request
        assert request.step == "confirm" and request.prepared_record


@pytest.mark.parametrize(
    "control, target, params",
    [
        ("run_pack", {"item": ITEM}, None),
        ("run_pack", {"pack": "../x", "digest": "c" * 64}, None),
        ("recipe_save", {"recipe": "a/b"}, None),
        ("recipe_delete", {"recipe": None}, None),
        ("recipe_extras", {"recipe": None}, None),
        ("learning_experiment", PACK, None),
        ("queue_op", {"job": "C:\\x"}, None),
        ("assist", {}, None),
        ("assist", None, {"step": "queue", "ask": "prompt_rewrite"}),
        ("assist", None, _confirm()),
        ("queue_op", None, {"step": "queue", "op": "pause"}),
        ("lane_op", {"lane": "rate", "items": []}, None),
        ("lane_op", {"lane": "rate", "items": [ITEM, ITEM]}, None),
        ("lane_op", {"lane": "../x", "items": [ITEM]}, None),
        ("lane_op", {"lane": "rate"}, None),
        ("lane_op", {"items": [ITEM]}, None),  # a lane op names its lane
        ("clip_batch", {"items": []}, None),
        ("clip_batch", {"items": [ITEM, ITEM]}, None),
        ("motion_scene_save", PACK, None),
        ("motion_scene_save", None, {"step": "queue", "name": "x", "path": "x"}),
        ("motion_scene_save", None, _confirm(name="x")),
        ("use_frame", PACK, None),
        ("use_frame", {"items": [ITEM]}, None),
        ("use_frame", None, {"step": "prepare", "frame": "last", "path": "x"}),
        ("use_frame", None, _confirm(frame="last")),
        ("pose_set", PACK, None),
        ("pose_set", {"item": ITEM}, None),
        ("pose_set", None, {"step": "queue"}),
        ("pack_words_save", {"item": ITEM}, None),
        ("pack_words_save", None, {"step": "queue", "row": 1, "family": "z_image", "text": "x"}),
        ("item_settings", PACK, None),
        ("item_settings", {"items": [ITEM]}, None),
        ("item_settings", None, {"step": "prepare", "path": "x"}),
        ("item_settings", None, _confirm()),
        (
            "clip_batch",
            {"items": [{"library_id": str(n).zfill(32), "sha256": "e" * 64} for n in range(51)]},
            None,
        ),
        ("clip_batch", {"lane": "rate", "items": [ITEM]}, None),  # PB-2 names no lane
        ("clip_batch", {"item": ITEM}, None),
        ("clip_batch", None, {"step": "prepare", "variants": {"key": "seed", "values": [1, 2]}}),
        ("clip_batch", None, {"step": "prepare", "op": "rate_sitting"}),
        ("clip_batch", None, _confirm(settings={"smooth": False})),
        ("run_pack", None, {"step": "prepare", "rows": [1], "path": "x"}),
        ("run_pack", None, _confirm(rows=[1])),
        ("run_pack", None, {"step": "prepare", "rows": [1], "prepared_record": str(uuid.uuid4())}),
        ("run_pack", None, {"step": "confirm"}),
        ("recipe_delete", None, {"step": "prepare", "name": "x"}),
    ],
)
def test_a_wrong_target_step_or_member_is_refused_by_both(control, target, params):
    raw = _record(control, target=target, params=params)

    with pytest.raises(ValidationError):
        _valid(raw, "outbox_record")
    with pytest.raises(ProtocolError):
        parse_record(raw)


@pytest.mark.parametrize(
    "params",
    [
        {"step": "prepare", "frame": "at"},  # a paused time goes with ``at``
        {"step": "prepare", "frame": "last", "time_s": 1.5},  # and with nothing else
        {"step": "prepare", "frame": "first"},
        {"step": "prepare", "frame": "at", "time_s": -1},
        {"step": "prepare", "frame": "at", "time_s": 86401},
        {"step": "prepare", "time_s": 1},
    ],
)
def test_a_frame_the_schema_cannot_name_is_refused_there_and_checked_again_by_the_pc(params):
    # CLIP-REVIEW CR-4: the PC takes any member it knows by name and checks the values where it works on them.
    with pytest.raises(ValidationError):
        _valid(_record("use_frame", params=params), "outbox_record")


@pytest.mark.parametrize(
    "change",
    [
        {"control": "format_disk"},
        {"params": {"step": "prepare", "rows": [1], "settings": {"Bad Key": 1}}},
        {"params": {"step": "prepare", "rows": [1], "settings": {"a": [1]}}},
        {"params": {"step": "prepare", "rows": [1], "recipe": {"id": "a/b", "revision": 1}}},
    ],
)
def test_an_unknown_control_or_a_malformed_member_is_refused(change):
    raw = _record("run_pack")
    raw["control_request"].update(change)

    with pytest.raises(ProtocolError):
        parse_record(raw)


def test_a_control_record_has_no_item_target_of_its_own():
    raw = _record("run_pack", **{})
    raw["target"] = ITEM

    with pytest.raises(ValidationError):
        _valid(raw, "outbox_record")
    with pytest.raises(ProtocolError):
        parse_record(raw)


def test_a_value_that_could_not_be_a_setting_is_refused():
    deep: dict = {"a": {"b": {"c": {"d": 1}}}}
    for value in (float("inf"), "x" * 4001, deep, list(range(201))):
        raw = _record("run_pack", params={"step": "prepare", "rows": value})
        with pytest.raises(ProtocolError):
            parse_record(raw)


def _action(params, action="make_video") -> dict:
    return {
        "record_id": str(uuid.uuid4()),
        "idempotency_key": uuid.uuid4().hex,
        "device_id": "phone-device-01",
        "created_at": utc_text(datetime.now(UTC)),
        "target": ITEM,
        "kind": "action_request",
        "action_request": {"action": action, "params": params},
    }


def test_any_action_may_carry_settings_and_the_new_references():
    raw = _action(
        {
            "step": "prepare",
            "settings": {"upscale": True, "positive": "y" * 4000},
            "settings_version": 3,
            "recipe": {"id": "custom-soft", "revision": 3},
            "variants": {"key": "engine", "values": ["a14b", "ltx"]},
            "assist": {"suggestion_id": "suggestion-0001"},
        }
    )

    _valid(raw, "outbox_record")
    request = parse_record(raw).action_request

    assert request.settings == (("positive", "y" * 4000), ("upscale", True))
    assert request.settings_version == 3 and request.recipe == ("custom-soft", 3)
    assert request.variants == ("engine", ("a14b", "ltx"))
    assert request.suggestion == "suggestion-0001"


@pytest.mark.parametrize(
    "member",
    [
        {"settings_version": 0},
        {"settings_version": True},
        {"recipe": {"id": "x"}},
        {"variants": {"key": "engine", "values": ["one"]}},
        {"variants": {"key": "engine", "values": list("abcde")}},
        {"assist": {"suggestion_id": "x"}},
        {"settings": {f"k{i}": 1 for i in range(41)}},
        {"settings": {"a": "x" * 4001}},
    ],
)
def test_a_malformed_new_member_is_refused_by_both(member):
    raw = _action({"step": "prepare", **member})

    with pytest.raises(ValidationError):
        _valid(raw, "outbox_record")
    with pytest.raises(ProtocolError):
        parse_record(raw)


def test_a_confirm_takes_none_of_the_new_members():
    raw = _action(_confirm(settings_version=1), action="fix_face")

    with pytest.raises(ValidationError):
        _valid(raw, "outbox_record")
    with pytest.raises(ProtocolError):
        parse_record(raw)


def test_a_summary_may_be_a_controls_with_no_jobs_or_many():
    for action, jobs, position in (("recipe_save", 0, "none"), ("run_pack", 2000, "last")):
        summary = protocol.ActionSummary(
            action=action,
            revision="e" * 64,
            title="Title",
            lines=("A line.",),
            job_count=jobs,
            queue_position=position,
            warnings=(),
            expires_at=datetime.now(UTC),
        ).payload()
        _valid(summary, "action_summary")


def test_an_acknowledgement_may_say_its_job_list_is_cut_and_carry_a_controls_result():
    receipt = {"job_ids": ["j1"], "job_ids_truncated": True, "result": {"recipe_save": {}}}

    body = protocol.acknowledgement(str(uuid.uuid4()), "applied", receipt=receipt)

    _valid(body, "acknowledgement")


def test_the_reserved_section_bodies_accept_nothing_until_their_package():
    for name in ("engines", "packs", "pack", "recipes", "learning", "queue"):
        with pytest.raises(ValidationError):
            _valid({}, f"section_body_{name}")


def test_a_settings_section_refuses_a_path_for_a_label():
    entry = {"key": "sampler", "label": "Sampler", "kind": "choice", "choices": []}
    body = {"sets": [{"target": "fix_face", "settings_version": 1, "settings": [entry]}]}
    _valid(body, "section_body_settings")
    for changed in (
        {**entry, "label": "a/b"},
        {**entry, "choices": ["C:\\x"]},
        {**entry, "choices": [{"id": "x", "label": "a\\b"}]},
    ):
        with pytest.raises(ValidationError):
            _valid({"sets": [{**body["sets"][0], "settings": [changed]}]}, "section_body_settings")


@pytest.mark.parametrize("number", [10**400, -(10**400)])
def test_an_integer_no_float_can_hold_is_refused_not_a_crash(number):
    """The gateway is not trusted: an OverflowError here would stop the sync worker at this record every cycle."""

    for raw in (
        _action({"step": "prepare", "settings": {"seed": number}}),
        _record("run_pack", params={"step": "prepare", "rows": [number]}),
    ):
        with pytest.raises(ProtocolError):
            parse_record(raw)


def test_a_summary_shows_every_change_a_request_can_carry():
    changes = tuple(
        {"key": f"k{n}", "label": f"K{n}", "from": "1", "to": "2"}
        for n in range(protocol.MAX_SETTINGS)
    )
    summary = protocol.ActionSummary(
        action="run_pack",
        revision="e" * 64,
        title="Title",
        lines=(),
        job_count=1,
        queue_position="last",
        warnings=(),
        expires_at=datetime.now(UTC),
        changes=changes,
    ).payload()

    assert len(summary["changes"]) == protocol.MAX_SETTINGS == 40
    _valid(summary, "action_summary")


def test_a_clip_batch_may_carry_a_motion_line_for_each_picture_and_a_confirm_may_not():
    """PHONE-BATCH-MOTION: fifty rows pass both; the PC's handler judges each line."""

    items = [{"library_id": str(n).zfill(32), "sha256": "e" * 64} for n in range(50)]
    lines = [{**item, "motion": "slow pan " + "x" * 291} for item in items]
    raw = _record("clip_batch", {"items": items}, {"step": "prepare", "item_motion": lines})

    _valid(raw, "outbox_record")

    assert dict(parse_record(raw).request.params)["item_motion"] == lines
    with pytest.raises(protocol.ProtocolError):
        parse_record(_record("clip_batch", params=_confirm(item_motion=lines[:1])))


@pytest.mark.parametrize(
    "lines",
    [
        [{**ITEM, "motion": ""}],
        [{**ITEM, "motion": "x" * 301}],
        [{**ITEM}],
        [{**ITEM, "motion": "waves", "seed": 1}],
        [{**ITEM, "motion": "waves"}] * 51,
    ],
)
def test_the_schema_holds_a_motion_line_to_its_bounds(lines):
    raw = _record("clip_batch", params={"step": "prepare", "item_motion": lines})

    with pytest.raises(ValidationError):
        _valid(raw, "outbox_record")
