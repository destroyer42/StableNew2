"""DELETE-OWN-LANE at the gateway: the PC's "Deleted" lane keeps, and may bring back, the copies it lists."""

from __future__ import annotations

import hashlib
import json
import logging

import pytest
from review_gateway import lane_policy

from tests.review_gateway_service.test_catalog_sections import put, section

SINCE = "2026-11-25T10:00:00.000Z"


def entry(item, **members) -> dict:
    return {**item, "media": "image", "state": "waiting", "since": SINCE, **members}


def list_deleted(rig, *entries, lane="deleted", pages=1):
    lanes = [
        {
            "id": lane,
            "count": len(entries),
            "waiting": len(entries),
            "started": 0,
            "done_7d": 0,
            "pages": pages,
            "items": list(entries),
        }
    ]
    body = {"lanes": lanes, "not_on_phone": {}}
    revision = hashlib.sha256(json.dumps(body).encode()).hexdigest()
    return put(rig, section(rig, "lanes", body, revision=revision))


def second_page(rig, *entries) -> None:
    body = {"lane": "deleted", "page": 2, "items": list(entries)}
    revision = hashlib.sha256(json.dumps(body).encode()).hexdigest()
    answer = put(rig, section(rig, "lanes/deleted/2", body, revision=revision), "lanes/deleted/2")
    assert answer.status_code < 300, answer.text


def purge(rig, name: str) -> dict[str, str]:
    """An item deleted on the phone whose copy the gateway has dropped."""

    item = rig.publish(name)
    record_id = rig.decide(item, "delete").json()["record_id"]
    rig.outbox()
    rig.acknowledge(record_id)
    rig.clock.advance(days=3)
    rig.gateway.retention()
    assert status(rig, name) == "purged"
    return item


def status(rig, name: str) -> str:
    return rig.sync.post("/sync/v1/items", json=rig.manifest(name)[0]).json()["status"]


def thumb(rig, item) -> int:
    return rig.phone.get(f"/media/{item['library_id']}/{item['sha256']}/thumb").status_code


def seen_in_lists(rig) -> list[str]:
    """Every item a list of things to look at shows."""

    runs = rig.phone.get("/api/runs?groups=1").json()["runs"]
    items = rig.phone.get("/api/runs/all?groups=1").json()["items"]
    for run in runs:
        items += rig.phone.get(f"/api/runs/{run['run_id']}").json()["items"]
    return sorted({item["library_id"] for item in items})


@pytest.fixture
def lane_rig(rig):
    rig.pair(scopes=("review", "queue"))
    return rig


def test_health_lists_the_feature(rig) -> None:
    assert "lane_item_note" in rig.sync.get("/sync/v1/health").json()["features"]


def test_a_lane_item_may_carry_its_note_and_an_older_pc_sends_none(lane_rig) -> None:
    item = lane_rig.publish()

    assert list_deleted(lane_rig, entry(item, note="Six fingers")).status_code == 200
    [lane] = lane_rig.phone.get("/api/catalog/lanes").json()["body"]["lanes"]
    assert lane["items"][0]["note"] == "Six fingers"
    assert list_deleted(lane_rig, entry(item), lane="rework").status_code == 200
    assert list_deleted(lane_rig, entry(item, note="x" * 201)).status_code == 422


def test_the_note_is_not_logged(lane_rig, caplog) -> None:
    caplog.set_level(logging.DEBUG)

    list_deleted(lane_rig, entry(lane_rig.publish(), note="private words"))
    lane_rig.gateway.retention()

    assert "private words" not in caplog.text


def test_only_a_listed_item_gets_a_new_copy(lane_rig) -> None:
    listed = purge(lane_rig, "listed")
    purge(lane_rig, "unlisted")

    list_deleted(lane_rig, entry(listed))
    lane_rig.publish("listed")

    assert thumb(lane_rig, listed) == 200
    assert status(lane_rig, "unlisted") == "purged"


def test_another_lane_brings_nothing_back(lane_rig) -> None:
    item = purge(lane_rig, "one")

    list_deleted(lane_rig, entry(item), lane="rework")

    assert status(lane_rig, "one") == "purged"


