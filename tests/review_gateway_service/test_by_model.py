"""LEARNED-FIX-1: pictures for "Test it", looked up by model however old they are."""

from __future__ import annotations

import pytest
from review_gateway import by_model

from src.utils.checkpoint_identity import checkpoint_key
from tests.review_gateway_service.test_stage_groups import member, publish


def picture(rig, name: str, model: str = "juggernaut", **options) -> dict[str, str]:
    """Publish one item of ``model``, a minute after the one before."""

    rig.clock.advance(minutes=1)
    manifest, blobs = rig.manifest(name, **options)
    manifest["display"]["model"] = model
    response = rig.sync.post("/sync/v1/items", json=manifest)
    assert response.status_code == 200, response.text
    for digest in response.json()["missing"]:
        assert rig.sync.put(f"/sync/v1/media/{digest}", content=blobs[digest]).is_success
    return manifest["item"]


def found(rig, model: str | None = "juggernaut", **options) -> list[str]:
    entries = by_model.pictures(rig.gateway.store, model, **options)
    return [entry["library_id"].removeprefix("lib-").rstrip("_") for entry in entries]


@pytest.mark.parametrize(
    "name",
    [
        "juggernautXL_v9.safetensors",
        "SDXL\\sub/Model.ckpt [0a1b2c3d]",
        "Label [models/inner.sft]",
        "plain.name.v1",
        "weights.bin",
        "[abc]",
        "a [b] c",
        "",
        None,
    ],
)
def test_the_model_key_is_the_one_the_pc_writes(name) -> None:
    assert by_model.model_key(name) == checkpoint_key(name)


def test_old_pictures_are_found_behind_newer_clip_groups(rig) -> None:
    rig.pair()
    picture(rig, "old", "XL/JuggerNaut.safetensors [abc123]", run_id="20260101_000000_old")
    for index in range(32):
        picture(rig, f"clip{index}", kind="video", run_id=f"20261201_{index:06d}_clips")

    assert found(rig) == ["old"]
    assert by_model.models(rig.gateway.store) == ["juggernaut"]


def test_deleted_left_out_kept_first_then_newest_and_capped(rig) -> None:
    rig.pair()
    kept = picture(rig, "kept")
    gone = picture(rig, "gone")
    picture(rig, "older")
    picture(rig, "newer")
    picture(rig, "other", "dreamshaper")
    assert rig.decide(kept, "keep").is_success
    assert rig.decide(gone, "delete").is_success

    assert found(rig) == ["kept", "newer", "older"]
    assert found(rig, limit=2) == ["kept", "newer"]
    assert found(rig, None) == ["other", "newer", "older", "kept"]
    assert found(rig, "nobody") == []
    assert found(rig, "") == []


def test_a_model_with_only_deleted_pictures_is_not_listed(rig) -> None:
    rig.pair()
    assert rig.decide(picture(rig, "gone", "lost"), "delete").is_success
    picture(rig, "here")

    assert by_model.models(rig.gateway.store) == ["juggernaut"]


def test_stage_versions_are_one_entry_and_count_once(rig) -> None:
    rig.pair()
    for order, name in ((1, "base"), (2, "detail")):
        publish(rig, name, member(order))
    picture(rig, "alone")

    entries = by_model.pictures(rig.gateway.store, "juggernaut", limit=2)

    assert len(entries) == 2
    assert [m["library_id"] for m in entries[1]["group"]["members"]] == [
        "lib-base____",
        "lib-detail__",
    ]


def test_the_phone_asks_by_model_and_for_the_list(rig) -> None:
    assert rig.phone.get("/api/test-pictures/models").status_code == 401
    rig.pair()
    picture(rig, "mine")
    picture(rig, "theirs", "dreamshaper")

    body = rig.phone.get("/api/test-pictures", params={"model": "juggernaut", "limit": 24}).json()

    assert [item["library_id"] for item in body["items"]] == ["lib-mine____"]
    assert "thumb" in body["items"][0]["variants"]
    assert len(rig.phone.get("/api/test-pictures").json()["items"]) == 2
    assert rig.phone.get("/api/test-pictures/models").json() == {
        "models": ["dreamshaper", "juggernaut"]
    }
    assert rig.phone.get("/api/test-pictures", params={"limit": "31"}).status_code == 422


def starts(rig, kinds: str = "image", **options) -> tuple[list[str], str | None]:
    page = by_model.start_pictures(rig.gateway.store, kinds, **options)
    names = [entry["library_id"].removeprefix("lib-").rstrip("_") for entry in page["items"]]
    return names, page["next"]


