"""PHONE-UX-17A: a review stream of pictures only, and the number the phone puts on its filter."""

from __future__ import annotations

import pytest


@pytest.fixture
def world(rig):
    rig.picture = rig.publish("picture", source="pipeline")
    rig.other = rig.publish("other", run_id="20261126_090000_later", source="testing")
    rig.clip = rig.publish("clip", kind="video", source="video")
    rig.pair()
    return rig


def stream(rig, **params) -> dict:
    response = rig.phone.get("/api/runs/all:pictures", params={"groups": 1, **params})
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
