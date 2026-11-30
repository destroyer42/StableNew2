"""CLIP-REVIEW at the gateway (CR-1): it takes ``clip_review``, checks its closed sets and passes it on unchanged."""

from __future__ import annotations

import pytest

from tests.review_gateway_service.test_catalog_sections import put, section
from tests.review_gateway_service.test_review_lanes_contract import GROUP, LISTS, decide

REVIEW = {
    "v": 1,
    "motion": "good",
    "action": "partly",
    "prompt": "bad",
    "identity": "good",
    "group": GROUP,
    "best": True,
    "group_size": 3,
}


@pytest.fixture
def clip_rig(rig):
    rig.item = rig.publish()
    rig.device = rig.pair(scopes=("review", "queue"))
    return rig


def test_health_lists_clip_ratings(rig) -> None:
    assert "clip_ratings" in rig.sync.get("/sync/v1/health").json()["features"]


@pytest.mark.parametrize("verdict", ["keep", "delete"])
def test_the_ratings_reach_the_pc_unchanged(clip_rig, verdict) -> None:
    response = decide(clip_rig, verdict, clip_review=REVIEW)

    assert response.status_code == 200, response.text
    [record] = clip_rig.outbox()["records"]
    assert record["decision"]["clip_review"] == REVIEW


def test_a_decision_without_ratings_carries_none(clip_rig) -> None:
    assert decide(clip_rig).status_code == 200

    [record] = clip_rig.outbox()["records"]
    assert "clip_review" not in record["decision"]


@pytest.mark.parametrize(
    "review",
    [
        {"motion": "good"},
        {"v": 2},
        {"v": True},
        {"v": 1, "motion": "great"},
        {"v": 1, "action": "achieved"},
        {"v": 1, "sharpness": "good"},
        {"v": 1, "group": "0123"},
        {"v": 1, "best": "yes"},
        {"v": 1, "group_size": 7},
        None,
    ],
)
def test_unknown_values_are_refused(clip_rig, review) -> None:
    response = decide(clip_rig, clip_review=review)

    assert response.status_code == 422, response.text
    assert clip_rig.outbox()["records"] == []


def test_the_lists_may_say_the_pc_takes_ratings(rig) -> None:
    assert put(rig, section(rig, "review_lists", LISTS)).status_code == 200
    assert (
        put(rig, section(rig, "review_lists", {**LISTS, "clip_ratings": True})).status_code == 200
    )
    assert (
        put(rig, section(rig, "review_lists", {**LISTS, "clip_ratings": False})).status_code != 200
    )