def test_a_picker_reaches_a_picture_older_than_the_newest_groups(rig) -> None:
    rig.pair()
    picture(rig, "old", run_id="20260101_000000_old")
    for index in range(9):
        picture(rig, f"new{index}", run_id=f"20261201_{index:06d}_run")
    picture(rig, "clip", kind="video", run_id="20261202_000000_clips")

    first, following = starts(rig, limit=5)
    second, end = starts(rig, limit=5, after=following)

    assert first == ["new8", "new7", "new6", "new5", "new4"]
    assert second == ["new3", "new2", "new1", "new0", "old"]
    assert end is None
    assert starts(rig, "image,video", limit=2)[0] == ["clip", "new8"]


def test_start_pictures_leave_out_deleted_ones_and_a_group_is_offered_once(rig) -> None:
    rig.pair()
    publish(rig, "base", member(1))
    between = picture(rig, "between")
    rig.clock.advance(minutes=1)
    publish(rig, "detail", member(2))
    gone = picture(rig, "gone")
    assert rig.decide(gone, "delete").is_success

    first, following = starts(rig, limit=1)
    second, following = starts(rig, limit=1, after=following)

    assert (first, second) == (["detail"], [between["library_id"][4:].rstrip("_")])
    # The group's earlier version is still below the cursor, and is not offered a second time.
    assert starts(rig, limit=1, after=following) == ([], None)


def test_a_page_looks_at_a_bounded_number_of_rows(rig, monkeypatch) -> None:
    rig.pair()
    picture(rig, "old")
    for index in range(3):
        assert rig.decide(picture(rig, f"gone{index}"), "delete").is_success
    monkeypatch.setattr(by_model, "SCAN_MAX", 2)

    first, following = starts(rig)
    second, end = starts(rig, after=following)

    assert (first, second, end) == ([], ["old"], None)


def test_the_newest_first_read_does_not_sort_the_history(rig) -> None:
    query = by_model._SHOWABLE + by_model._NEWEST_FIRST
    with rig.gateway.store.connection() as db:
        plan = " ".join(row["detail"] for row in db.execute("EXPLAIN QUERY PLAN " + query))

    assert "item_newest" in plan and "TEMP B-TREE" not in plan


def test_the_phone_pages_through_start_pictures(rig) -> None:
    assert rig.phone.get("/api/start-pictures", params={"kinds": "image"}).status_code == 401
    rig.pair()
    picture(rig, "mine")

    body = rig.phone.get("/api/start-pictures", params={"kinds": "image,video"}).json()

    assert [item["library_id"] for item in body["items"]] == ["lib-mine____"]
    assert body["next"] is None
    for params in ({}, {"kinds": "video"}, {"kinds": "image", "after": "nonsense"}):
        assert rig.phone.get("/api/start-pictures", params=params).status_code == 422


def test_a_deleted_stage_version_is_never_the_face_of_its_group(rig) -> None:
    rig.pair()
    publish(rig, "base", member(1, 3))
    middle = publish(rig, "middle", member(2, 3))
    final = publish(rig, "final", member(3, 3))
    assert rig.decide(final, "delete").is_success

    entries = by_model.pictures(rig.gateway.store, "juggernaut")

    assert [e["library_id"] for e in entries] == [middle["library_id"]]
    # The members keep their places (the phone labels a stage by its place); only the face moved.
    assert [m["library_id"] for m in entries[0]["group"]["members"]] == [
        "lib-base____",
        middle["library_id"],
        final["library_id"],
    ]
    assert [e["library_id"] for e in by_model.pictures(rig.gateway.store, None)] == [
        middle["library_id"]
    ]


def test_a_group_with_every_version_deleted_is_left_out(rig) -> None:
    rig.pair()
    for order, name in ((1, "base"), (2, "final")):
        assert rig.decide(publish(rig, name, member(order)), "delete").is_success

    assert by_model.pictures(rig.gateway.store, "juggernaut") == []
    assert by_model.pictures(rig.gateway.store, None) == []


def test_a_picture_is_found_by_its_digest(rig) -> None:
    """REFPACK-MOTION-LIB: a character's start picture, however old it is; a digest that is not here finds nothing."""

    wanted = picture(rig, "old")
    for index in range(3):
        picture(rig, f"new-{index}")

    found_it = by_model.picture_with(rig.gateway.store, wanted["sha256"])

    assert [entry["sha256"] for entry in found_it["items"]] == [wanted["sha256"]]
    rig.pair()
    ask = {"kinds": "image", "sha256": wanted["sha256"]}
    assert (
        rig.phone.get("/api/start-pictures", params=ask).json()["items"][0]["sha256"]
        == wanted["sha256"]
    )
    assert rig.phone.get("/api/start-pictures", params={**ask, "sha256": "x"}).status_code == 422
    assert by_model.picture_with(rig.gateway.store, "0" * 64) == {"items": [], "next": None}
