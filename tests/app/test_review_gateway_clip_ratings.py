"""CLIP-REVIEW (CR-1): the PC checks ``decision.clip_review`` and records it beside the disposition (hermetic).

The sync environment publishes pictures; a clip is stood in for by marking a video file as a published item.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.app.review_gateway_apply import ApplyDeferred, RecordApplier
from src.app.review_gateway_lanes import LaneSections, LedgerLaneFacts, lane_section_sources
from src.app.review_gateway_protocol import ProtocolError, parse_record
from src.learning.learning_record import LearningRecordWriter
from src.review.clip_review import (
    RECORD_KIND,
    parse_clip_review,
    read_clip_reviews,
    save_clip_review,
)
from src.review.review_evidence import REVIEW_REASONS
from src.review.review_lists import default_lists
from tests.app.test_review_gateway_sync import Env
from tests.helpers.review_gateway_fakes import validate_def

GROUP = "0123456789abcdef"
CLIP_ID = "clip-library-0001"
ENGINE = ("video_workflow / comfy", "wan22_a14b")
RATINGS = {"v": 1, "motion": "good", "action": "partly", "prompt": "bad", "identity": "good"}


class Clips(Env):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        self.publish_all()
        self.pair()
        self.job = "job-clip-1"
        self.video_of_job = lambda job_id: ENGINE
        self.applier.lanes.close()
        self.applier = RecordApplier(
            self.ledger,
            self.root,
            self.records,
            active_inputs=set,
            job_of_clip=lambda _path: self.job,
            video_of_job=lambda job_id: self.video_of_job(job_id),
        )
        self.clip = self.large.parent / "clip.mp4"
        self.clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"clip" * 256)
        self.sha = hashlib.sha256(self.clip.read_bytes()).hexdigest()
        self.ledger.mark_published(
            CLIP_ID,
            "v",
            self.clip.relative_to(self.root).as_posix(),
            self.sha,
            "video",
            "published",
            "2026-11-30T10:00:00Z",
        )

    def send(self, verdict: str, **members):
        record = self.gateway.decide(CLIP_ID, self.sha, verdict, **members)
        return record, self.applier.handle(record)

    def rows(self, kind: str | None = None) -> list[dict]:
        if not self.records.exists():
            return []
        lines = self.records.read_text(encoding="utf-8").splitlines()
        rows = [json.loads(line) for line in lines if line.strip()]
        return [row for row in rows if kind in (None, row["metadata"]["record_kind"])]

    def ratings(self) -> list[dict]:
        return [row["metadata"]["clip_review"] for row in self.rows(RECORD_KIND)]

    def dispositions(self) -> list[dict]:
        return [row["metadata"] for row in self.rows("review_disposition")]

    def current(self):
        [found] = read_clip_reviews(self.records).values()
        return found

    def close(self) -> None:
        self.applier.lanes.close()
        super().close()


@pytest.fixture
def clips(tmp_path):
    environment = Clips(tmp_path)
    yield environment
    environment.close()


def test_a_rated_keep_writes_one_disposition_and_one_rating_row(clips):
    record, applied = clips.send("keep", clip_review=RATINGS)

    assert applied.outcome == "applied"
    assert [row["metadata"]["record_kind"] for row in clips.rows()] == [
        "review_disposition",
        RECORD_KIND,
    ]
    assert clips.ratings() == [
        {
            "job_id": "job-clip-1",
            "artifact_sha256": clips.sha,
            "engine": ENGINE[0],
            "workflow_id": ENGINE[1],
            "categories": {
                "motion": "good",
                "action": "partially_achieved",
                "prompt": "bad",
                "identity": "good",
            },
            "blind": False,
            "decision_record_id": record["record_id"],
            "revision": 1,
            "rated_at": "2026-11-25T21:31:00+00:00",
        }
    ]
    # Isolated from image Learning: nothing an image reader keys on is on the rating row.
    assert set(clips.rows(RECORD_KIND)[0]["metadata"]) == {"record_kind", "clip_review"}
    assert set(read_clip_reviews(clips.records)) == {("job-clip-1", clips.sha)}


def test_group_best_and_group_size_are_kept(clips):
    clips.send("keep", clip_review={"v": 1, "group": GROUP, "best": True, "group_size": 3})

    [rating] = clips.ratings()
    assert (rating["group"], rating["best"], rating["group_size"]) == (GROUP, True, 3)
    assert rating["categories"] == {}
    assert (clips.current().group, clips.current().best, clips.current().group_size) == (
        GROUP,
        True,
        3,
    )


def test_two_phones_each_deciding_a_best_leave_one_best_on_the_pc(clips):
    """CR-3: the phone enforces one Best for itself; the PC enforces it across phones when it applies the records."""

    second_id, second_job = "clip-library-0002", "job-clip-2"
    second = clips.clip.with_name("clip2.mp4")
    second.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"other" * 256)
    second_sha = hashlib.sha256(second.read_bytes()).hexdigest()
    clips.ledger.mark_published(
        second_id,
        "v",
        second.relative_to(clips.root).as_posix(),
        second_sha,
        "video",
        "published",
        "2026-11-30T10:00:00Z",
    )
    best = {"v": 1, "group": GROUP, "best": True, "group_size": 2, "motion": "good"}

    first_record = clips.gateway.decide(CLIP_ID, clips.sha, "keep", clip_review=best)
    second_record = clips.gateway.decide(second_id, second_sha, "keep", clip_review=best)
    assert clips.applier.handle(first_record).outcome == "applied"
    clips.job = second_job
    assert clips.applier.handle(second_record).outcome == "applied"

    current = read_clip_reviews(clips.records)
    assert {key: row.best for key, row in current.items()} == {
        ("job-clip-1", clips.sha): False,
        (second_job, second_sha): True,
    }
    # Both keeps stand as decided; only the Best mark moved, and it says why.
    assert len(clips.dispositions()) == 2
    moved = [row for row in clips.ratings() if row.get("best_cleared_by")]
    assert [(row["job_id"], row["best"]) for row in moved] == [("job-clip-1", False)]
    assert moved[0]["best_cleared_by"] == {"artifact_sha256": second_sha, "job_id": second_job}
    assert moved[0]["categories"] == {"motion": "good"} and moved[0]["revision"] == 2


def test_unset_stays_unset(clips):
    clips.send("keep", clip_review={"v": 1, "motion": "bad"})

    [rating] = clips.ratings()
    assert rating["categories"] == {"motion": "bad"}
    assert not {"group", "best", "group_size"} & set(rating)
    found = clips.current()
    assert (found.group, found.best, found.group_size) == ("", None, None)


def test_a_review_with_nothing_set_writes_no_rating_row(clips):
    _record, applied = clips.send("keep", clip_review={"v": 1})

    assert applied.outcome == "applied"
    assert len(clips.dispositions()) == 1 and clips.ratings() == []


def test_a_decision_without_ratings_is_as_before(clips):
    """An older phone or gateway sends no ``clip_review``: only the disposition row, with no new member."""

    clips.send("delete", reasons=["jitter"])

    assert [row["metadata"]["record_kind"] for row in clips.rows()] == ["review_disposition"]
    assert clips.dispositions()[0][REVIEW_REASONS] == ["jitter"]
    assert "clip_review" not in clips.rows()[0]["metadata"]


def test_ratings_sent_for_a_picture_are_not_recorded(clips):
    library_id, sha = clips.item(clips.large)
    record = clips.gateway.decide(library_id, sha, "delete", clip_review=RATINGS)

    assert clips.applier.handle(record).outcome == "applied"
    assert clips.ratings() == []
    assert REVIEW_REASONS not in clips.dispositions()[0]


def test_replaying_a_record_writes_nothing(clips):
    record, first = clips.send("keep", clip_review=RATINGS)
    written = clips.records.read_bytes()

    again = clips.applier.handle(record)
    same_request = clips.gateway.decide(
        CLIP_ID, clips.sha, "keep", clip_review=RATINGS, key=record["idempotency_key"]
    )

    assert again == first
    assert clips.applier.handle(same_request).outcome == "duplicate"
    assert clips.records.read_bytes() == written


@pytest.mark.parametrize(
    "review",
    [
        {"v": 2, "motion": "good"},
        {"v": True, "motion": "good"},
        {"motion": "good"},
        {"v": 1, "motion": "great"},
        {"v": 1, "motion": None},
        {"v": 1, "motion": ["good"]},
        {"v": 1, "action": "good"},
        {"v": 1, "action": "achieved"},
        {"v": 1, "prompt": "yes"},
        {"v": 1, "identity": ""},
        {"v": 1, "sharpness": "good"},
        {"v": 1, "group": "0123"},
        {"v": 1, "group": GROUP.upper()},
        {"v": 1, "best": "yes"},
        {"v": 1, "group_size": 0},
        {"v": 1, "group_size": 7},
        {"v": 1, "group_size": True},
        "good",
        None,
    ],
)
def test_unknown_values_are_refused(clips, review):
    record, applied = clips.send("keep", clip_review=review)

    assert (applied.outcome, applied.reason) == ("refused", "invalid_record")
    assert clips.rows() == []
    with pytest.raises(ProtocolError):
        parse_record(record)


@pytest.mark.parametrize(
    "ratings, expected",
    [
        ({"motion": "bad"}, ["bad_motion"]),
        ({"prompt": "bad"}, ["prompt"]),
        ({"identity": "bad"}, ["identity_drift"]),
        (
            {"motion": "bad", "action": "no", "prompt": "bad", "identity": "bad"},
            ["bad_motion", "prompt", "identity_drift"],
        ),
        ({"action": "no"}, []),
        ({"motion": "good", "prompt": "good"}, []),
    ],
)
def test_a_bad_category_becomes_the_delete_reason(clips, ratings, expected):
    clips.send("delete", clip_review={"v": 1, **ratings})

    assert clips.dispositions()[0].get(REVIEW_REASONS, []) == expected


@pytest.mark.parametrize("own", [{"reasons": ["jitter"]}, {"tags": ["artifact"]}])
def test_a_delete_with_its_own_reason_takes_none_from_the_ratings(clips, own):
    clips.send("delete", clip_review={"v": 1, "motion": "bad"}, **own)

    expected = own.get("reasons") or ["artifacts"]
    assert clips.dispositions()[0][REVIEW_REASONS] == expected
    assert clips.ratings()[0]["categories"] == {"motion": "bad"}


def test_a_keep_takes_no_reason_from_the_ratings(clips):
    clips.send("keep", clip_review={"v": 1, "motion": "bad"})

    assert REVIEW_REASONS not in clips.dispositions()[0]


def test_a_second_decision_appends_a_revision_and_the_latest_wins(clips):
    clips.send("keep", clip_review={"v": 1, "motion": "good"})
    second, _applied = clips.send("delete", clip_review={"v": 1, "motion": "bad"})

    assert [rating["revision"] for rating in clips.ratings()] == [1, 2]
    assert [rating["categories"]["motion"] for rating in clips.ratings()] == ["good", "bad"]
    assert len(clips.dispositions()) == 2
    found = clips.current()
    assert (found.revision, found.categories, found.decision_record_id) == (
        2,
        {"motion": "bad"},
        second["record_id"],
    )


def test_a_later_decision_without_ratings_leaves_them(clips):
    clips.send("keep", clip_review={"v": 1, "motion": "good"})
    clips.send("delete")

    assert len(clips.dispositions()) == 2 and len(clips.ratings()) == 1
    assert clips.current().categories == {"motion": "good"}


def test_ratings_added_after_a_delete_was_applied_are_recorded_once(clips):
    clips.send("delete", reasons=["jitter"])
    assert not clips.clip.exists()

    clips.send("delete", reasons=["jitter"], clip_review={"v": 1, "action": "no"})
    clips.send("delete", reasons=["jitter"], clip_review={"v": 1, "action": "no"})
    clips.send("delete", reasons=["jitter"], clip_review={"v": 1, "action": "yes"})

    assert [rating["revision"] for rating in clips.ratings()] == [1, 2]
    assert len(clips.dispositions()) == 3
    assert clips.current().categories == {"action": "achieved"}
    assert clips.current().job_id == "job-clip-1"


def test_a_clip_with_no_job_is_still_rated_and_counts_once_when_its_job_is_found(clips):
    clips.job = ""
    clips.send("keep", clip_review={"v": 1, "motion": "good"})
    [rating] = clips.ratings()
    assert (rating["job_id"], rating["engine"], rating["workflow_id"]) == ("", "", "")

    clips.job = "job-clip-1"
    clips.send("keep", clip_review={"v": 1, "motion": "bad"})

    assert clips.current().job_id == "job-clip-1" and clips.current().revision == 2
    # And a later decision that cannot name the job keeps the one already recorded.
    clips.job = ""
    clips.send("keep", clip_review={"v": 1, "motion": "good"})
    assert clips.current().job_id == "job-clip-1" and clips.current().revision == 3


def test_an_unreadable_job_never_holds_back_the_ratings(clips):
    def broken(_job_id):
        raise RuntimeError("the repository is closed")

    clips.video_of_job = broken
    _record, applied = clips.send("keep", clip_review=RATINGS)

    assert applied.outcome == "applied"
    assert (clips.ratings()[0]["engine"], clips.ratings()[0]["workflow_id"]) == ("", "")


def test_a_rating_that_cannot_be_saved_leaves_the_record_to_be_retried(clips, monkeypatch):
    def unsaved(*_args, **_kwargs):
        raise OSError("the disk is full")

    monkeypatch.setattr("src.app.review_gateway_apply.save_clip_review", unsaved)
    record = clips.gateway.decide(CLIP_ID, clips.sha, "delete", clip_review=RATINGS)
    with pytest.raises(ApplyDeferred):
        clips.applier.handle(record)
    assert clips.clip.exists() and clips.ratings() == []

    monkeypatch.undo()
    assert clips.applier.handle(record).outcome == "applied"
    assert len(clips.ratings()) == 1 and not clips.clip.exists()


@pytest.mark.parametrize("features", [(), ("review_lanes",), ("review_lanes", "clip_ratings")])
def test_the_lists_say_this_pc_takes_ratings_only_to_a_gateway_that_takes_them(clips, features):
    """A phone sends ``clip_review`` only when the section says so, so an older gateway or PC sees nothing new."""

    facts = LedgerLaneFacts(clips.ledger, clips.root)
    sources = lane_section_sources(
        clips.applier.lanes,
        clips.records,
        facts,
        default_lists,
        clock=lambda: datetime(2026, 11, 30, tzinfo=UTC),
    )
    publisher = LaneSections(sources, facts)

    sent: dict[str, dict] = {}

    def send(name: str, payload: dict) -> bool:
        sent[name] = payload["body"]
        return True

    publisher.step(SimpleNamespace(features=frozenset(features), send_catalog_section=send), 100.0)

    body = sent["review_lists"]
    assert ("clip_ratings" in body) == ("clip_ratings" in features)
    assert body.get("clip_ratings", True) is True
    validate_def(body, "section_body_review_lists")


def _rate_on_the_pc(clips, given_at: datetime, **answers) -> None:
    save_clip_review(
        LearningRecordWriter(clips.records),
        parse_clip_review({"v": 1, **answers}),
        job_id=clips.job,
        artifact_sha256=clips.sha,
        decision_record_id=f"desk-{given_at.isoformat()}",
        given_at=given_at,
    )


@pytest.mark.parametrize("minutes, stands", [(-5, "good"), (5, "bad")])
def test_the_answer_given_last_stands_however_late_the_phones_arrives(clips, minutes, stands):
    record = clips.gateway.decide(
        CLIP_ID, clips.sha, "keep", clip_review={"v": 1, "motion": "good"}
    )
    sent = parse_record(record).created_at
    _rate_on_the_pc(clips, sent + timedelta(minutes=minutes), motion="bad")

    assert clips.applier.handle(record).outcome == "applied"
    assert len(clips.dispositions()) == 1
    assert clips.current().categories == {"motion": stands}


def test_a_later_pc_rating_stays_when_an_older_decision_brings_the_group(clips):
    review = {"v": 1, "motion": "good", "group": GROUP, "best": True, "group_size": 2}
    record = clips.gateway.decide(CLIP_ID, clips.sha, "keep", clip_review=review)
    _rate_on_the_pc(clips, parse_record(record).created_at + timedelta(minutes=5), motion="bad")
    assert clips.applier.handle(record).outcome == "applied"
    found = clips.current()
    assert (found.categories, found.group, found.best) == ({"motion": "bad"}, GROUP, True)


def test_chips_emptied_on_the_phone_take_the_rating_away(clips):
    clips.send("keep", clip_review={"v": 1, "motion": "good"})
    _record, applied = clips.send("delete", clip_review={"v": 1})

    assert applied.outcome == "applied"
    assert clips.current().categories == {} and clips.current().revision == 2
