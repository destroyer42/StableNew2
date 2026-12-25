"""REVIEW-LANES LANES-H on the gateway: a job's stage versions of one picture are one entry for a phone that asks."""

from __future__ import annotations

import uuid

import pytest

SCHEMA = "stablenew.review-gateway-sync.v1"
GROUP = "0123456789abcdef"
OTHER = "fedcba9876543210"


def member(order: int, of: int = 2, group: str = GROUP, path: str = "txt2img+adetailer") -> dict:
    return {
        "group": group,
        "order": order,
        "of": of,
        "role": "final" if order == of else "earlier",
        "stage_path": path,
    }


def publish(rig, name: str, stage_group: dict | None = None, **options) -> dict[str, str]:
    manifest, blobs = rig.manifest(name, **options)
    if stage_group is not None:
        manifest["stage_group"] = stage_group
    response = rig.sync.post("/sync/v1/items", json=manifest)
    assert response.status_code == 200, response.text
    for digest in response.json()["missing"]:
        assert rig.sync.put(f"/sync/v1/media/{digest}", content=blobs[digest]).is_success
    return manifest["item"]


def items(rig, run_id: str = "20261125_101500_pack", *, groups: bool = True) -> list[dict]:
    query = "?groups=1" if groups else ""
    response = rig.phone.get(f"/api/runs/{run_id}{query}")
    assert response.status_code == 200, response.text
    return response.json()["items"]


def decide(rig, item: dict, verdict: str, role: str, group: str = GROUP):
    return rig.phone.post(
        "/api/decisions",
        json={
            **item,
            "verdict": verdict,
            "favorite": False,
            "pair": {"group": group, "role": role},
            "idempotency_key": str(uuid.uuid4()),
        },
    )


@pytest.fixture
def world(rig):
    rig.txt2img = publish(rig, "t2i", member(1))
    rig.final = publish(rig, "adetail", member(2))
    rig.single = publish(rig, "single")
    rig.device = rig.pair(scopes=("review", "queue"))
    return rig


def test_health_offers_stage_groups(world) -> None:
    assert "item_stage_group" in world.sync.get("/sync/v1/health").json()["features"]


def test_a_two_stage_job_is_one_entry_with_both_members_in_stage_order(world) -> None:
    listed = items(world)

    assert len(listed) == 2
    grouped, single = listed
    assert grouped["library_id"] == world.final["library_id"]  # the final stands for the group
    assert grouped["group"]["id"] == GROUP and grouped["group"]["kind"] == "stage"
    assert grouped["group"]["stage_path"] == "txt2img+adetailer" and grouped["group"]["of"] == 2
    members = grouped["group"]["members"]
    assert [m["library_id"] for m in members] == [
        world.txt2img["library_id"],
        world.final["library_id"],
    ]
    assert [m["stage_group"]["role"] for m in members] == ["earlier", "final"]
    assert single["group"] is None and single["stage_group"] is None


def test_an_old_phone_still_gets_separate_items_as_today(world) -> None:
    listed = items(world, groups=False)

    assert len(listed) == 3
    assert all("group" not in item and "stage_group" not in item for item in listed)
    runs = world.phone.get("/api/runs").json()["runs"]
    assert runs[0]["total"] == 3


def test_the_run_list_counts_a_group_once_and_shows_its_final(world) -> None:
    runs = world.phone.get("/api/runs?groups=1").json()["runs"]

    assert runs[0]["total"] == 2 and runs[0]["undecided"] == 2
    covers = [cover["library_id"] for cover in runs[0]["covers"]]
    assert world.txt2img["library_id"] not in covers and world.final["library_id"] in covers


def test_the_review_home_counts_a_group_once_for_a_phone_that_asks(world) -> None:
    """LANES-I: "Review all (N)" counts what the stream lists, so a two-stage job is one; an old phone counts items."""

    def counted(query: str) -> dict:
        sections = world.phone.get(f"/api/sections{query}").json()["sections"]
        return next(entry for entry in sections if entry["id"] == "other")

    assert counted("?groups=1") == {
        "id": "other",
        "total": 2,
        "unreviewed": 2,
        "new": 2,
        "pictures": 2,
    }
    assert counted("")["total"] == 3 and counted("")["unreviewed"] == 3

    decide(
        world, world.txt2img, "delete", "neither"
    )  # one member decided: the group is still to review
    assert counted("?groups=1")["unreviewed"] == 2
    decide(world, world.final, "keep", "chosen")
    assert counted("?groups=1")["unreviewed"] == 1


