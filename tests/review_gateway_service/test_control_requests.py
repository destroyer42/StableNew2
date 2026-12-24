"""PHONE-CONTROL at the gateway: it checks shapes and scopes, holds control requests and decides nothing."""

from __future__ import annotations

import uuid

import pytest

from tests.review_gateway_service.test_actions import REVISION, RUN, prepare, summary

PACK = {"pack": "0123456789abcdef", "digest": "c" * 64}
RUN_PACK = {"step": "prepare", "rows": [1, 2], "settings": {"steps": 30}}


@pytest.fixture
def queue_rig(rig):
    rig.item = rig.publish()
    rig.device = rig.pair(scopes=("review", "queue"))
    return rig


def control(rig, name="run_pack", target=None, params=None, *, key=None, phone=None):
    return (phone or rig.phone).post(
        "/api/controls",
        json={
            "control": name,
            "target": PACK if target is None else target,
            "params": RUN_PACK if params is None else params,
            "idempotency_key": key or uuid.uuid4().hex,
        },
    )


def read(rig, record_id):
    return rig.phone.get(f"/api/actions/{record_id}").json()


def test_health_lists_the_features(rig) -> None:
    features = rig.sync.get("/sync/v1/health").json()["features"]

    assert {"control_requests", "catalog_sections"} <= set(features)


def test_a_control_becomes_an_outbox_record_and_is_read_back(queue_rig) -> None:
    response = control(queue_rig)

    assert response.status_code == 200, response.text
    record_id = response.json()["record_id"]
    assert response.json()["state"] == "pending"
    [record] = queue_rig.outbox()["records"]
    assert record["kind"] == "control_request" and "target" not in record
    assert record["control_request"] == {
        "control": "run_pack",
        "target": PACK,
        "params": RUN_PACK,
    }
    found = read(queue_rig, record_id)
    assert (found["kind"], found["control"], found["action"], found["step"]) == (
        "control_request",
        "run_pack",
        "run_pack",
        "prepare",
    )
    assert found["target"] == PACK and found["params"] == RUN_PACK
    assert found["library_id"] is None and found["settings"] == {"steps": 30}


def test_the_pcs_answer_reaches_the_phone(queue_rig) -> None:
    record_id = control(queue_rig).json()["record_id"]
    queue_rig.outbox()
    receipt = {
        "action_summary": summary(
            "run_pack", job_count=2000, queue_position="last", title="Run a pack"
        ),
        "settings": {"action": "run_pack", "settings_version": 2, "settings": []},
    }

    acknowledged = queue_rig.acknowledge(record_id, receipt=receipt)

    assert acknowledged.status_code == 200, acknowledged.text
    assert read(queue_rig, record_id)["receipt"] == receipt


def test_the_same_key_is_one_request_and_another_body_conflicts(queue_rig) -> None:
    first = control(queue_rig, key="k" * 20).json()["record_id"]

    assert control(queue_rig, key="k" * 20).json()["record_id"] == first
    other = control(queue_rig, params={"step": "prepare", "rows": [3]}, key="k" * 20)
    assert other.status_code == 409
    assert prepare(queue_rig, queue_rig.item, key="k" * 20).status_code == 409
    assert len(queue_rig.outbox()["records"]) == 1


def test_a_review_only_phone_cannot_request_a_control(rig) -> None:
    rig.publish()
    rig.pair()

    response = control(rig)

    assert response.status_code == 403 and response.json() == {"error": "not_granted"}


@pytest.mark.parametrize(
    "name, target, params",
    [
        ("format_disk", PACK, RUN_PACK),
        ("run_pack", {"path": "C:\\x"}, RUN_PACK),
        ("run_pack", {"pack": "../x", "digest": "c" * 64}, RUN_PACK),
        ("run_pack", PACK, {"step": "prepare", "rows": [1], "path": "x"}),
        ("assist", {"item": {"library_id": "a" * 32, "sha256": "b" * 64}}, {"step": "queue"}),
        ("queue_op", {}, {"step": "queue", "op": "pause"}),
        ("queue_op", {}, {"step": "prepare", "op": "reorder"}),
    ],
)
def test_a_malformed_control_never_reaches_the_pc(queue_rig, name, target, params) -> None:
    response = control(queue_rig, name, target, params)

    assert response.status_code == 422, response.text
    assert queue_rig.outbox()["records"] == []


