"""LANE-FREE at the gateway: a ``hold`` puts an item in a lane without deciding it."""

from __future__ import annotations

import uuid

import pytest

from tests.review_gateway_service.test_catalog_sections import put, section
from tests.review_gateway_service.test_review_lanes_contract import LISTS
from tests.review_gateway_service.test_stage_groups import member, publish

RUN = "20261125_101500_pack"
LANE = {"id": "rework"}


def send(rig, item, verdict="hold", *, favorite=False, **members):
    if verdict == "hold":
        members.setdefault("lane", LANE)
    return rig.phone.post(
        "/api/decisions",
        json={
            **item,
            "verdict": verdict,
            "favorite": favorite,
            "idempotency_key": str(uuid.uuid4()),
            **members,
        },
    )


def run_of(rig) -> dict:
    [run] = rig.phone.get("/api/runs?groups=1").json()["runs"]
    return run


def to_review(rig) -> list[str]:
    stream = rig.phone.get("/api/runs/all?groups=1").json()["items"]
    return [item["library_id"] for item in stream]


@pytest.fixture
def hold_rig(rig):
    rig.item = publish(rig, "one")
    rig.other = publish(rig, "two")
    rig.device = rig.pair(scopes=("review", "queue"))
    return rig


def test_health_lists_lane_hold(rig) -> None:
    assert "lane_hold" in rig.sync.get("/sync/v1/health").json()["features"]


def test_a_hold_reaches_the_pc_and_the_item_leaves_the_stream_undecided(hold_rig) -> None:
    rig = hold_rig

    response = send(rig, rig.item)

    assert response.status_code == 200, response.text
    [record] = rig.outbox()["records"]
    assert record["decision"]["verdict"] == "hold" and record["decision"]["lane"] == LANE
    run = run_of(rig)
    counted = ("total", "undecided", "keep", "delete", "favorite", "held")
    assert [run[name] for name in counted] == [2, 1, 0, 0, 0, 1]
    assert to_review(rig) == [rig.other["library_id"]]
    [other] = rig.phone.get("/api/sections?groups=1").json()["sections"]
    assert other["unreviewed"] == 1


def test_a_run_with_nothing_held_says_nothing_about_it(hold_rig) -> None:
    send(hold_rig, hold_rig.item, "keep")

    assert "held" not in run_of(hold_rig)


def test_a_hold_queues_no_upload_and_a_later_keep_does(hold_rig) -> None:
    rig = hold_rig

    def uploads() -> list[str]:
        with rig.gateway.store.connection() as db:
            return [row["state"] for row in db.execute("SELECT state FROM immich_upload")]

    send(rig, rig.item, lane={"id": "gallery"})
    assert "queued" not in uploads()

    send(rig, rig.item, "keep", lane={"id": "gallery"})
    assert uploads() == ["queued"]


@pytest.mark.parametrize("verdict", ["keep", "delete"])
def test_a_decided_item_takes_no_hold(hold_rig, verdict) -> None:
    send(hold_rig, hold_rig.item, verdict)

    response = send(hold_rig, hold_rig.item)

    assert response.status_code == 409 and response.json()["error"] == "already_decided"
    assert len(hold_rig.outbox()["records"]) == 1


def test_an_item_whose_decision_was_refused_can_be_held(hold_rig) -> None:
    record_id = send(hold_rig, hold_rig.item, "keep").json()["record_id"]
    hold_rig.outbox()
    hold_rig.acknowledge(record_id, "refused", reason_code="archive_failed")

    assert send(hold_rig, hold_rig.item).status_code == 200


def test_the_pc_may_refuse_a_hold_it_has_already_decided(hold_rig) -> None:
    record_id = send(hold_rig, hold_rig.item).json()["record_id"]
    hold_rig.outbox()

    response = hold_rig.acknowledge(record_id, "refused", reason_code="already_decided")

    assert response.status_code == 200, response.text
    assert hold_rig.item["library_id"] in to_review(hold_rig)


@pytest.mark.parametrize(
    "members",
    [
        {"favorite": True},
        {"reasons": ["hands"]},
        {"tags": ["face"]},
        {"note": "later"},
        {"pair": {"group": "0123456789abcdef", "role": "chosen"}},
        {"clip_review": {"v": 1}},
    ],
)
def test_a_hold_judges_nothing(hold_rig, members) -> None:
    response = send(hold_rig, hold_rig.item, **members)

    assert response.status_code == 422, response.text
    assert hold_rig.outbox()["records"] == []


def test_a_hold_needs_a_lane(hold_rig) -> None:
    response = hold_rig.phone.post(
        "/api/decisions",
        json={**hold_rig.item, "verdict": "hold", "favorite": False, "idempotency_key": "k" * 32},
    )

    assert response.status_code == 422, response.text


def test_a_held_item_is_kept_on_the_gateway_like_an_undecided_one(hold_rig) -> None:
    rig = hold_rig
    record_id = send(rig, rig.item).json()["record_id"]
    rig.outbox()
    rig.acknowledge(record_id)
    rig.gateway.store.undecided_days = 30
    rig.clock.advance(days=20)  # long past an answered decision's window

    rig.gateway.retention()
    assert rig.item["library_id"] in [i["library_id"] for i in listed(rig)]

    rig.gateway.store.undecided_days = 0
    rig.clock.advance(days=400)
    rig.gateway.retention()
    rig.pair(code="M4NP7QRT")  # the phone itself has expired by now (PHONE-IDLE-EXPIRY)
    assert rig.item["library_id"] in [i["library_id"] for i in listed(rig)]


def listed(rig) -> list[dict]:
    return rig.phone.get(f"/api/runs/{RUN}").json()["items"]


def test_a_stage_group_with_a_held_final_waits_in_its_lane(rig) -> None:
    publish(rig, "t2i", member(1))
    final = publish(rig, "adetail", member(2))
    rig.pair(scopes=("review", "queue"))

    assert send(rig, final).status_code == 200

    assert to_review(rig) == []
    run = run_of(rig)
    assert (run["total"], run["undecided"], run["held"]) == (1, 0, 1)
    [section_] = rig.phone.get("/api/sections?groups=1").json()["sections"]
    assert section_["unreviewed"] == 0

    # Once the final is decided, the other version is to review again.
    send(rig, final, "keep", lane=LANE)
    assert to_review(rig) == [final["library_id"]]


def test_the_lists_may_say_the_pc_takes_a_hold_and_a_lane_item_may_be_held(rig) -> None:
    lists = {**LISTS, "lane_hold": True}
    assert put(rig, section(rig, "review_lists", lists)).status_code == 200
    item = {
        "library_id": "a" * 32,
        "sha256": "b" * 64,
        "media": "image",
        "state": "waiting",
        "since": "2026-11-29T10:00:00.000Z",
        "held": True,
    }
    lane = {
        "id": "rework",
        "count": 1,
        "waiting": 1,
        "started": 0,
        "done_7d": 0,
        "pages": 1,
        "items": [item],
    }
    lanes = {"lanes": [lane], "not_on_phone": {}}
    response = put(rig, section(rig, "lanes", lanes))

    assert response.status_code == 200, response.text
