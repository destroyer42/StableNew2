"""REVIEW-LANES LANES-B at the gateway (design 4.6): Gallery albums, the upload hold and the retention pin.

The gateway follows the PC's published ``review_lists`` and ``lanes`` sections and decides nothing of its own. It talks
real HTTP to ``FakeImmich``; the clock is faked.
"""

from __future__ import annotations

import hashlib
import uuid

import pytest

from tests.review_gateway_service.test_catalog_sections import put, section
from tests.review_gateway_service.test_immich_upload import RUN, Immich


def album_id(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()[:16]


def lane(id_: str, media=("image", "clip"), actions=(), upload="now", **extra) -> dict:
    return {
        "id": id_,
        "label": id_.title(),
        "media": list(media),
        "actions": list(actions),
        "upload": upload,
        "order": 10,
        **extra,
    }


LISTS = {
    "version": 1,
    "reasons": [],
    "lanes": [
        lane("gallery", actions=["album"]),
        lane("inbox"),
        lane("rework", media=["image"], actions=["fix_hands", "desk"], upload="on_leave"),
        lane("clip", media=["image"], actions=["make_video"]),
        lane("continue", media=["clip"], actions=["continue_clip"]),
        lane("again", media=["clip"], actions=["rerun_clip"], upload="on_leave"),
        lane("harvest", media=["clip"], actions=["desk"]),
        lane("done", system=True),
    ],
    "default_lane": {"image": "gallery", "clip": "gallery"},
    "albums": [{"id": album_id("Portraits"), "label": "Portraits"}],
    "rate_criteria": [{"id": "overall", "label": "Overall"}],
}


class Lanes(Immich):
    def lists(self, body: dict | None = None, revision: str = "1") -> None:
        sent = section(self.rig, "review_lists", body or LISTS)
        sent["revision"] = hashlib.sha256(revision.encode()).hexdigest()
        assert put(self.rig, sent).status_code == 200

    def lanes(self, pinned: dict[str, list[tuple[dict, str]]], pages: int = 1) -> None:
        """The PC's ``lanes`` overview: ``{lane id: [(item, state)]}``."""

        body = {
            "lanes": [
                {
                    "id": lane_id,
                    "count": len(items),
                    "waiting": len(items),
                    "started": 0,
                    "done_7d": 0,
                    "pages": pages,
                    "items": [lane_item(item, state) for item, state in items],
                }
                for lane_id, items in pinned.items()
            ],
            "not_on_phone": {},
        }
        assert put(self.rig, section(self.rig, "lanes", body)).status_code == 200

    def move(self, item: dict, verdict: str = "keep", **members) -> str:
        response = self.rig.phone.post(
            "/api/decisions",
            json={
                **item,
                "verdict": verdict,
                "favorite": False,
                "idempotency_key": str(uuid.uuid4()),
                **members,
            },
        )
        assert response.status_code == 200, response.text
        return response.json()["record_id"]

    def answered(self, record_id: str) -> None:
        self.rig.outbox()
        self.rig.acknowledge(record_id, "applied")

    def album(self, name: str) -> list[str]:
        return next(a["assets"] for a in self.fake.albums.values() if a["name"] == name)


def lane_item(item: dict, state: str = "waiting") -> dict:
    return {**item, "media": "image", "state": state, "since": "2026-11-25T12:00:00.000Z"}


@pytest.fixture
def lanes(tmp_path, clock):
    instance = Lanes(tmp_path, clock)
    instance.lists()
    yield instance
    instance.close()


# --- Gallery albums -------------------------------------------------------------------------------------------------


def test_a_new_gallery_album_is_created_and_holds_the_asset_beside_the_run_album(lanes) -> None:
    item = lanes.rig.publish()
    record_id = lanes.move(item, lane={"id": "gallery", "album": {"name": "Test"}})

    assert lanes.settle() == ["done", "idle"]

    asset_id, _asset = lanes.only_asset()
    assert lanes.album(RUN) == [asset_id] and lanes.album("Test") == [asset_id]
    receipt = lanes.receipts()[record_id]
    assert receipt["status"] == "uploaded"
    assert (receipt["album"], receipt["lane_album"]) == (RUN, "Test")


def test_a_listed_album_is_resolved_by_id_and_found_by_name(lanes) -> None:
    existing = lanes.fake.add_album("Portraits")
    item = lanes.rig.publish()
    record_id = lanes.move(item, lane={"id": "gallery", "album": {"id": album_id("Portraits")}})

    lanes.settle()

    assert lanes.fake.albums[existing]["assets"] == [lanes.only_asset()[0]]
    assert lanes.fake.calls("POST", "/api/albums") == 1  # the run album only
    assert lanes.receipts()[record_id]["lane_album"] == "Portraits"


@pytest.mark.parametrize(
    "asked",
    [
        {"id": "gallery", "album": {"id": "0123456789abcdef"}},  # not in the PC's list
        {"id": "inbox", "album": {"name": "Test"}},  # a lane without the album action
        {
            "id": "c_not_listed",
            "album": {"name": "Test"},
        },  # becomes the default lane, with no album
    ],
)
def test_an_album_the_lists_do_not_offer_leaves_the_run_album_only(lanes, asked) -> None:
    record_id = lanes.move(lanes.rig.publish(), lane=asked)

    lanes.settle()

    assert [a["name"] for a in lanes.fake.albums.values()] == [RUN]
    assert "lane_album" not in lanes.receipts()[record_id]


def test_a_refused_gallery_album_is_reported_and_retried_without_a_second_upload(lanes) -> None:
    lanes.fake.refusing.add("Test")
    item = lanes.rig.publish()
    record_id = lanes.move(item, lane={"id": "gallery", "album": {"name": "Test"}})

    assert lanes.settle() == ["failed"]

    receipt = lanes.receipts()[record_id]
    assert receipt["status"] == "failed" and receipt["error_code"] == "immich_album_refused"
    assert receipt["lane_album"] == "Test"
    assert lanes.album(RUN) == [lanes.only_asset()[0]]  # the run album is unaffected
    lanes.fake.refusing.clear()
    assert lanes.settle(seconds=31) == ["done", "idle"]
    assert len(lanes.fake.uploads) == 1
    receipt = lanes.receipts()[record_id]
    assert receipt["status"] == "uploaded" and receipt["lane_album"] == "Test"


def test_moving_an_uploaded_item_into_an_album_never_uploads_it_twice(lanes) -> None:
    item = lanes.rig.publish()
    lanes.move(item)
    lanes.settle()

    record_id = lanes.move(item, lane={"id": "gallery", "album": {"name": "Test"}})
    assert lanes.settle() == ["done", "idle"]

    assert len(lanes.fake.uploads) == 1
    assert lanes.album("Test") == [lanes.only_asset()[0]]
    receipt = lanes.receipts()[record_id]
    assert (receipt["status"], receipt["lane_album"]) == ("duplicate", "Test")


# --- the upload hold (D2) -------------------------------------------------------------------------------------------


def test_a_rework_keep_waits_and_a_move_to_gallery_uploads_it_once(lanes) -> None:
    item = lanes.rig.publish()
    held = lanes.move(item, lane={"id": "rework", "action": "fix_hands"})

    assert lanes.settle(seconds=3600) == ["idle"]
    assert lanes.fake.requests == [] and held not in lanes.receipts()
    moved = lanes.move(item, lane={"id": "gallery"})

    assert lanes.settle() == ["done", "idle"]
    assert len(lanes.fake.uploads) == 1
    assert lanes.receipts()[moved]["status"] == "uploaded"
    assert lanes.settle(seconds=3600) == ["idle"]


def test_an_again_keep_holds_a_clips_upload_until_it_leaves_the_lane(lanes) -> None:
    """CLIP-REVIEW OD-C4: a clip kept to be made again is usually one the owner does not want to keep."""

    clip = lanes.rig.publish("clip", kind="video")
    held = lanes.move(clip, lane={"id": "again", "action": "rerun_clip"})

    assert lanes.settle(seconds=3600) == ["idle"]
    assert lanes.fake.requests == [] and held not in lanes.receipts()

    moved = lanes.move(clip, lane={"id": "gallery"})  # it was worth keeping after all

    assert lanes.settle() == ["done", "idle"]
    assert len(lanes.fake.uploads) == 1 and lanes.receipts()[moved]["status"] == "uploaded"


def test_marking_an_again_clip_done_ends_the_hold(lanes) -> None:
    clip = lanes.rig.publish("clip", kind="video")
    lanes.move(clip, lane={"id": "again"})
    assert lanes.settle() == ["idle"]

    lanes.move(clip, lane={"id": "done"})  # Mark done

    assert lanes.settle() == ["done", "idle"]
    assert len(lanes.fake.uploads) == 1


@pytest.mark.parametrize("lane_id", ["continue", "harvest", None])  # None: Frame's plain Keep
def test_a_continue_a_harvest_and_a_frame_clip_upload_as_any_keep(lanes, lane_id) -> None:
    clip = lanes.rig.publish("clip", kind="video")

    lanes.move(clip, **({"lane": {"id": lane_id}} if lane_id else {}))

    assert lanes.settle() == ["done", "idle"]
    assert len(lanes.fake.uploads) == 1


def test_a_clip_sent_to_again_after_its_upload_left_leaves_immich_alone(lanes) -> None:
    clip = lanes.rig.publish("clip", kind="video")
    lanes.move(clip)
    lanes.settle()

    lanes.move(clip, lane={"id": "again"})

    assert lanes.settle() == ["idle"]
    assert len(lanes.fake.uploads) == 1 and len(lanes.fake.assets) == 1


def test_mark_done_ends_the_hold(lanes) -> None:
    item = lanes.rig.publish()
    lanes.move(item, lane={"id": "rework", "action": "desk"})
    assert lanes.settle() == ["idle"]

    lanes.move(item, lane={"id": "done"})

    assert lanes.settle() == ["done", "idle"]
    assert len(lanes.fake.uploads) == 1


def test_a_move_into_rework_before_the_upload_left_holds_it(lanes) -> None:
    item = lanes.rig.publish()
    lanes.move(item)
    lanes.move(item, lane={"id": "rework"})

    assert lanes.settle() == ["idle"]
    assert lanes.fake.requests == []


def test_a_move_into_rework_after_the_upload_leaves_immich_alone(lanes) -> None:
    item = lanes.rig.publish()
    lanes.move(item)
    lanes.settle()

    lanes.move(item, lane={"id": "rework"})

    assert lanes.settle() == ["idle"]
    assert len(lanes.fake.uploads) == 1 and len(lanes.fake.assets) == 1


def test_without_the_pcs_lists_nothing_is_held(tmp_path, clock) -> None:
    lanes = Lanes(tmp_path, clock)
    try:
        lanes.move(lanes.rig.publish(), lane={"id": "rework"})
        assert lanes.settle() == ["done", "idle"]
    finally:
        lanes.close()


def test_a_clip_in_a_lane_for_images_only_follows_the_default_lane(lanes) -> None:
    lanes.move(lanes.rig.publish("clip", kind="video"), lane={"id": "rework"})

    assert lanes.settle() == ["done", "idle"]


def test_new_lists_release_or_hold_what_is_still_owed(lanes) -> None:
    held = lanes.rig.publish("held")
    lanes.move(held, lane={"id": "rework"})
    owed = lanes.rig.publish("owed")
    lanes.move(owed, lane={"id": "clip"})
    lanes.rig.decide(lanes.rig.publish("deleted"), "delete")
    swapped = [
        {**entry, "upload": {"rework": "now", "clip": "on_leave"}.get(entry["id"], "now")}
        for entry in LISTS["lanes"]
    ]

    lanes.lists({**LISTS, "lanes": swapped}, revision="2")

    assert lanes.settle() == ["done", "idle"]
    [sent] = lanes.fake.uploads
    assert sent["assetData.filename"] == f"{RUN}_{held['sha256'][:8]}.png"


# --- the retention pin ----------------------------------------------------------------------------------------------


def kept_in(lanes, name: str, lane_id: str = "clip") -> dict:
    """An item kept into ``lane_id``, uploaded and answered by the PC: due for purging 14 days on."""

    item = lanes.rig.publish(name)
    record_id = lanes.move(item, lane={"id": lane_id})
    lanes.answered(record_id)
    lanes.settle()
    return item


def test_an_item_in_a_lane_is_not_purged_and_its_clock_restarts_after_it_leaves(lanes) -> None:
    pinned = kept_in(lanes, "pinned")
    kept_in(lanes, "free")
    lanes.lanes({"clip": [(pinned, "waiting")]})
    lanes.clock.advance(days=15)

    assert lanes.rig.gateway.retention()["items_purged"] == 1  # "free" only

    lanes.lanes({"clip": [(pinned, "done")]})  # its clip was decided: it left the lane
    lanes.clock.advance(days=13)
    assert lanes.rig.gateway.retention()["items_purged"] == 0
    lanes.clock.advance(days=1, hours=1)
    assert lanes.rig.gateway.retention()["items_purged"] == 1


def test_the_done_lane_and_stale_pages_pin_nothing(lanes) -> None:
    in_done = kept_in(lanes, "in_done", "done")
    stale = kept_in(lanes, "stale")
    lanes.lanes({"done": [(in_done, "waiting")], "clip": []})
    page = {"lane": "clip", "page": 2, "items": [lane_item(stale)]}
    assert put(lanes.rig, section(lanes.rig, "lanes/clip/2", page)).status_code == 200
    lanes.clock.advance(days=15)

    assert lanes.rig.gateway.retention()["items_purged"] == 2


def test_a_later_page_up_to_the_overviews_count_pins(lanes) -> None:
    paged = kept_in(lanes, "paged")
    lanes.lanes({"clip": []}, pages=2)
    page = {"lane": "clip", "page": 2, "items": [lane_item(paged)]}
    assert put(lanes.rig, section(lanes.rig, "lanes/clip/2", page)).status_code == 200
    lanes.clock.advance(days=15)

    assert lanes.rig.gateway.retention()["items_purged"] == 0


def test_an_item_decided_on_the_desktop_and_in_a_lane_outlives_the_undecided_purge(lanes) -> None:
    item = lanes.rig.publish("desk")
    lanes.lanes({"inbox": [(item, "waiting")]})
    lanes.clock.advance(days=31)

    assert lanes.rig.gateway.retention()["items_purged"] == 0

    lanes.lanes({"inbox": []})
    lanes.clock.advance(days=29)
    assert lanes.rig.gateway.retention()["items_purged"] == 0
    lanes.clock.advance(days=2)
    assert lanes.rig.gateway.retention()["items_purged"] == 1