def test_an_extra_member_or_the_other_route_is_refused(queue_rig) -> None:
    body = {"control": "run_pack", "target": PACK, "params": RUN_PACK, "idempotency_key": "k" * 20}

    assert queue_rig.phone.post("/api/controls", json={**body, "path": "x"}).status_code == 422
    assert queue_rig.phone.post("/api/actions", json=body).status_code == 422
    assert queue_rig.phone.post("/api/decisions", json=body).status_code == 422


def test_an_item_target_must_be_a_published_item(queue_rig) -> None:
    values = {"step": "prepare", "variable": "cfg_scale", "values": [5, 7], "images_per_value": 1}
    unknown = {"library_id": "lib-unknown1", "sha256": "b" * 64}

    assert control(queue_rig, "learning_experiment", {"item": unknown}, values).status_code == 404
    response = control(queue_rig, "learning_experiment", {"item": queue_rig.item}, values)
    assert response.status_code == 200, response.text
    found = read(queue_rig, response.json()["record_id"])
    assert (found["library_id"], found["sha256"]) == (
        queue_rig.item["library_id"],
        queue_rig.item["sha256"],
    )
    [item] = queue_rig.phone.get(f"/api/runs/{RUN}").json()["items"]
    assert item["state"] == "undecided"  # a control never decides an item


def test_a_deferred_control_waits_is_listed_and_can_be_cancelled(queue_rig) -> None:
    queued = {"step": "queue", "rows": [1]}
    record_id = control(queue_rig, params=queued).json()["record_id"]

    [row] = queue_rig.phone.get("/api/requests").json()["requests"]
    assert (row["record_id"], row["control"], row["library_id"]) == (record_id, "run_pack", None)
    assert queue_rig.phone.get("/api/status").json()["waiting"] == 1

    cancelled = queue_rig.phone.post(f"/api/actions/{record_id}/cancel", json={})
    assert cancelled.json()["state"] == "cancelled"
    assert queue_rig.outbox()["records"] == []


def test_deleting_an_item_cancels_what_waits_for_it(queue_rig) -> None:
    queued = {"step": "queue", "variable": "steps", "values": [10, 20], "images_per_value": 1}
    record_id = control(queue_rig, "learning_experiment", {"item": queue_rig.item}, queued).json()[
        "record_id"
    ]
    [item] = queue_rig.phone.get(f"/api/runs/{RUN}").json()["items"]
    assert item["waiting"] == ["learning_experiment"]

    assert queue_rig.decide(queue_rig.item, "delete").is_success

    assert read(queue_rig, record_id)["state"] == "cancelled"


def test_a_confirm_the_pc_already_has_is_not_cancelled(queue_rig) -> None:
    params = {"step": "confirm", "prepared_record": str(uuid.uuid4()), "summary_revision": REVISION}
    record_id = control(queue_rig, params=params).json()["record_id"]
    queue_rig.outbox()

    cancelled = queue_rig.phone.post(f"/api/actions/{record_id}/cancel", json={})

    assert cancelled.json()["state"] == "delivered"


def test_a_control_with_no_item_survives_retention_and_the_pc_pages(queue_rig) -> None:
    record_id = control(queue_rig, "queue_op", {}, {"step": "prepare", "op": "pause"}).json()[
        "record_id"
    ]
    queue_rig.outbox()
    assert queue_rig.acknowledge(record_id).status_code == 200
    queue_rig.clock.advance(days=30)

    queue_rig.gateway.store.retention()

    assert queue_rig.outbox()["records"] == []
    assert read(queue_rig, record_id)["state"] == "applied"


def test_waiting_controls_count_toward_the_one_technical_bound(queue_rig, monkeypatch) -> None:
    from review_gateway import store

    monkeypatch.setattr(store, "MAX_PENDING_ACTIONS", 2)
    assert prepare(queue_rig, queue_rig.item).status_code == 200
    assert control(queue_rig).status_code == 200

    response = control(queue_rig, params={"step": "prepare", "rows": [9]})

    assert response.status_code == 429 and response.json() == {"error": "too_many_pending"}


def test_the_new_item_actions_go_to_the_kind_of_item_they_work_on(queue_rig) -> None:
    video = queue_rig.publish("clip", kind="video")

    assert prepare(queue_rig, queue_rig.item, "prompt_edit").status_code == 200
    assert prepare(queue_rig, video, "rerun_clip").status_code == 200
    assert prepare(queue_rig, queue_rig.item, "rerun_clip").status_code == 422
    assert prepare(queue_rig, video, "prompt_edit").status_code == 422


