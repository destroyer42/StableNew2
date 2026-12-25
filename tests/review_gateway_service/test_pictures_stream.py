"""PHONE-UX-17A: a review stream of pictures only, and the number the phone puts on its filter."""

from __future__ import annotations

import pytest

from tests.review_gateway_service.test_lane_hold import send


@pytest.fixture
def world(rig):
    rig.picture = rig.publish("picture", source="pipeline")
    rig.other = rig.publish("other", run_id="20261126_090000_later", source="testing")
    rig.clip = rig.publish("clip", kind="video", source="video")
    rig.pair()
    return rig


def stream(rig, **params) -> dict:
    """One page, asked for as the phone does: only a page carries ``totals``."""

    asked = {"groups": 1, "limit": 50, **params}
    response = rig.phone.get("/api/runs/all:pictures", params=asked)
    assert response.status_code == 200, response.text
    return response.json()


def ids(items) -> set[str]:
    return {item["library_id"] for item in items}


def test_the_pictures_stream_lists_every_sections_pictures_and_no_clip(world):
    assert ids(stream(world)["items"]) == {world.picture["library_id"], world.other["library_id"]}


def test_the_pictures_stream_pages_by_the_same_rule(world):
    first = stream(world, limit=1)
    assert first["totals"] == {"all": 2, "todo": 2}
    rest = stream(world, limit=1, after=first["next"])
    assert rest["next"] is None
    assert ids(first["items"] + rest["items"]) == ids(stream(world)["items"])


def counted(rig) -> int:
    response = rig.phone.get("/api/sections", params={"groups": 1})
    return sum(entry["pictures"] for entry in response.json()["sections"])


@pytest.mark.parametrize("verdict", ["keep", "delete", "hold"])
def test_the_count_on_the_filter_is_what_the_stream_gives_after_rating(world, verdict):
    assert counted(world) == stream(world)["totals"]["todo"] == 2
    assert send(world, world.picture, verdict).is_success  # a hold names its lane
    assert counted(world) == stream(world)["totals"]["todo"] == 1
    assert world.decide(world.clip, "keep").is_success  # a clip changes neither
    assert counted(world) == stream(world)["totals"]["todo"] == 1


def test_a_picture_the_pc_refused_is_back_in_the_stream_and_the_count(world):
    assert world.decide(world.picture, "keep").is_success
    [record] = world.outbox()["records"]
    assert world.acknowledge(
        record["record_id"], "refused", reason_code="digest_mismatch"
    ).is_success
    assert counted(world) == stream(world)["totals"]["todo"] == 2
    assert world.picture["library_id"] in ids(stream(world)["items"])
