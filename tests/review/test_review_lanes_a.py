"""REVIEW-LANES (LANES-A): the lane index is a projection of the evidence, and a lane's state is derived."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from PIL import Image

from src.learning.decision_rates import read_current_decisions
from src.learning.learning_record import LearningRecordWriter
from src.learning.recommendation_engine import RecommendationEngine
from src.review.review_evidence import (
    REVIEW_GATEWAY_RECEIPT,
    REVIEW_LANE,
    REVIEW_REASONS,
    REVIEW_TAGS,
    EvidenceIndex,
    build_disposition_record,
)
from src.review.review_lanes import (
    LaneIndex,
    default_index_path,
    lane_documents,
    lane_state,
    note_decision,
)

SCHEMA = json.loads(
    (
        Path(__file__).resolve().parents[2]
        / "docs"
        / "schemas"
        / "stablenew.review-gateway-sync.v1.json"
    ).read_text(encoding="utf-8")
)


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path
        self.records = tmp_path / "learning" / "records.jsonl"
        self.writer = LearningRecordWriter(self.records)
        self.index = LaneIndex(tmp_path / "state" / "ledger.sqlite3")
        self.images: dict[str, Path] = {}

    def image(self, name: str = "a", suffix: str = ".png") -> tuple[Path, str]:
        path = self.root / f"{name}{suffix}"
        if not path.exists():
            if suffix == ".png":
                Image.new("RGB", (8, 8), f"#{hashlib.sha256(name.encode()).hexdigest()[:6]}").save(
                    path
                )
            else:
                path.write_bytes(name.encode())
        return path, hashlib.sha256(path.read_bytes()).hexdigest()

    def decide(
        self,
        name: str = "a",
        disposition: str = "retain",
        lane: str | dict | None = None,
        *,
        suffix: str = ".png",
        record_id: str = "",
        notify: bool = True,
        **metadata,
    ) -> str:
        path, digest = self.image(name, suffix)
        record = build_disposition_record(
            image_path=path, disposition=disposition, artifact_sha256=digest
        )
        if lane is not None:
            lane = {"id": lane} if isinstance(lane, str) else lane
            record.metadata[REVIEW_LANE] = {"action": None, "album": None, **lane}
        if record_id:
            record.metadata[REVIEW_GATEWAY_RECEIPT] = {
                "record_id": record_id,
                "library_id": f"lib-{name:_<8}",
            }
        record.metadata.update(metadata)
        assert self.writer.append_record(record)
        if notify:
            assert note_decision(self.records, index=self.index)
        return digest

    def lanes(self) -> dict[str, str]:
        return {entry.digest: entry.lane for entry in self.index.entries()}


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    yield environment
    environment.index.close()


class Facts:
    def __init__(self) -> None:
        self.made: dict[str, list[tuple[str, str]]] = {}
        self.receipts: dict[str, tuple[str, str]] = {}
        self.away: set[str] = set()
        self.asked_jobs: list[str] = []

    def published(self, entry):
        if entry.digest in self.away:
            return None
        return f"lib-{entry.digest[:12]}", entry.digest

    def results(self, entry, job_ids):
        self.asked_jobs.extend(job_ids)
        return self.made.get(entry.digest, [])

    def uploaded(self, entry):
        return self.receipts.get(entry.record_id)


def _later(minutes: int = 1) -> datetime:
    return datetime.now(UTC) + timedelta(minutes=minutes)


def _entry(env, digest):
    return next(entry for entry in env.index.entries() if entry.digest == digest)


def test_a_lane_is_the_current_decisions_lane(env):
    digest = env.decide(lane="inbox", record_id="r-1")
    assert env.lanes() == {digest: "inbox"}
    entry = _entry(env, digest)
    assert (entry.media, entry.source, entry.library_id) == ("image", "phone", "lib-a_______")

    env.decide(lane="gallery")
    assert env.lanes() == {digest: "gallery"} and _entry(env, digest).source == "desktop"
    env.decide(disposition="discard")
    assert env.lanes() == {}
    env.decide(lane="inbox")
    env.decide()  # a Keep that names no lane (a desktop Retain before LANES-E) is in none
    assert env.lanes() == {}
    env.decide(lane="inbox")
    env.decide(disposition="cleared")
    assert env.lanes() == {} and env.index.decided_at(digest) == ""


def test_since_is_when_the_item_entered_the_lane(env):
    digest = env.decide(lane="rework")
    entered = _entry(env, digest).since
    env.decide(lane={"id": "rework", "action": "fix_face"})

    assert _entry(env, digest).since == entered and _entry(env, digest).action == "fix_face"
    env.decide(lane="inbox")
    assert _entry(env, digest).since > entered


def test_the_desktops_rework_is_in_the_rework_lane_for_the_desk(env):
    digest = env.decide(disposition="rework")
    env.decide("clip", "rework", suffix=".mp4")  # the Rework lane takes images only

    assert env.lanes() == {digest: "rework"}
    assert _entry(env, digest).action == "desk"


def test_reasons_come_from_the_row_or_its_old_tags(env):
    new = env.decide("new", lane="rework", **{REVIEW_REASONS: ["hands"]})
    old = env.decide("old", lane="rework", **{REVIEW_TAGS: ["artifact", "needs_fix"]})

    assert _entry(env, new).reasons == ("hands",)
    assert _entry(env, old).reasons == ("artifacts",)


def _snapshot(env) -> tuple:
    return tuple(env.index.entries()), tuple(
        env.index.decided_at(entry.digest) for entry in env.index.entries()
    )


def test_a_rebuilt_index_equals_the_live_one(env):
    for lane in ("rework", "rework", "inbox", "rework", "gallery"):
        env.decide("a", lane=lane, record_id="r-a")
    env.decide("b", lane="rework")
    env.decide("b", lane="rework", **{REVIEW_REASONS: ["face"]})
    env.decide("c", lane="inbox")
    env.decide("c", disposition="discard")
    env.decide("d", disposition="rework")
    live = _snapshot(env)

    env.index.rebuild(env.records)

    assert _snapshot(env) == live
    other = LaneIndex(env.root / "other.sqlite3")
    assert other.catch_up(env.records) is True
    assert tuple(other.entries()) == live[0]
    other.close()


def test_rows_nobody_noted_are_caught_up_and_a_rewritten_file_is_read_again(env):
    first = env.decide("a", lane="inbox")
    assert env.index.catch_up(env.records) is False
    second = env.decide("b", lane="rework", notify=False)  # a writer that forgot
    assert env.index.catch_up(env.records) is False
    assert env.lanes() == {first: "inbox", second: "rework"}

    lines = env.records.read_bytes().splitlines(keepends=True)
    env.records.write_bytes(lines[1])  # the first row was removed
    assert env.index.catch_up(env.records) is True
    assert env.lanes() == {second: "rework"}

    env.records.unlink()
    env.index.catch_up(env.records)
    assert env.lanes() == {}


def test_a_half_written_row_waits_for_its_end(env):
    env.decide("a", lane="inbox")
    whole = env.records.read_bytes()
    digest = env.decide("b", lane="rework", notify=False)
    added = env.records.read_bytes()[len(whole) :]
    env.records.write_bytes(whole + added[:20])
    env.index.catch_up(env.records)
    assert digest not in env.lanes()

    env.records.write_bytes(whole + added)
    env.index.catch_up(env.records)
    assert env.lanes()[digest] == "rework"


def test_an_index_that_cannot_be_written_never_fails_the_decision(env, tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("x", encoding="utf-8")

    assert note_decision(env.records, index_path=blocked / "ledger.sqlite3") is False


def test_the_index_lives_in_the_sync_ledger(monkeypatch, tmp_path):
    from src.app.review_gateway_store import SyncLedger

    # Both paths read Windows local application data; give hosted Linux CI one.
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert (
        default_index_path()
        == SyncLedger().path
        == tmp_path / "StableNew" / "review-gateway" / "ledger.sqlite3"
    )


def test_ten_moves_leave_every_learning_reader_counting_once(env):
    path, digest = env.image()
    settings = {"primary_sampler": "Euler", "primary_steps": 20}
    for number in range(10):
        record = build_disposition_record(
            image_path=path,
            disposition="retain",
            artifact_sha256=digest,
            known_settings={"sampler": "Euler", "steps": 20, "model": "m"},
        )
        record.metadata[REVIEW_LANE] = {"id": ("rework", "inbox", "gallery")[number % 3]}
        env.writer.append_record(record)

    rows = [json.loads(line) for line in env.records.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 10 and all(
        row["primary_sampler"] == settings["primary_sampler"] for row in rows
    )
    assert len(read_current_decisions(env.records)) == 1
    assert len(RecommendationEngine._current_dispositions(rows)) == 1
    assert len(RecommendationEngine(env.records)._score_records(rows)) == 1
    found = EvidenceIndex.read(env.records).disposition(path, digest)
    assert found.disposition == "retain" and found.run_id == rows[-1]["run_id"]

    from src.learning.learning_analytics import LearningAnalytics

    assert LearningAnalytics(env.writer)._read_all_records() == []


# -- derived state ------------------------------------------------------------------------------------------------


def test_an_admitted_job_starts_a_lane_item_and_a_decided_result_finishes_it(env):
    facts = Facts()
    original = env.decide("a", lane="rework")
    _path, result = env.image("result")
    entry = _entry(env, original)
    assert lane_state(entry, env.index, facts) == ("waiting", "")

    env.index.note_jobs(original, ["job-1"], _later())
    facts.made[original] = [(result, "image")]
    assert lane_state(entry, env.index, facts) == ("started", "")
    assert facts.asked_jobs[-1] == "job-1"

    env.decide("result", "discard")  # Keep original: the rework was decided
    state, done_at = lane_state(entry, env.index, facts)
    assert state == "done" and done_at == env.index.decided_at(result)


def test_a_job_that_failed_or_was_cancelled_leaves_the_item_waiting_with_its_end(env):
    facts = Facts()
    original = env.decide("a", lane="rework")
    entry = _entry(env, original)
    env.index.note_jobs(original, ["job-1"], _later())
    env.index.note_jobs(original, ["job-2"], _later())
    before = env.index.fingerprint()

    env.index.note_job_ends({"job-1": {"outcome": "failed", "reason": "Out of memory"}})
    assert env.index.fingerprint() != before
    assert lane_state(entry, env.index, facts) == ("started", "")  # the other one still runs

    env.index.note_job_ends({"job-2": {"outcome": "cancelled"}})
    env.index.note_job_ends({"job-2": {"outcome": "failed"}})  # told twice: the first stays
    assert lane_state(entry, env.index, facts) == ("waiting", "")
    assert env.index.job_end(original, entry.since) == {"outcome": "cancelled"}
    [(_name, body, _truncated)] = lane_documents(
        env.index.entries(),
        lane_ids=["rework"],
        state_of=lambda one: lane_state(one, env.index, facts),
        published_of=facts.published,
        now=datetime.now(UTC),
        budget=100_000,
        ended_of=lambda one: env.index.job_end(one.digest, one.since),
    )
    _valid(body)
    [item] = body["lanes"][0]["items"]
    assert item["state"] == "waiting" and item["rework_ended"] == {"outcome": "cancelled"}


@pytest.mark.parametrize("lane", ["continue", "again"])
def test_a_clip_lane_is_done_when_a_clip_made_from_it_has_been_decided(env, lane):
    # CLIP-REVIEW CR-4: ``continue`` and ``again`` are done when a result of the action has been decided (or by Mark done).
    facts = Facts()
    clip = env.decide("clip", lane=lane, suffix=".mp4")
    _path, made = env.image("again-result", ".mp4")
    _path, still = env.image("a-picture")
    entry = _entry(env, clip)
    assert (entry.media, entry.lane) == ("clip", lane)
    assert lane_state(entry, env.index, facts) == ("waiting", "")

    env.index.note_jobs(clip, ["job-1"], _later())
    facts.made[clip] = [(made, "clip"), (still, "image")]
    assert lane_state(entry, env.index, facts) == ("started", "")  # made, not yet decided

    env.decide("a-picture")  # a picture is not the clip the action makes
    assert lane_state(entry, env.index, facts)[0] == "started"
    env.decide("again-result", suffix=".mp4")
    state, done_at = lane_state(entry, env.index, facts)
    assert state == "done" and done_at == env.index.decided_at(made)


def test_a_clip_in_the_again_lane_is_not_done_by_a_clip_decided_before_it_entered(env):
    facts = Facts()
    env.decide("old", suffix=".mp4")
    _path, old = env.image("old", ".mp4")
    clip = env.decide("clip", lane="again", suffix=".mp4")
    facts.made[clip] = [(old, "clip")]

    assert lane_state(_entry(env, clip), env.index, facts)[0] == "waiting"


def test_a_result_of_the_wrong_media_or_decided_before_does_not_finish(env):
    facts = Facts()
    env.decide("early", lane="inbox")
    _path, early = env.image("early")
    image = env.decide("a", lane="clip")
    _path, result = env.image("result")
    facts.made[image] = [(result, "image"), (early, "clip")]
    env.decide("result")

    assert lane_state(_entry(env, image), env.index, facts)[0] == "waiting"


def test_jobs_before_the_item_entered_the_lane_do_not_count(env):
    original = env.image()[1]
    env.index.note_jobs(original, ["job-0"], datetime.now(UTC) - timedelta(days=1))
    env.decide(lane="rework")

    assert lane_state(_entry(env, original), env.index, Facts())[0] == "waiting"


def test_a_gallery_item_is_done_when_immich_has_it_in_its_album(env):
    facts = Facts()
    plain = env.decide("a", lane="gallery", record_id="r-a")
    named = env.decide("b", lane={"id": "gallery", "album": {"name": "Portraits"}}, record_id="r-b")
    assert lane_state(_entry(env, plain), env.index, facts)[0] == "waiting"

    facts.receipts = {"r-a": ("2026-11-28T10:00:00Z", ""), "r-b": ("2026-11-28T10:00:00Z", "")}
    assert lane_state(_entry(env, plain), env.index, facts)[0] == "done"
    assert lane_state(_entry(env, named), env.index, facts)[0] == "waiting"
    facts.receipts["r-b"] = ("2026-11-28T11:00:00Z", "Portraits")
    assert lane_state(_entry(env, named), env.index, facts) == ("done", "2026-11-28T11:00:00Z")


def test_a_rate_item_follows_its_sitting_and_done_is_done(env):
    rate = env.decide("a", lane="rate")
    finished = env.decide("b", lane="done")
    facts = Facts()
    entry = _entry(env, rate)

    env.index.note_sitting("sitting-1", [rate], _later())
    assert lane_state(entry, env.index, facts)[0] == "started"
    env.index.finish_sitting("sitting-1", _later(2))
    assert lane_state(entry, env.index, facts)[0] == "done"
    assert lane_state(_entry(env, finished), env.index, facts) == (
        "done",
        _entry(env, finished).since,
    )


# -- the section --------------------------------------------------------------------------------------------------


def _documents(env, facts, *, now=None, budget=50_000):
    return lane_documents(
        env.index.entries(),
        lane_ids=["rework", "gallery", "inbox", "done"],
        state_of=lambda entry: lane_state(entry, env.index, facts),
        published_of=facts.published,
        now=now or datetime.now(UTC),
        budget=budget,
    )


def _valid(body: dict) -> None:
    Draft202012Validator(
        {"$defs": SCHEMA["$defs"], "$ref": "#/$defs/section_body_lanes"},
        format_checker=Draft202012Validator.FORMAT_CHECKER,
    ).validate(body)


def test_the_overview_counts_lists_what_the_phone_has_and_names_the_rest(env):
    facts = Facts()
    waiting = env.decide(
        "a", lane={"id": "rework", "action": "fix_hands"}, **{REVIEW_REASONS: ["hands"]}
    )
    away = env.decide("b", lane="rework")
    started = env.decide("c", lane="rework")
    env.decide("d", lane="done")
    facts.away.add(away)
    env.index.note_jobs(started, ["job-1"], _later())

    [(name, body, truncated)] = _documents(env, facts)

    assert name == "lanes" and truncated is False
    _valid(body)
    lanes = {lane["id"]: lane for lane in body["lanes"]}
    assert list(lanes) == ["rework", "gallery", "inbox", "done"]
    rework = lanes["rework"]
    assert (rework["count"], rework["waiting"], rework["started"], rework["pages"]) == (3, 2, 1, 1)
    assert [item["state"] for item in rework["items"]] == ["waiting", "started"]
    assert rework["items"][0]["sha256"] == waiting
    assert rework["items"][0]["action"] == "fix_hands"
    assert rework["items"][0]["reasons"] == ["hands"]
    assert body["not_on_phone"] == {"rework": 1}
    assert lanes["gallery"]["count"] == 0 and lanes["gallery"]["items"] == []
    assert (lanes["done"]["count"], lanes["done"]["done_7d"]) == (0, 1)
    assert str(env.root) not in json.dumps(body)


def test_finished_items_are_listed_for_seven_days(env):
    env.decide("a", lane="done")

    [(_name, body, _)] = _documents(env, Facts(), now=_later(60 * 24 * 8))

    done = body["lanes"][-1]
    assert done["done_7d"] == 0 and done["items"] == []


def test_a_long_lane_continues_on_pages_within_the_limit(env):
    for number in range(460):
        env.decide(f"v{number}", lane="inbox", suffix=".mp4", notify=False)
    env.decide("a", lane="rework", notify=False)
    env.index.catch_up(env.records)

    documents = _documents(env, Facts(), budget=40_000)

    names = [name for name, _body, _ in documents]
    overview = documents[0][1]
    inbox = next(lane for lane in overview["lanes"] if lane["id"] == "inbox")
    assert inbox["count"] == 460 and inbox["pages"] == len(documents)
    assert names[1:] == [f"lanes/inbox/{n}" for n in range(2, inbox["pages"] + 1)]
    listed = [item["sha256"] for item in inbox["items"]]
    for _name, body, truncated in documents:
        assert len(json.dumps(body, separators=(",", ":"))) <= 40_000 and truncated is False
        _valid(body)
        listed.extend(item["sha256"] for item in body.get("items", []))
    assert len(listed) == len(set(listed)) == 460