def test_a_harvest_is_about_a_video_and_waits_for_an_away_pc(queue_rig) -> None:
    video = queue_rig.publish("clip", kind="video")
    marks = {"step": "queue", "first_s": 1.208333, "last_s": 3.083333, "label": "wave"}

    def harvest(item, params):
        target = {"item": {"library_id": item["library_id"], "sha256": item["sha256"]}}
        return control(queue_rig, "motion_harvest", target, params)

    assert harvest(video, {"step": "prepare"}).status_code == 200
    queued = harvest(video, marks)
    assert queued.status_code == 200, queued.text
    assert read(queue_rig, queued.json()["record_id"])["params"] == marks
    assert harvest(queue_rig.item, {"step": "prepare"}).status_code == 422  # a picture
    assert control(queue_rig, "motion_harvest", PACK, {"step": "prepare"}).status_code == 422
    assert harvest(video, {"step": "queue"}).status_code == 422  # nothing marked
    assert harvest(video, {"step": "prepare", "first_s": 1.0}).status_code == 422


def test_a_movement_is_saved_from_a_video_under_a_name(queue_rig) -> None:
    """MOTION-SCENE: the row of clips that ends at this one; the PC decides whether it has a row."""

    video = queue_rig.publish("clip", kind="video")

    def save(item, params):
        target = {"item": {"library_id": item["library_id"], "sha256": item["sha256"]}}
        return control(queue_rig, "motion_scene_save", target, params)

    assert save(video, {"step": "prepare", "name": "Walk"}).status_code == 200
    queued = save(video, {"step": "queue", "name": "Walk"})
    assert queued.status_code == 200, queued.text
    assert read(queue_rig, queued.json()["record_id"])["params"] == {
        "step": "queue",
        "name": "Walk",
    }
    assert save(queue_rig.item, {"step": "prepare", "name": "Walk"}).status_code == 422  # a picture
    assert save(video, {"step": "prepare"}).status_code == 422  # no name
    assert save(video, {"step": "prepare", "name": "Walk", "path": "x"}).status_code == 422


def test_a_saved_movement_runs_with_a_picture_only(queue_rig) -> None:
    video = queue_rig.publish("clip", kind="video")
    settings = {"scene": "0f" * 16, "experimental": True}

    asked = prepare(queue_rig, queue_rig.item, "motion_scene", settings=settings)
    assert asked.status_code == 200, asked.text
    assert read(queue_rig, asked.json()["record_id"])["settings"] == settings
    assert prepare(queue_rig, video, "motion_scene", settings=settings).status_code == 422


def test_motion_scenes_are_refused_without_enrolment_or_the_queue_grant(rig) -> None:
    item, video = rig.publish(), rig.publish("clip", kind="video")
    target = {"item": {"library_id": video["library_id"], "sha256": video["sha256"]}}
    save = {"step": "prepare", "name": "Walk"}
    settings = {"scene": "0f" * 16, "experimental": True}

    # A phone that was never paired.
    assert control(rig, "motion_scene_save", target, save).status_code == 401
    assert prepare(rig, item, "motion_scene", settings=settings).status_code == 401
    assert rig.phone.get("/api/catalog/motion_scenes").status_code == 401

    rig.pair()  # paired for review only
    for answer in (
        control(rig, "motion_scene_save", target, save),
        prepare(rig, item, "motion_scene", settings=settings),
    ):
        assert answer.status_code == 403 and answer.json() == {"error": "not_granted"}
    assert rig.outbox()["records"] == []


def test_a_frame_is_about_a_video_names_a_frame_and_waits_for_an_away_pc(queue_rig) -> None:
    """CLIP-REVIEW CR-4: the phone sends the time it was paused at (a whole number as one); the PC rounds it."""

    video = queue_rig.publish("clip", kind="video")
    paused = {"step": "queue", "frame": "at", "time_s": 3}

    def frame(item, params):
        target = {"item": {"library_id": item["library_id"], "sha256": item["sha256"]}}
        return control(queue_rig, "use_frame", target, params)

    assert frame(video, {"step": "prepare", "frame": "last"}).status_code == 200
    queued = frame(video, paused)
    assert queued.status_code == 200, queued.text
    assert read(queue_rig, queued.json()["record_id"])["params"] == paused
    assert frame(video, {"step": "prepare", "frame": "at", "time_s": 0}).status_code == 200
    assert (
        frame(queue_rig.item, {"step": "prepare", "frame": "last"}).status_code == 422
    )  # a picture
    assert (
        control(queue_rig, "use_frame", PACK, {"step": "prepare", "frame": "last"}).status_code
        == 422
    )
    assert frame(video, {"step": "queue"}).status_code == 422  # no frame named
    assert frame(video, {"step": "prepare", "frame": "at"}).status_code == 422  # no time
    assert frame(video, {"step": "prepare", "frame": "last", "time_s": 1}).status_code == 422
    assert frame(video, {"step": "prepare", "frame": "at", "time_s": -1}).status_code == 422


