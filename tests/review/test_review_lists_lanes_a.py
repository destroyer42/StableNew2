"""REVIEW-LANES (LANES-A): the lists, the owner's overlay and what a decision means against them."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from src.review import review_lists
from src.review.review_lists import (
    LaneRequest,
    album_id,
    apply_overlay,
    default_lists,
    load_review_lists,
    new_custom_id,
    read_overlay,
    write_overlay,
)

SCHEMA = json.loads(
    (
        Path(__file__).resolve().parents[2]
        / "docs"
        / "schemas"
        / "stablenew.review-gateway-sync.v1.json"
    ).read_text(encoding="utf-8")
)
OVERLAY = {
    "reasons": {
        "hands": {"label": "Bad hands", "order": 1},
        "ugly": {"retired": True},
        "duplicate": {"hidden": True},
        "c_extra_leg": {
            "label": "Extra leg",
            "verdict": "delete",
            "media": ["image"],
            "rescue": {"lane": "rework", "action": "desk"},
        },
    },
    "lanes": {
        "rework": {"upload": "now"},
        "harvest": {"retired": True},
        "c_print": {"label": "Print", "media": ["image"], "actions": ["desk"]},
        "done": {"label": "Not editable", "hidden": True},
    },
    "default_lane": {"image": "inbox"},
    "albums": ["Portraits 2026", "Portraits 2026", "bad/name"],
}


def _valid(body: dict) -> None:
    Draft202012Validator(
        {"$defs": SCHEMA["$defs"], "$ref": "#/$defs/section_body_review_lists"}
    ).validate(body)


def test_the_default_lists_are_the_designs_and_fit_the_section():
    lists = default_lists()
    body, truncated = lists.body()

    _valid(body)
    assert truncated is False
    assert body["default_lane"] == {"image": "gallery", "clip": "gallery"}  # owner decision D1
    assert lists.lane("rework").upload == "on_leave"  # D2
    assert lists.lane("again").upload == "on_leave"  # CLIP-REVIEW OD-C4
    assert lists.lane("again").media == ("clip",) and lists.lane("again").actions == ("rerun_clip",)
    held = ("rework", "again")
    assert [lane.upload for lane in lists.lanes if lane.id not in held] == ["now"] * 8
    assert lists.reason("hands").rescue.action == "fix_hands"
    assert lists.reason("eyes").rescue.action == "fix_face"
    assert lists.reason("wrong_length").rescue.lane == "continue"
    assert lists.reason("prompt").media == ("image", "clip")
    assert len({entry.id for entry in lists.reasons}) == len(lists.reasons)
    for entry in lists.reasons:
        assert re.fullmatch(r"[a-z][a-z0-9_]{1,31}", entry.id), entry.id


def test_the_overlay_round_trips_and_changes_only_what_it_names(tmp_path):
    path = tmp_path / "review_lists.json"
    write_overlay(path, OVERLAY)

    assert read_overlay(path) == {"version": 1, **OVERLAY}
    lists = load_review_lists(path)
    body, _truncated = lists.body()

    _valid(body)
    assert lists.reason("hands").label == "Bad hands" and lists.reason("hands").order == 1
    assert lists.reason("hands").rescue.action == "fix_hands"
    assert lists.reason("ugly").retired and lists.reason("duplicate").hidden
    assert lists.reason("c_extra_leg").rescue.lane == "rework"
    assert lists.lane("rework").upload == "now" and lists.lane("harvest").retired
    assert lists.lane("done").label == "Finished" and not lists.lane("done").hidden
    assert lists.lane("c_print").actions == ("desk",)
    assert body["default_lane"] == {"image": "inbox", "clip": "gallery"}
    assert body["albums"] == [{"id": album_id("Portraits 2026"), "label": "Portraits 2026"}]
    assert body["reasons"][0]["id"] == "hands"


@pytest.mark.parametrize("text", ["{", "[1]", '{"reasons": 3, "lanes": [], "albums": "x"}'])
def test_a_damaged_overlay_leaves_the_defaults(tmp_path, text):
    path = tmp_path / "review_lists.json"
    path.write_text(text, encoding="utf-8")

    assert load_review_lists(path) == default_lists()


def test_a_wrong_overlay_member_is_skipped():
    lists = apply_overlay(
        default_lists(),
        {
            "reasons": {
                "hands": {"label": "a/b", "order": -1, "retired": "yes"},
                "not_custom": {"label": "X", "verdict": "delete", "media": ["image"]},
                "c_no_media": {"label": "X", "verdict": "delete"},
            },
            "default_lane": {"image": "Not An Id"},
        },
    )

    assert lists == default_lists()


def test_a_custom_id_is_never_one_already_used():
    assert new_custom_id("Extra leg!", set()) == "c_extra_leg"
    assert new_custom_id("Extra leg", {"c_extra_leg"}) == "c_extra_leg_2"
    assert new_custom_id("…", set()) == "c_entry"


def test_more_entries_than_the_section_holds_drop_the_retired_ones_first():
    many = {
        f"c_{n:03d}": {"label": f"R{n}", "verdict": "delete", "media": ["image"], "retired": n < 20}
        for n in range(50)
    }
    body, truncated = apply_overlay(default_lists(), {"reasons": many}).body()

    _valid(body)
    assert truncated and len(body["reasons"]) == review_lists.MAX_REASONS
    assert {entry["id"] for entry in body["reasons"]} >= {f"c_{n:03d}" for n in range(20, 50)}


def test_unknown_retired_and_misplaced_ids_are_dropped_never_refused():
    lists = apply_overlay(default_lists(), OVERLAY)

    image = lists.choose(
        verdict="delete",
        media="image",
        reasons=("hands", "ugly", "nonsense", "jitter", "great_face", "duplicate"),
    )
    clip = lists.choose(verdict="delete", media="clip", reasons=("jitter", "hands", "anatomy"))

    assert image.reasons == ("hands", "duplicate")  # hidden is still understood
    assert image.reasons_dropped == ("ugly", "nonsense", "jitter", "great_face")
    assert image.lane is None
    assert clip.reasons == ("jitter", "anatomy") and clip.reasons_dropped == ("hands",)


def test_a_rescued_keep_holds_its_delete_reasons():
    found = default_lists().choose(
        verdict="keep",
        media="image",
        reasons=("hands", "face"),
        lane=LaneRequest("rework", "fix_both"),
    )

    assert found.reasons == ("hands", "face")
    assert found.lane == {"id": "rework", "action": "fix_both", "album": None}


@pytest.mark.parametrize(
    "media, asked, lane, dropped",
    [
        ("image", None, "gallery", ""),
        ("image", LaneRequest("inbox"), "inbox", ""),
        ("image", LaneRequest("nowhere"), "gallery", "nowhere"),
        ("image", LaneRequest("storyboard"), "gallery", "storyboard"),  # a clip lane
        ("clip", LaneRequest("rework"), "gallery", "rework"),
        ("clip", LaneRequest("done"), "done", ""),
    ],
)
def test_an_unknown_or_wrong_lane_becomes_the_default(media, asked, lane, dropped):
    found = default_lists().choose(verdict="keep", media=media, lane=asked)

    assert found.lane["id"] == lane and found.lane_dropped == dropped


def test_a_retired_default_lane_falls_back_to_gallery():
    lists = apply_overlay(
        default_lists(),
        {"default_lane": {"image": "inbox"}, "lanes": {"inbox": {"retired": True}}},
    )

    assert lists.default_lane_for("image") == "gallery"


def test_actions_and_albums_are_kept_only_where_the_lane_offers_them():
    lists = apply_overlay(default_lists(), {"albums": ["Portraits"]})
    listed = album_id("Portraits")

    def keep(**lane):
        return lists.choose(verdict="keep", media="image", lane=LaneRequest(**lane))

    assert keep(id="rework", action="make_video").lane["action"] is None
    assert keep(id="gallery", album_id=listed).lane["album"] == {"id": listed, "name": "Portraits"}
    assert keep(id="gallery", album_name="  New one ").lane["album"] == {"name": "New one"}
    unknown = keep(id="gallery", album_id="0" * 16)
    assert unknown.lane["album"] is None and unknown.album_dropped == "0" * 16
    assert keep(id="inbox", album_id=listed).album_dropped == listed


@pytest.mark.parametrize(
    "tags, verdict, reasons, lane",
    [
        (("face", "hands", "anatomy"), "delete", ("face", "hands", "anatomy"), None),
        (("artifact", "prompt_miss"), "delete", ("artifacts", "prompt"), None),
        (("needs_fix", "hands"), "keep", ("hands",), "rework"),
        ((), "keep", (), "gallery"),
    ],
)
def test_an_older_phones_tags_are_mapped(tags, verdict, reasons, lane):
    found = default_lists().choose(verdict=verdict, media="image", tags=tags)

    assert found.reasons == reasons
    assert (found.lane or {}).get("id") == lane


def test_tags_are_ignored_when_the_new_members_say_otherwise():
    found = default_lists().choose(
        verdict="keep", media="image", tags=("needs_fix",), lane=LaneRequest("inbox")
    )

    assert found.lane["id"] == "inbox" and found.reasons == ()


def test_a_note_is_one_line_of_plain_text():
    found = default_lists().choose(
        verdict="delete", media="image", note="  extra\nfinger\x00 \t on the left " + "x" * 300
    )

    assert found.note.startswith("extra finger on the left x")
    assert len(found.note) <= 200 and "\n" not in found.note and "\x00" not in found.note


def test_lists_are_immutable_values():
    assert replace(default_lists(), albums=()) == default_lists()
