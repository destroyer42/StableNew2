"""CLIP-REVIEW CR-3 on the gateway: a clip's group (the manifest's ``clip_group``), the run that lists one group by id,
and an earlier clip joined to a group through the item-sources route."""

from __future__ import annotations

import uuid

import pytest

GROUP = "0123456789abcdef"
OTHER = "fedcba9876543210"
RUN = "20261125_101500_pack"


def member(order: int, of: int = 3, group: str = GROUP, varies: str | None = "Seed 1") -> dict:
    body = {"group": group, "order": order, "of": of}
    if varies:
        body["varies"] = varies
    return body


def publish(
    rig, name: str, clip_group: dict | None = None, *, kind: str = "video", **options
) -> dict[str, str]:
    manifest, blobs = rig.manifest(name, kind=kind, **options)
    if clip_group is not None:
        manifest["clip_group"] = clip_group
    response = rig.sync.post("/sync/v1/items", json=manifest)
    assert response.status_code == 200, response.text
    for digest in response.json()["missing"]:
        assert rig.sync.put(f"/sync/v1/media/{digest}", content=blobs[digest]).is_success
    return manifest["item"]


def group_items(rig, group: str = GROUP) -> list[dict]:
    response = rig.phone.get(f"/api/runs/clipgroup:{group}?groups=1")
    assert response.status_code == 200, response.text
    return response.json()["items"]


def decide(rig, item: dict, verdict: str):
    response = rig.phone.post(
        "/api/decisions",
        json={**item, "verdict": verdict, "favorite": False, "idempotency_key": str(uuid.uuid4())},
    )
    assert response.status_code in (200, 201, 202), response.text


@pytest.fixture
def world(rig):
    rig.a = publish(rig, "a", member(1, varies="Seed 1"))
    rig.b = publish(rig, "b", member(2, varies="Seed 2"))
    rig.other = publish(rig, "other", member(1, 2, OTHER))
    rig.single = publish(rig, "single")
    rig.device = rig.pair(scopes=("review", "queue"))
    return rig


def test_health_lists_the_feature(world) -> None:
    assert "clip_groups" in world.sync.get("/sync/v1/health").json()["features"]


def test_a_group_is_listed_by_its_id_with_each_clips_place(world) -> None:
    listed = group_items(world)

    assert [item["library_id"] for item in listed] == [world.a["library_id"], world.b["library_id"]]
    assert [item["clip_group"] for item in listed] == [
        member(1, varies="Seed 1"),
        member(2, varies="Seed 2"),
    ]
    assert group_items(world, OTHER)[0]["library_id"] == world.other["library_id"]


def test_an_unknown_group_is_empty(world) -> None:
    assert group_items(world, "00000000deadbeef") == []


def test_every_item_says_whether_it_is_in_a_group(world) -> None:
    served = {item["library_id"]: item for item in world.phone.get("/api/runs/all").json()["items"]}

    assert served[world.a["library_id"]]["clip_group"]["group"] == GROUP
    assert served[world.single["library_id"]]["clip_group"] is None


def test_a_decided_member_is_still_in_its_group(world) -> None:
    decide(world, world.a, "delete")

    listed = group_items(world)

    assert len(listed) == 2
    first = next(item for item in listed if item["library_id"] == world.a["library_id"])
    assert first["decision"]["verdict"] == "delete" and first["state"] != "undecided"


def test_a_late_member_joins_the_group(world) -> None:
    late = publish(world, "late", member(3, varies="Seed 3"))

    assert [item["library_id"] for item in group_items(world)][-1] == late["library_id"]
    assert len(group_items(world)) == 3


def test_a_group_listing_is_not_a_run_in_the_runs_list(world) -> None:
    ids = [run["run_id"] for run in world.phone.get("/api/runs").json()["runs"]]

    assert not any(run_id.startswith("clipgroup:") for run_id in ids)


def test_a_clip_published_earlier_is_joined_by_the_item_sources_route(rig) -> None:
    first = publish(rig, "first")
    second = publish(rig, "second", member(2, 2))
    rig.pair(scopes=("review", "queue"))
    assert [item["library_id"] for item in group_items(rig)] == [second["library_id"]]

    response = rig.sync.post(
        "/sync/v1/item-sources",
        json={
            "schema_version": "stablenew.review-gateway-sync.v1",
            "type": "item_sources",
            "items": [
                {"library_id": first["library_id"], "source": "video", "clip_group": member(1, 2)}
            ],
        },
    )

    assert response.status_code == 200, response.text
    listed = group_items(rig)
    assert [item["library_id"] for item in listed] == [first["library_id"], second["library_id"]]
    assert listed[0]["clip_group"]["order"] == 1


def test_a_clip_already_in_another_group_is_not_moved(world) -> None:
    response = world.sync.post(
        "/sync/v1/item-sources",
        json={
            "schema_version": "stablenew.review-gateway-sync.v1",
            "type": "item_sources",
            "items": [
                {
                    "library_id": world.other["library_id"],
                    "source": "video",
                    "clip_group": member(1, 3),
                }
            ],
        },
    )

    assert response.status_code == 200, response.text
    assert [item["library_id"] for item in group_items(world, OTHER)] == [world.other["library_id"]]
    assert world.other["library_id"] not in [item["library_id"] for item in group_items(world)]


def test_a_picture_is_never_put_in_a_clip_group(rig) -> None:
    picture = publish(rig, "picture", kind="image")
    rig.pair(scopes=("review", "queue"))

    rig.sync.post(
        "/sync/v1/item-sources",
        json={
            "schema_version": "stablenew.review-gateway-sync.v1",
            "type": "item_sources",
            "items": [
                {
                    "library_id": picture["library_id"],
                    "source": "pipeline",
                    "clip_group": member(1, 2),
                }
            ],
        },
    )

    assert group_items(rig) == []


@pytest.mark.parametrize(
    "bad",
    [
        {"group": GROUP, "order": 1, "of": 7},
        {"group": GROUP, "order": 7, "of": 6},
        {"group": "nope", "order": 1, "of": 2},
        {"group": GROUP, "order": 1, "of": 2, "varies": ""},
        {"group": GROUP, "order": 1, "of": 2, "extra": 1},
    ],
)
def test_a_member_outside_the_contract_is_refused(rig, bad) -> None:
    manifest, _blobs = rig.manifest("bad", kind="video")
    manifest["clip_group"] = bad

    assert rig.sync.post("/sync/v1/items", json=manifest).status_code == 422
