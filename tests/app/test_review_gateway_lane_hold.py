"""LANE-FREE: a lane chosen without a decision (verdict ``hold``), applied by the PC (hermetic)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from src.app.phone_control.sections import SectionPublisher
from src.app.review_gateway_lanes import LedgerLaneFacts, lane_section_sources
from src.learning.decision_rates import read_current_decisions
from src.learning.learning_record import LearningRecordWriter
from src.review.review_desk_lanes import read_desk_lanes, save_lane_move
from src.review.review_evidence import (
    DISPOSITION_CLEARED,
    REVIEW_LANE,
    disposition_favorite,
    lookup_disposition,
    save_disposition,
)
from src.review.review_lanes import STARTED, WAITING, LaneIndex, lane_state
from src.review.review_lists import default_lists
from src.video.motion_prompt_ideas import read_clip_verdicts
from tests.app.test_review_gateway_sync import Env
from tests.helpers.review_gateway_fakes import validate_def


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    environment.publish_all()
    environment.pair()
    yield environment
    environment.applier.lanes.close()
    environment.close()


def _rows(env) -> list[dict]:
    if not env.records.exists():
        return []
    lines = env.records.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _decide(env, path, verdict, **members):
    library_id, sha = env.item(path)
    record = env.gateway.decide(library_id, sha, verdict, **members)
    env.sync.run_cycle()
    return env.ack(record), sha


def _hold(env, path, lane="rework", **members):
    return _decide(env, path, "hold", lane={"id": lane}, **members)


def _entry(env):
    [entry] = env.applier.lanes.entries()
    return entry


def test_a_hold_is_one_row_with_its_lane_and_decides_nothing(env):
    before = env.large.read_bytes()

    ack, sha = _hold(env, env.large)

    assert ack["outcome"] == "applied"
    [row] = _rows(env)
    metadata = row["metadata"]
    assert metadata["review_disposition"] == "hold"
    assert metadata[REVIEW_LANE] == {"id": "rework", "action": None, "album": None}
    assert "user_rating" not in metadata and not row["primary_model"]
    assert env.large.read_bytes() == before
    entry = _entry(env)
    assert (entry.digest, entry.lane, entry.held) == (sha, "rework", True)
    # No decision for a reader of decisions or of Learning.
    assert lookup_disposition(env.records, env.large, sha).disposition == ""
    assert read_current_decisions(env.records) == []
    assert env.applier.lanes.decided_at(sha) == ""


def test_another_hold_moves_it_and_a_keep_decides_it_in_its_lane(env):
    _hold(env, env.large)
    _hold(env, env.large, "inbox")
    assert (_entry(env).lane, _entry(env).held) == ("inbox", True)

    ack, _sha = _decide(env, env.large, "keep", lane={"id": "inbox"})

    assert ack["outcome"] == "applied"
    assert (_entry(env).lane, _entry(env).held) == ("inbox", False)
    [decision] = read_current_decisions(env.records)
    assert decision.disposition == "retain"


def test_a_delete_supersedes_a_hold(env):
    _hold(env, env.small)

    ack, _sha = _decide(env, env.small, "delete")

    assert ack["outcome"] == "applied" and ack["receipt"]["archived"]
    assert env.applier.lanes.entries() == [] and not env.small.exists()


@pytest.mark.parametrize("verdict", ["keep", "delete"])
def test_a_decided_item_is_not_held(env, verdict):
    _decide(env, env.large, verdict)
    rows = len(_rows(env))

    library_id, sha = env.item(env.large)
    record = env.gateway.decide(library_id, sha, "hold", lane={"id": "rework"})
    env.sync.run_cycle()

    ack = env.ack(record)
    # A deleted file is no longer where it was, which refuses it first.
    assert ack["reason_code"] == ("already_decided" if verdict == "keep" else "unknown_item")
    validate_def(ack, "acknowledgement")
    assert len(_rows(env)) == rows


def test_a_cleared_decision_can_be_held(env):
    _decide(env, env.large, "keep")
    _library_id, sha = env.item(env.large)
    save_disposition(
        LearningRecordWriter(env.records),
        image_path=env.large,
        disposition=DISPOSITION_CLEARED,
        artifact_sha256=sha,
    )

    ack, _sha = _hold(env, env.large)

    assert ack["outcome"] == "applied" and _entry(env).held


@pytest.mark.parametrize(
    "members",
    [
        {},
        {"lane": {"id": "rework"}, "favorite": True},
        {"lane": {"id": "rework"}, "reasons": ["hands"]},
        {"lane": {"id": "rework"}, "tags": ["face"]},
        {"lane": {"id": "rework"}, "note": "later"},
        {"lane": {"id": "rework"}, "pair": {"group": "0123456789abcdef", "role": "chosen"}},
    ],
)
def test_a_hold_is_a_lane_and_nothing_that_judges(env, members):
    ack, _sha = _decide(env, env.large, "hold", **members)

    assert ack["outcome"] == "refused" and ack["reason_code"] == "invalid_record"
    assert _rows(env) == []


def test_a_resent_hold_is_applied_once_and_a_rebuilt_index_is_the_same(env, tmp_path):
    library_id, sha = env.item(env.large)
    record = env.gateway.decide(library_id, sha, "hold", lane={"id": "rework"})
    env.sync.run_cycle()
    env.gateway.outbox.append(record)
    env.sync.run_cycle()
    assert len(_rows(env)) == 1

    rebuilt = LaneIndex(tmp_path / "rebuilt.sqlite3")
    try:
        rebuilt.catch_up(env.records)
        assert rebuilt.entries() == env.applier.lanes.entries()
        assert rebuilt.entries()[0].held
    finally:
        rebuilt.close()


class _Finished:
    """Facts that would finish any decided item: a result, an upload and a done sitting."""

    def published(self, entry):
        return None

    def results(self, entry, job_ids):
        return ()

    def uploaded(self, entry):
        return ("2099-01-01T00:00:00+00:00", "")


def test_a_held_item_waits_until_it_is_decided(env):
    _hold(env, env.large, "gallery")
    index = env.applier.lanes
    entry = _entry(env)

    assert lane_state(entry, index, _Finished()) == (WAITING, "")
    index.note_jobs(entry.digest, ["job-7"], datetime.now(UTC))
    assert lane_state(entry, index, _Finished()) == (STARTED, "")


# -- publishing -------------------------------------------------------------------------------------------------------


def _sections(env) -> dict[str, dict]:
    env.sync._lane_sections.forget()
    env.gateway.sections.clear()
    env.sync.run_cycle()
    return {section["name"]: section["body"] for section in env.gateway.sections}


def _attach(env, features) -> None:
    env.gateway.features = features
    facts = LedgerLaneFacts(env.ledger, env.root)
    sources = lane_section_sources(env.applier.lanes, env.records, facts, default_lists)
    env.sync._lane_sections = SectionPublisher(sources)
    # What ``LaneSections.step`` reads off the connected gateway.
    facts.lane_hold = "lane_hold" in features


@pytest.mark.parametrize("takes", [True, False])
def test_held_items_are_listed_only_for_a_gateway_that_takes_them(env, takes):
    features = ["catalog_sections", "review_lanes", *(["lane_hold"] if takes else [])]
    _attach(env, features)
    _hold(env, env.large)

    sections = _sections(env)

    assert sections["review_lists"].get("lane_hold", False) is takes
    [rework] = [lane for lane in sections["lanes"]["lanes"] if lane["id"] == "rework"]
    assert [item.get("held") for item in rework["items"]] == ([True] if takes else [])
    validate_def(sections["review_lists"], "section_body_review_lists")


@pytest.mark.parametrize("takes", [True, False])
def test_a_favourite_in_a_lane_says_so_only_to_a_gateway_that_takes_it(env, takes):
    features = ["catalog_sections", "review_lanes", *(["lane_hold"] if takes else [])]
    _attach(env, features)
    _decide(env, env.large, "keep", favorite=True, lane={"id": "inbox"})
    assert _entry(env).favorite

    [inbox] = [lane for lane in _sections(env)["lanes"]["lanes"] if lane["id"] == "inbox"]

    assert [item.get("favorite") for item in inbox["items"]] == ([True] if takes else [None])


def test_a_desk_move_keeps_the_favourite(env, tmp_path):
    _decide(env, env.large, "keep", favorite=True, lane={"id": "inbox"})
    [item] = read_desk_lanes(env.records, index_path=tmp_path / "desk.sqlite3").items("inbox")

    save_lane_move(LearningRecordWriter(env.records), item, default_lists(), lane_id="gallery")

    assert disposition_favorite(_rows(env)[-1])
    [moved] = read_desk_lanes(env.records, index_path=tmp_path / "desk.sqlite3").items("gallery")
    assert moved.entry.favorite

    _decide(env, env.large, "keep", lane={"id": "gallery"})
    assert not _entry(env).favorite


# -- the desktop and the other readers --------------------------------------------------------------------------------


def test_a_desk_move_of_a_held_item_stays_undecided(env, tmp_path):
    _hold(env, env.large)
    [item] = read_desk_lanes(env.records, index_path=tmp_path / "desk.sqlite3").items("rework")
    assert item.entry.held
    writer = LearningRecordWriter(env.records)

    save_lane_move(writer, item, default_lists(), lane_id="inbox")

    assert _rows(env)[-1]["metadata"]["review_disposition"] == "hold"
    [moved] = read_desk_lanes(env.records, index_path=tmp_path / "desk.sqlite3").items("inbox")
    assert moved.entry.held

    # A Keep made since the lanes were read is not undone by a move from the old view.
    _decide(env, env.large, "keep", lane={"id": "inbox"})
    save_lane_move(writer, moved, default_lists(), lane_id="gallery")
    assert _rows(env)[-1]["metadata"]["review_disposition"] == "retain"


def test_a_held_clip_is_no_verdict_for_prompt_ideas(tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"not really a clip")
    records = tmp_path / "learning_records.jsonl"
    save_disposition(
        LearningRecordWriter(records),
        image_path=clip,
        disposition="hold",
        metadata={REVIEW_LANE: {"id": "inbox", "action": None, "album": None}},
    )

    assert [found.disposition for found in read_clip_verdicts(records)] in ([], [""])
