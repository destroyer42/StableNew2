"""Rate clip... in the PC Review tab writes the row the phone's Keep writes (temporary folders, synthetic files)."""

# ruff: noqa: F811

from __future__ import annotations

from pathlib import Path

import pytest

from src.gui.view_contracts.review_workspace_contract import item_key
from src.gui.views.review_clip_rating_v2 import RATE_CLIP_TEXT
from src.gui.views.review_tab_frame_v2 import ReviewTabFrame
from src.learning.learning_record import LearningRecordWriter
from src.review import clip_desk_rating as desk
from src.review.clip_review import parse_clip_review, read_clip_reviews, save_clip_review
from src.review.review_evidence import file_sha256
from tests.gui_v2.edit_work_helpers import use_manual_registry
from tests.gui_v2.test_review_clips_gui import _open_mixed, _state


def _file(tmp_path: Path) -> Path:
    path = tmp_path / "walk.mp4"
    path.write_bytes(b"clip bytes")
    return path


def _only(records: Path):
    (row,) = read_clip_reviews(records).values()
    return row


def test_a_rating_is_read_back_changed_and_not_written_twice(tmp_path) -> None:
    path, writer = _file(tmp_path), LearningRecordWriter(tmp_path / "records.jsonl")
    clip = desk.read_clip_to_rate(path, writer.records_path, None)
    assert clip.answers == {} and not clip.has_source

    assert desk.save_clip_rating(writer, clip, {"motion": "bad", "action": "partly"}, None)
    again = desk.read_clip_to_rate(path, writer.records_path, None)
    assert again.answers == {"motion": "bad", "action": "partly"}
    assert not desk.save_clip_rating(writer, again, again.answers, None)

    assert desk.save_clip_rating(writer, again, {"motion": "good", "action": ""}, None)
    row = _only(writer.records_path)
    assert dict(row.categories) == {"motion": "good"} and row.revision == 2


def test_a_desk_rating_keeps_the_group_the_phone_gave_the_clip(tmp_path) -> None:
    path, writer = _file(tmp_path), LearningRecordWriter(tmp_path / "records.jsonl")
    phone = {"v": 1, "motion": "good", "group": "0123456789abcdef", "best": True, "group_size": 3}
    save_clip_review(
        writer,
        parse_clip_review(phone),
        job_id="job-1",
        artifact_sha256=str(file_sha256(path)),
        decision_record_id="phone-1",
    )
    clip = desk.read_clip_to_rate(path, writer.records_path, None)
    assert desk.save_clip_rating(writer, clip, {"motion": "bad"}, None)

    row = _only(writer.records_path)
    assert (row.group, row.best, row.group_size) == ("0123456789abcdef", True, 3)
    assert row.job_id == "job-1" and dict(row.categories) == {"motion": "bad"}


def test_nothing_is_written_without_an_answer_or_for_a_changed_clip(tmp_path) -> None:
    path, writer = _file(tmp_path), LearningRecordWriter(tmp_path / "records.jsonl")
    clip = desk.read_clip_to_rate(path, writer.records_path, None)
    with pytest.raises(desk.ClipRatingError):
        desk.save_clip_rating(writer, clip, {"motion": ""}, None)
    path.write_bytes(b"other bytes")
    with pytest.raises(desk.ClipRatingError, match="changed"):
        desk.save_clip_rating(writer, clip, {"motion": "good"}, None)
    path.unlink()
    with pytest.raises(desk.ClipRatingError, match="gone"):
        desk.save_clip_rating(writer, clip, {"motion": "good"}, None)
    assert read_clip_reviews(writer.records_path) == {}


def test_a_rating_can_be_taken_away_and_the_group_stays(tmp_path) -> None:
    path, writer = _file(tmp_path), LearningRecordWriter(tmp_path / "records.jsonl")
    clip = desk.read_clip_to_rate(path, writer.records_path, None)
    assert desk.save_clip_rating(writer, clip, {"motion": "bad"}, None)
    assert desk.save_clip_rating(writer, clip, {"motion": ""}, None)
    assert dict(_only(writer.records_path).categories) == {}
    assert desk.read_clip_to_rate(path, writer.records_path, None).answers == {}
    with pytest.raises(desk.ClipRatingError):  # there is none any more
        desk.save_clip_rating(writer, clip, {}, None)

    save_clip_review(
        writer,
        parse_clip_review({"v": 1, "motion": "good", "group": "0123456789abcdef", "best": True}),
        job_id="job-1",
        artifact_sha256=str(file_sha256(path)),
        decision_record_id="phone-1",
    )
    assert desk.save_clip_rating(writer, clip, {}, None)
    row = _only(writer.records_path)
    assert (dict(row.categories), row.group, row.best) == ({}, "0123456789abcdef", True)


@pytest.mark.gui
def test_the_rating_button_opens_the_clip_questions_and_saves_them(tk_root, tmp_path, monkeypatch):
    tab = ReviewTabFrame(tk_root)
    try:
        image, clips, writer = _open_mixed(tab, tmp_path)
        assert str(tab.save_rating_button.cget("text")) == "Save rating"
        picture_tip = tab.save_rating_button.tooltip.text

        tab._select_key(item_key(clips[0]))
        assert str(tab.save_rating_button.cget("text")) == RATE_CLIP_TEXT
        assert _state(tab, "save_rating_button") == "normal"

        registry = use_manual_registry(monkeypatch)
        tab.save_rating_button.invoke()
        window = tab._rate_clip_window
        assert (
            str(window.save_button.cget("state")) == "disabled"
        )  # the clip is read off the Tk thread
        registry.run_all()
        assert str(window.remove_button.cget("state")) == "disabled"  # it has no rating yet
        assert not window._rows["identity"][0].grid_info()  # no picture is known to have started it
        window.answers["motion"].set("good")
        window.save()
        assert read_clip_reviews(writer.records_path) == {}
        registry.run_all()
        assert window.status_var.get() == "Saved."
        assert dict(_only(writer.records_path).categories) == {"motion": "good"}
        assert str(window.remove_button.cget("state")) == "normal"
        window.remove_button.invoke()
        registry.run_all()
        assert dict(_only(writer.records_path).categories) == {}
        assert str(window.remove_button.cget("state")) == "disabled"
        window.destroy()

        tab._select_key(item_key(image))
        assert str(tab.save_rating_button.cget("text")) == "Save rating"
        assert tab.save_rating_button.tooltip.text == picture_tip
    finally:
        tab.destroy()
