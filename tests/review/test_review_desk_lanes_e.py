"""REVIEW-LANES (LANES-E): desktop decisions carry reasons and lanes, and the lane index follows them."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from PIL import Image

from src.learning.learning_record import LearningRecordWriter
from src.review import review_lanes
from src.review.archive import archive_file
from src.review.review_desk_deleted import restore_deleted, save_deleted_reasons
from src.review.review_desk_lanes import (
    decision_metadata,
    delete_metadata,
    keep_metadata,
    listed_lanes,
    offered_lanes,
    offered_reasons,
    read_desk_lanes,
    save_lane_move,
    usage_counts,
)
from src.review.review_evidence import file_sha256, save_disposition
from src.review.review_lists import CLIP, DELETE, IMAGE, KEEP, default_lists


def _png(path: Path, color: int = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), (color, 20, 40)).save(path)
    return path


def _rows(writer: LearningRecordWriter) -> list[dict]:
    return [json.loads(line) for line in writer.records_path.read_text().splitlines() if line]


def _decide(writer, path, disposition, metadata=None):
    return save_disposition(
        writer,
        image_path=path,
        disposition=disposition,
        artifact_sha256=file_sha256(path),
        metadata=metadata,
    )


def test_a_keep_names_the_chosen_lane_or_the_default_one():
    lists = default_lists()

    assert keep_metadata(lists, "a.png") == {
        "review_lane": {"id": "gallery", "action": None, "album": None}
    }
    assert keep_metadata(lists, "a.png", lane_id="rework", action="fix_hands")["review_lane"] == {
        "id": "rework",
        "action": "fix_hands",
        "album": None,
    }
    wrong = keep_metadata(lists, "a.png", lane_id="storyboard")  # a clip lane for an image
    assert wrong["review_lane"]["id"] == "gallery" and wrong["review_lane_dropped"] == "storyboard"
    assert keep_metadata(lists, "a.mp4", lane_id="storyboard")["review_lane"]["id"] == "storyboard"


def test_delete_reasons_drop_what_does_not_fit_and_never_refuse():
    lists = default_lists()

    found = delete_metadata(
        lists, "a.png", reasons=["hands", "jitter", "nope"], note=" two\nthumbs "
    )
    assert found == {
        "review_reasons": ["hands"],
        "review_reason_note": "two thumbs",
        "review_reasons_dropped": ["jitter", "nope"],
    }
    assert "review_lane" not in decision_metadata(lists, verdict=DELETE, media=IMAGE)


def test_the_offered_lists_follow_media_hidden_and_retired():
    lists = default_lists()
    image_lanes = [lane.id for lane in offered_lanes(lists, IMAGE)]
    assert image_lanes == ["rework", "clip", "rate", "gallery", "inbox"]
    assert "storyboard" in [lane.id for lane in offered_lanes(lists, CLIP)]
    assert "done" not in [lane.id for lane in listed_lanes(lists)]
    for found in (offered_lanes(lists, IMAGE), offered_lanes(lists, CLIP), listed_lanes(lists)):
        assert "deleted" not in [lane.id for lane in found]  # DELETE-OWN-LANE: never a move target
    assert [r.id for r in offered_reasons(lists, verdict=KEEP, media=CLIP)] == [
        "smooth_motion",
        "identity_kept",
        "good_camera",
    ]
    assert "jitter" not in [r.id for r in offered_reasons(lists, verdict=DELETE, media=IMAGE)]


def test_save_disposition_brings_the_lane_index_up_to_the_evidence(tmp_path):
    writer = LearningRecordWriter(tmp_path / "evidence.jsonl")
    lists = default_lists()
    kept = _png(tmp_path / "out" / "kept.png", 1)
    fixed = _png(tmp_path / "out" / "fix.png", 2)
    gone = _png(tmp_path / "out" / "gone.png", 3)

    _decide(writer, kept, "retain", keep_metadata(lists, kept))
    _decide(
        writer, fixed, "retain", keep_metadata(lists, fixed, lane_id="rework", action="fix_hands")
    )
    _decide(writer, gone, "discard", delete_metadata(lists, gone, reasons=["face"]))

    index = review_lanes.LaneIndex(review_lanes.default_index_path())
    try:
        entries = {
            entry.image_path: entry for entry in index.entries()
        }  # no catch-up: already done
    finally:
        index.close()
    assert set(entries) == {str(kept), str(fixed)}
    assert (entries[str(fixed)].lane, entries[str(fixed)].action) == ("rework", "fix_hands")
    assert entries[str(kept)].source == "desktop"
    rows = _rows(writer)
    assert rows[1]["metadata"]["review_lane"] == {
        "id": "rework",
        "action": "fix_hands",
        "album": None,
    }
    assert rows[2]["metadata"]["review_reasons"] == ["face"]


def test_a_move_and_mark_done_are_new_decisions_and_finished_items_are_listed(tmp_path):
    writer = LearningRecordWriter(tmp_path / "evidence.jsonl")
    lists = default_lists()
    path = _png(tmp_path / "out" / "a.png")
    _decide(writer, path, "retain", keep_metadata(lists, path, lane_id="inbox"))

    lanes = read_desk_lanes(writer.records_path)
    assert lanes.count("inbox") == 1 and lanes.count("rework") == 0
    item = lanes.items("inbox")[0]
    assert (item.name, item.state) == ("a.png", "waiting")

    save_lane_move(writer, item, lists, lane_id="rework", action="desk")
    lanes = read_desk_lanes(writer.records_path)
    assert lanes.count("inbox") == 0 and lanes.items("rework")[0].entry.action == "desk"

    save_lane_move(writer, lanes.items("rework")[0], lists, lane_id="done")
    lanes = read_desk_lanes(writer.records_path)
    assert lanes.count("rework") == 0
    assert [found.name for found in lanes.items("done")] == ["a.png"]
    later = read_desk_lanes(writer.records_path, now=datetime.now(UTC) + timedelta(days=8))
    assert later.items("done") == ()  # finished items are listed for 7 days
    assert [row["metadata"]["review_disposition"] for row in _rows(writer)] == ["retain"] * 3


def test_a_desktop_rework_is_shown_in_the_rework_lane_on_the_desk(tmp_path):
    writer = LearningRecordWriter(tmp_path / "evidence.jsonl")
    path = _png(tmp_path / "out" / "w.png")
    _decide(writer, path, "rework")

    entry = read_desk_lanes(writer.records_path).items("rework")[0].entry
    assert (entry.lane, entry.action) == ("rework", "desk")
    assert _rows(writer)[0]["metadata"]["review_disposition"] == "rework"  # history stays rework


def test_used_by_counts_only_current_decisions(tmp_path):
    writer = LearningRecordWriter(tmp_path / "evidence.jsonl")
    lists = default_lists()
    first = _png(tmp_path / "out" / "1.png", 1)
    second = _png(tmp_path / "out" / "2.png", 2)
    _decide(writer, first, "discard", delete_metadata(lists, first, reasons=["hands"]))
    _decide(writer, first, "retain", keep_metadata(lists, first, lane_id="rework"))
    _decide(writer, second, "discard", delete_metadata(lists, second, reasons=["hands", "face"]))

    reasons, lanes = usage_counts(writer.records_path)
    assert reasons == {"hands": 1, "face": 1}
    assert lanes == {"rework": 1}
    assert usage_counts(tmp_path / "missing.jsonl") == ({}, {})


def test_deleted_pictures_are_in_the_deleted_lane_and_in_no_other(tmp_path):
    writer = LearningRecordWriter(tmp_path / "evidence.jsonl")
    path = _png(tmp_path / "out" / "d.png")
    _decide(writer, path, "retain", keep_metadata(default_lists(), path, lane_id="rework"))
    _decide(writer, path, "discard", delete_metadata(default_lists(), path, reasons=["hands"]))

    # Not in the archive (yet, or no longer): there is nothing to restore, so it is not listed.
    lanes = read_desk_lanes(writer.records_path, output_root=tmp_path / "out")
    assert lanes.finished == () and not any(lanes.lanes.values())

    assert archive_file(path, output_root=tmp_path / "out", active_inputs=None).moved
    lanes = read_desk_lanes(writer.records_path, output_root=tmp_path / "out")
    assert [item.path for item in lanes.items("deleted")] == [path]
    assert lanes.finished == ()
    assert [name for name, items in lanes.lanes.items() if items] == ["deleted"]
    # Without the output root the archive is not looked at.
    assert not any(read_desk_lanes(writer.records_path).lanes.values())


def _deleted(tmp_path, count=1):
    """``count`` discarded and archived images, as the Deleted lane reads them."""

    writer, root = LearningRecordWriter(tmp_path / "evidence.jsonl"), tmp_path / "out"
    for number in range(count):
        path = _png(root / f"d{number}.png", number)
        _decide(writer, path, "discard", {})
        assert archive_file(path, output_root=root, active_inputs=None).moved
    return writer, root, read_desk_lanes(writer.records_path, output_root=root).items("deleted")


def test_reasons_for_several_deleted_items_keep_each_note_unless_one_was_typed(tmp_path):
    writer, root, items = _deleted(tmp_path, 2)
    lists = default_lists()
    save_deleted_reasons(writer, items[:1], lists, reasons=["other"], note="mine", output_root=root)

    for _again in range(2):
        assert save_deleted_reasons(
            writer, items, lists, reasons=["face"], note=None, output_root=root
        ) == (2, [])
        assert len(_rows(writer)) == 5  # the second time they say so already

    found = read_desk_lanes(writer.records_path, output_root=root).items("deleted")
    notes = {item.entry.digest: item.entry.note for item in found}
    assert notes == {items[0].entry.digest: "mine", items[1].entry.digest: ""}
    assert {item.entry.reasons for item in found} == {("face",)}


def test_an_item_decided_differently_meanwhile_is_left_alone(tmp_path):
    writer, root, items = _deleted(tmp_path)
    lists = default_lists()
    assert restore_deleted(writer, items, lists, output_root=root) == (1, [])
    rows = _rows(writer)

    for count, problems in (
        save_deleted_reasons(writer, items, lists, reasons=["face"], note=None, output_root=root),
        restore_deleted(writer, items, lists, output_root=root),
    ):
        assert count == 0 and "no longer deleted" in problems[0]
    assert _rows(writer) == rows and items[0].path.exists()


def test_a_restore_onto_another_file_is_refused_and_the_item_stays_deleted(tmp_path):
    writer, root, items = _deleted(tmp_path)
    _png(items[0].path, 99)
    before = items[0].path.read_bytes()

    count, problems = restore_deleted(writer, items, default_lists(), output_root=root)

    assert count == 0 and "not restored" in problems[0]
    assert items[0].path.read_bytes() == before
    assert read_desk_lanes(writer.records_path, output_root=root).count("deleted") == 1