def test_full_settings_are_asked_about_one_item_of_either_kind_and_only_prepared(queue_rig) -> None:
    """MORE-INFO-2: More info asks the PC for an item's full prompt and settings; nothing is queued from it."""

    video = queue_rig.publish("clip", kind="video")

    def settings(target, params):
        return control(queue_rig, "item_settings", target, params)

    def about(item):
        return {"item": {"library_id": item["library_id"], "sha256": item["sha256"]}}

    asked = settings(about(video), {"step": "prepare"})
    assert asked.status_code == 200, asked.text
    assert read(queue_rig, asked.json()["record_id"])["params"] == {"step": "prepare"}
    assert settings(about(queue_rig.item), {"step": "prepare"}).status_code == 200  # a picture
    assert settings(about(video), {"step": "queue"}).status_code == 422  # read only
    assert settings(PACK, {"step": "prepare"}).status_code == 422
    assert settings(about(video), {"step": "prepare", "settings": {"steps": 4}}).status_code == 422
    # CLIP-OPEN-SOURCE: a clip's start picture is asked with the same control, by a flag
    assert settings(about(video), {"step": "prepare", "start_picture": True}).status_code == 200
    assert settings(about(video), {"step": "prepare", "start_picture": "yes"}).status_code == 422
    assert settings(about(video), {"step": "prepare", "again": True}).status_code == 200
    assert settings(about(video), {"step": "prepare", "again": "yes"}).status_code == 422


def test_an_actions_new_members_travel_unchanged(queue_rig) -> None:
    params = {
        "settings": {"upscale": True},
        "settings_version": 2,
        "recipe": {"id": "custom-soft", "revision": 3},
        "variants": {"key": "engine", "values": ["a", "b"]},
        "assist": {"suggestion_id": "suggestion-0001"},
    }

    response = prepare(queue_rig, queue_rig.item, **params)

    assert response.status_code == 200, response.text
    [record] = queue_rig.outbox()["records"]
    assert record["action_request"]["params"] == {"step": "prepare", **params}
    found = read(queue_rig, response.json()["record_id"])
    for name in ("settings_version", "recipe", "variants", "assist"):
        assert found[name] == params[name], name


def test_a_decision_that_reuses_a_controls_key_conflicts(queue_rig) -> None:
    control(queue_rig, key="k" * 20)

    response = queue_rig.decide(queue_rig.item, "keep", key="k" * 20)

    assert response.status_code == 409


def test_an_ai_ask_and_its_answer_or_its_refusal_reach_the_phone(queue_rig) -> None:
    """P7: ``assist`` names the form it is for; the PC's suggestions (or why there are none) are read back."""

    ask = {
        "step": "prepare",
        "ask": "rework_advice",
        "for": "another_model",
        "text": "more contrast",
    }
    target = {"item": queue_rig.item}
    record_id = control(queue_rig, "assist", target, ask).json()["record_id"]
    queue_rig.outbox()
    answer = {
        "ask": "rework_advice",
        "for": "another_model",
        "suggestion_id": "a" * 32,
        "said": "more contrast",
        "suggestions": [
            {"values": {"cfg": 9.0}, "label": "CFG 7 → 9", "why": "Follows the prompt more."},
            {
                "values": {"denoise": 1.0},
                "label": "Denoise 0.55 → 1",
                "why": "More change.",
                "note": "clamped",
            },
        ],
        "by": "local",
        "preview": False,
    }
    receipt = {
        "action_summary": summary("assist", job_count=0, queue_position="none", title="What next?"),
        "result": {"assist": answer},
    }

    assert queue_rig.acknowledge(record_id, receipt=receipt).status_code == 200
    assert read(queue_rig, record_id)["receipt"]["result"]["assist"] == answer

    second = control(queue_rig, "assist", target, ask).json()["record_id"]
    queue_rig.outbox()
    why = {
        "detail": "assist_unavailable",
        "result": {
            "assist": {**{k: answer[k] for k in ("ask", "for")}, "unavailable": "generating"}
        },
    }
    refused = queue_rig.acknowledge(
        second, outcome="refused", reason_code="action_unavailable", receipt=why
    )
    assert refused.status_code == 200, refused.text
    assert read(queue_rig, second)["receipt"]["result"]["assist"]["unavailable"] == "generating"