def test_keep_final_sends_one_record_per_member_and_the_group_counts_as_kept(world) -> None:
    assert decide(world, world.final, "keep", "chosen").status_code == 200
    assert decide(world, world.txt2img, "delete", "superseded").status_code == 200

    records = world.outbox()["records"]
    assert [record["decision"]["pair"]["role"] for record in records] == ["chosen", "superseded"]
    runs = world.phone.get("/api/runs?groups=1").json()["runs"]
    assert runs[0]["keep"] == 1 and runs[0]["delete"] == 0 and runs[0]["undecided"] == 1


def test_superseded_on_a_keep_is_refused(world) -> None:
    response = decide(world, world.txt2img, "keep", "superseded")

    assert response.status_code == 422
    assert response.json()["error"] == "invalid_record"


def test_the_stream_lists_a_group_while_any_member_is_undecided(world) -> None:
    decide(world, world.txt2img, "delete", "neither")
    stream = items(world, "all")
    assert {entry["library_id"] for entry in stream} == {
        world.final["library_id"],
        world.single["library_id"],
    }
    grouped = next(entry for entry in stream if entry["group"])
    assert [m["state"] for m in grouped["group"]["members"]] == ["pending", "undecided"]

    decide(world, world.final, "delete", "neither")
    assert [entry["library_id"] for entry in items(world, "all")] == [world.single["library_id"]]


def test_a_group_with_one_member_on_the_gateway_is_a_plain_item(rig) -> None:
    lone = publish(rig, "lone", member(2, group=OTHER))
    rig.pair()

    listed = items(rig)

    assert [entry["library_id"] for entry in listed] == [lone["library_id"]]
    assert listed[0]["group"] is None and listed[0]["stage_group"]["group"] == OTHER


def test_items_published_before_are_labelled_once_and_keep_a_group_they_have(world) -> None:
    older = publish(world, "older")
    newer = publish(world, "newer")
    body = {
        "schema_version": SCHEMA,
        "type": "item_sources",
        "items": [
            {
                "library_id": older["library_id"],
                "source": "pipeline",
                "stage_group": member(1, group=OTHER),
            },
            {
                "library_id": newer["library_id"],
                "source": "pipeline",
                "stage_group": member(2, group=OTHER),
            },
            # an item that has a group keeps it
            {
                "library_id": world.final["library_id"],
                "source": "pipeline",
                "stage_group": member(2, group=OTHER),
            },
        ],
    }

    assert world.sync.post("/sync/v1/item-sources", json=body).status_code == 200

    groups = {entry["group"]["id"]: entry for entry in items(world) if entry["group"]}
    assert set(groups) == {GROUP, OTHER}
    assert len(groups[GROUP]["group"]["members"]) == 2
    assert [m["library_id"] for m in groups[OTHER]["group"]["members"]] == [
        older["library_id"],
        newer["library_id"],
    ]


def test_a_malformed_stage_group_is_refused(rig) -> None:
    manifest, _blobs = rig.manifest("bad")
    manifest["stage_group"] = {**member(1), "role": "final", "order": 5}

    assert rig.sync.post("/sync/v1/items", json=manifest).status_code == 422


def test_a_result_beside_its_original_is_a_parent_group(rig) -> None:
    original = publish(rig, "orig")
    result = publish(rig, "desk", made_from=original)
    rig.pair()

    listed = {entry["library_id"]: entry for entry in items(rig)}

    group = listed[result["library_id"]]["group"]
    assert group["kind"] == "parent" and len(group["id"]) == 16
    assert [m["library_id"] for m in group["members"]] == [
        original["library_id"],
        result["library_id"],
    ]