def test_no_more_than_the_limit_is_held(lane_rig, monkeypatch) -> None:
    monkeypatch.setattr(lane_policy, "DELETED_LIMIT", 1)
    first, second = purge(lane_rig, "first"), purge(lane_rig, "second")

    list_deleted(lane_rig, entry(first), entry(second))

    assert status(lane_rig, "first") == "incomplete"
    assert status(lane_rig, "second") == "purged"


def test_a_copy_goes_when_its_item_leaves_the_lane(lane_rig) -> None:
    item = purge(lane_rig, "one")
    list_deleted(lane_rig, entry(item))
    lane_rig.publish("one")
    lane_rig.clock.advance(days=30)
    lane_rig.gateway.retention()
    assert thumb(lane_rig, item) == 200

    list_deleted(lane_rig)
    lane_rig.gateway.retention()
    assert thumb(lane_rig, item) == 200, "it may only be on its way to another page"
    lane_rig.clock.advance(days=1)
    lane_rig.gateway.retention()

    assert thumb(lane_rig, item) == 404
    assert status(lane_rig, "one") == "purged"


def test_a_copy_outlives_its_items_move_from_one_page_to_another(lane_rig) -> None:
    """The PC sends the pages one by one and a copy only once, so an item on neither page must not lose it."""

    moving, other = purge(lane_rig, "moving"), purge(lane_rig, "other")
    list_deleted(lane_rig, entry(moving), pages=2)
    second_page(lane_rig, entry(other))
    lane_rig.publish("moving")
    lane_rig.publish("other")

    list_deleted(
        lane_rig, entry(other), pages=2
    )  # page 2 is still the old one: "moving" is on neither
    lane_rig.gateway.retention()
    second_page(lane_rig, entry(moving))
    lane_rig.clock.advance(days=30)
    lane_rig.gateway.retention()

    assert thumb(lane_rig, moving) == 200
    assert thumb(lane_rig, other) == 200


def test_a_copy_is_in_no_list_and_no_count(lane_rig) -> None:
    item = purge(lane_rig, "one")
    list_deleted(lane_rig, entry(item))
    lane_rig.publish("one")

    assert seen_in_lists(lane_rig) == []
    assert lane_rig.phone.get("/api/runs?groups=1").json()["runs"] == []
    assert lane_rig.phone.get("/api/sections?groups=1").json()["sections"] == []


def test_an_item_deleted_on_the_pc_leaves_to_review(lane_rig) -> None:
    gone, other = lane_rig.publish("gone"), lane_rig.publish("other")

    list_deleted(lane_rig, entry(gone))

    assert seen_in_lists(lane_rig) == [other["library_id"]]
    [found] = lane_rig.phone.get("/api/sections?groups=1").json()["sections"]
    assert found["unreviewed"] == 1


def test_an_item_deleted_on_the_phone_stays_in_its_run_until_it_is_purged(lane_rig) -> None:
    item = lane_rig.publish()
    lane_rig.decide(item, "delete")

    list_deleted(lane_rig, entry(item))

    assert seen_in_lists(lane_rig) == [item["library_id"]]


def test_a_new_copy_opens_no_rating_task(lane_rig) -> None:
    item = purge(lane_rig, "one")
    list_deleted(lane_rig, entry(item))

    lane_rig.publish("one")

    with lane_rig.gateway.store.connection() as database:
        assert database.execute("SELECT count(*) FROM rating_task").fetchone()[0] == 0


def test_restore_makes_it_an_ordinary_kept_item(lane_rig) -> None:
    item = purge(lane_rig, "one")
    list_deleted(lane_rig, entry(item))
    lane_rig.publish("one")

    assert lane_rig.decide(item, "keep").status_code == 200
    assert seen_in_lists(lane_rig) == [item["library_id"]]
    list_deleted(lane_rig)
    lane_rig.gateway.retention()

    assert thumb(lane_rig, item) == 200


def test_a_copy_waits_for_a_decision_the_pc_has_not_read(lane_rig) -> None:
    item = purge(lane_rig, "one")
    list_deleted(lane_rig, entry(item))
    lane_rig.publish("one")
    lane_rig.decide(item, "delete")

    list_deleted(lane_rig)
    lane_rig.gateway.retention()

    assert thumb(lane_rig, item) == 200