@pytest.mark.parametrize(
    "params",
    [
        {"step": "prepare", "ask": "rework_advice", "for": "Another/Model"},
        {"step": "prepare", "ask": "rework_advice", "for": "another_model", "text": "x" * 301},
        {"step": "confirm", "ask": "rework_advice", "for": "another_model"},
    ],
)
def test_a_malformed_ai_ask_is_refused_at_the_gateway(queue_rig, params) -> None:
    assert control(queue_rig, "assist", {"item": queue_rig.item}, params).status_code == 422


def test_a_pose_set_has_no_target_names_ids_and_is_only_prepared_then_confirmed(queue_rig) -> None:
    """REFPACK-POSE-SET: the PC draws the set; the phone names bodies and angles of the set and a size."""

    def pose(target, params):
        return control(queue_rig, "pose_set", target, params)

    ask = {
        "step": "prepare",
        "bodies": ["stand"],
        "angles": ["yaw00", "yawm30"],
        "size": [768, 1024],
    }
    asked = pose({}, ask)
    assert asked.status_code == 200, asked.text
    assert read(queue_rig, asked.json()["record_id"])["params"] == ask
    assert pose({}, {"step": "prepare"}).status_code == 200  # the whole set
    assert (
        pose({}, {"step": "queue"}).status_code == 422
    )  # nothing is queued, so nothing waits for an away PC
    assert pose(PACK, {"step": "prepare"}).status_code == 422
    assert pose({}, {"step": "prepare", "bodies": ["../x"]}).status_code == 422
    assert pose({}, {"step": "prepare", "size": [100, 1024]}).status_code == 422
    assert pose({}, {"step": "prepare", "settings": {"steps": 4}}).status_code == 422


def test_a_run_may_carry_row_units_by_digest_and_nothing_else(queue_rig) -> None:
    """REFPACK-PHONE: ``row_units`` name a row, a kind and a picture's SHA-256; a path or other member is refused."""

    def run(units):
        return control(
            queue_rig, "run_pack", PACK, {"step": "prepare", "rows": [1], "row_units": units}
        )

    good = {"row": 1, "kind": "face", "picture": "a" * 64}
    assert run([good]).status_code == 200
    assert run([{**good, "kind": "pose"}]).status_code == 200
    assert run([{**good, "picture": "faces/ann.png"}]).status_code == 422
    assert run([{**good, "kind": "hair"}]).status_code == 422
    assert run([{**good, "path": "../x"}]).status_code == 422
    assert run([good] * 21).status_code == 422
    # INSTANTID-USE: a face model by its name, and InstantID's own numbers.
    model = {**good, "model": "instant-id_face-adapter_sdxl"}
    assert run([{**model, "values": {"weight": 0.5, "keypoints_end": 0.8}}]).status_code == 200
    assert run([{**good, "model": "../x"}]).status_code == 422
    assert run([{**model, "values": {"weight": 3}}]).status_code == 422
    assert run([{**model, "values": {"cfg": 4.5}}]).status_code == 422


@pytest.mark.parametrize("op", ["inbox_approve", "inbox_cancel"])
def test_deciding_a_batch_needs_an_enrolled_phone_that_may_queue(rig, op) -> None:
    rig.publish()
    body = {
        "control": "queue_op",
        "target": {"batch": "lim-video-2026-12-08"},
        "params": {"step": "prepare", "op": op},
        "idempotency_key": "k" * 20,
    }

    unknown = rig.phone.post("/api/controls", json=body)
    assert unknown.status_code == 401 and unknown.json() == {"error": "not_enrolled"}

    rig.pair()
    review_only = rig.phone.post("/api/controls", json=body)
    assert review_only.status_code == 403 and review_only.json() == {"error": "not_granted"}
    assert rig.outbox()["records"] == []

    rig.pair(scopes=("review", "queue"))
    assert rig.phone.post("/api/controls", json=body).status_code == 200
