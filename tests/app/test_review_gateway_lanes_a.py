"""REVIEW-LANES (LANES-A): the PC applies reasons and lanes, and publishes the two sections (hermetic)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.app.phone_control.sections import SectionPublisher
from src.app.review_gateway_actions import ActionOutcome
from src.app.review_gateway_lanes import LedgerLaneFacts, job_outputs_reader, lane_section_sources
from src.app.review_gateway_protocol import parse_record
from src.learning.decision_rates import read_current_decisions
from src.review.review_evidence import (
    REVIEW_ALBUM_DROPPED,
    REVIEW_LANE,
    REVIEW_LANE_DROPPED,
    REVIEW_LISTS_REVISION,
    REVIEW_PAIR,
    REVIEW_REASON_NOTE,
    REVIEW_REASONS,
    REVIEW_REASONS_DROPPED,
    REVIEW_TAGS,
)
from src.review.review_lists import default_lists
from tests.app.test_review_gateway_sync import Env

REVISION = "e" * 64
GROUP = "0123456789abcdef"


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    environment.publish_all()
    environment.pair()
    yield environment
    environment.applier.lanes.close()
    environment.close()


def _rows(env) -> list[dict]:
    lines = env.records.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _decide(env, path, verdict, **members):
    library_id, sha = env.item(path)
    record = env.gateway.decide(library_id, sha, verdict, **members)
    env.sync.run_cycle()
    return record, env.disposition(path, sha), sha


def test_a_decision_writes_its_reasons_note_lane_and_lists_revision(env):
    record, row, sha = _decide(
        env,
        env.large,
        "keep",
        reasons=["hands"],
        note="extra finger\non C:\\Users\\owner\\pics\\hand.png",
        lane={"id": "rework", "action": "fix_hands"},
        lists_revision=REVISION,
        pair={"group": GROUP, "role": "chosen"},
    )

    assert env.ack(record)["outcome"] == "applied"
    metadata = row["metadata"]
    assert metadata["review_disposition"] == "retain"
    assert metadata[REVIEW_REASONS] == ["hands"]
    assert metadata[REVIEW_REASON_NOTE] == "extra finger on hand.png"
    assert metadata[REVIEW_LANE] == {"id": "rework", "action": "fix_hands", "album": None}
    assert metadata[REVIEW_LISTS_REVISION] == REVISION
    assert metadata[REVIEW_PAIR] == {"group": GROUP, "role": "chosen"}
    assert REVIEW_TAGS not in metadata and REVIEW_REASONS_DROPPED not in metadata
    assert [(e.digest, e.lane, e.source) for e in env.applier.lanes.entries()] == [
        (sha, "rework", "phone")
    ]


def test_unknown_ids_are_recorded_and_the_decision_still_applies(env):
    record, row, _sha = _decide(
        env,
        env.large,
        "keep",
        reasons=["hands", "no_such_reason"],
        lane={"id": "no_such_lane", "album": {"id": "0" * 16}},
    )

    assert env.ack(record)["outcome"] == "applied"
    metadata = row["metadata"]
    assert metadata[REVIEW_REASONS] == ["hands"]
    assert metadata[REVIEW_REASONS_DROPPED] == ["no_such_reason"]
    assert (
        metadata[REVIEW_LANE]["id"] == "gallery" and metadata[REVIEW_LANE_DROPPED] == "no_such_lane"
    )
    assert REVIEW_ALBUM_DROPPED not in metadata  # the whole lane was dropped


def test_a_plain_keep_goes_to_the_default_lane_and_a_delete_to_none(env):
    _record, row, _sha = _decide(env, env.large, "keep")
    _record2, deleted, _sha2 = _decide(env, env.small, "delete")

    assert row["metadata"][REVIEW_LANE] == {"id": "gallery", "action": None, "album": None}
    assert REVIEW_REASONS not in row["metadata"]
    assert REVIEW_LANE not in deleted["metadata"]
    assert [entry.lane for entry in env.applier.lanes.entries()] == ["gallery"]


def test_an_older_phones_tags_become_reasons_and_needs_fix_the_rework_lane(env):
    _record, row, _sha = _decide(env, env.large, "keep", tags=["needs_fix", "artifact"])

    assert row["metadata"][REVIEW_TAGS] == ["needs_fix", "artifact"]  # written as before
    assert row["metadata"][REVIEW_REASONS] == ["artifacts"]
    assert row["metadata"][REVIEW_LANE]["id"] == "rework"


def test_a_lane_on_a_delete_and_superseded_on_a_keep_are_refused(env):
    library_id, sha = env.item(env.large)
    lane = env.gateway.decide(library_id, sha, "delete", lane={"id": "rework"})
    pair = env.gateway.decide(library_id, sha, "keep", pair={"group": GROUP, "role": "superseded"})
    env.sync.run_cycle()

    for record in (lane, pair):
        assert env.ack(record)["reason_code"] == "invalid_record"
    assert not env.records.exists() and env.large.exists()


@pytest.mark.parametrize(
    "members",
    [
        {"reasons": ["Hands"]},
        {"reasons": ["hands", "hands"]},
        {"reasons": [f"c_{n}" for n in range(9)]},
        {"reasons": "hands"},
        {"note": "x" * 201},
        {"lane": {"id": "rework", "action": "format_disk"}},
        {"lane": {"id": "gallery", "album": {"name": "a/b"}}},
        {"lane": {"id": "gallery", "album": {"name": "x" * 81}}},
        {"lane": {"id": "gallery", "album": {"name": "lone \ud800 surrogate"}}},
        {"lane": {"id": "gallery", "album": {"id": "0" * 16, "name": "x"}}},
        {"lane": {"id": "gallery", "path": "x"}},
        {"lists_revision": "x"},
        {"pair": {"group": GROUP}},
        {"pair": {"group": "../x", "role": "chosen"}},
        {"verdict_note": "x"},
    ],
)
def test_the_pc_checks_every_new_member_again(members):
    record = {
        "record_id": "12345678-1234-1234-1234-123456789012",
        "idempotency_key": "k" * 20,
        "device_id": "phone-device-01",
        "created_at": "2026-11-28T10:00:00Z",
        "kind": "decision",
        "target": {"library_id": "a" * 32, "sha256": "b" * 64},
        "decision": {"verdict": "keep", "favorite": False, **members},
    }

    with pytest.raises(ValueError):
        parse_record(record)


def test_a_move_is_one_more_retain_row_and_counts_once(env):
    _decide(env, env.large, "keep", lane={"id": "rework"})
    for lane in ("inbox", "rework", "gallery", "inbox"):
        record, _row, _sha = _decide(env, env.large, "keep", lane={"id": lane})
        assert env.ack(record)["outcome"] == "applied"

    assert len(_rows(env)) == 5 and len(read_current_decisions(env.records)) == 1
    assert [entry.lane for entry in env.applier.lanes.entries()] == ["inbox"]


def test_a_repeated_delete_compares_reasons_and_note(env):
    library_id, sha = env.item(env.small)
    env.gateway.decide(library_id, sha, "delete", reasons=["hands"])
    env.sync.run_cycle()
    for members, count in (
        ({"reasons": ["hands"]}, 1),  # says nothing new
        ({"reasons": ["hands", "face"]}, 2),
        ({"reasons": ["face", "hands"]}, 2),  # the same, in another order
        ({"reasons": ["face", "hands"], "note": "left hand"}, 3),
    ):
        record = env.gateway.decide(library_id, sha, "delete", **members)
        env.sync.run_cycle()
        assert env.ack(record)["outcome"] == "applied" and env.ack(record)["receipt"]["archived"]
        assert len(_rows(env)) == count, members

    row = env.disposition(env.small, sha)
    assert row["metadata"][REVIEW_REASONS] == ["face", "hands"]
    assert row["metadata"][REVIEW_REASON_NOTE] == "left hand"
    assert row["primary_model"] == _rows(env)[0]["primary_model"]
    assert not env.small.exists() and env.applier.lanes.entries() == []


def test_admitted_jobs_are_noted_for_the_items_lane(env):
    _record, _row, sha = _decide(env, env.large, "keep", lane={"id": "rework"})
    env.applier._actions = SimpleNamespace(
        ready=lambda *_: True,
        admitted_before=lambda _record: None,
        handle=lambda _record, _path: ActionOutcome("applied", receipt={"job_ids": ["job-7"]}),
    )
    library_id, public = env.item(env.large)
    env.gateway.action(
        library_id,
        public,
        "fix_face",
        step="confirm",
        prepared_record="12345678-1234-1234-1234-123456789012",
        summary_revision="d" * 64,
    )
    env.sync.run_cycle()

    [entry] = env.applier.lanes.entries()
    assert env.applier.lanes.jobs_since(sha, entry.since) == ["job-7"]


# -- publishing ---------------------------------------------------------------------------------------------------


def _attach(env, **facts):
    env.sync._lane_sections = SectionPublisher(
        lane_section_sources(
            env.applier.lanes,
            env.records,
            LedgerLaneFacts(env.ledger, env.root, **facts),
            default_lists,
        )
    )


def _sections(env) -> dict[str, dict]:
    env.sync._lane_sections.forget()
    env.gateway.sections.clear()
    env.sync.run_cycle()
    return {section["name"]: section for section in env.gateway.sections}


@pytest.mark.parametrize(
    "features, names",
    [
        (["catalog_sections", "review_lanes"], {"review_lists", "lanes"}),
        (["catalog_sections"], set()),
        (["review_lanes"], set()),
        ([], set()),
    ],
)
def test_only_a_gateway_that_takes_lanes_is_sent_them(env, features, names):
    env.gateway.features = features
    _attach(env)
    env.sync.run_cycle()

    assert {section["name"] for section in env.gateway.sections} == names


def test_the_lanes_section_lists_published_items_by_id_and_digest(env):
    env.gateway.features = ["catalog_sections", "review_lanes"]
    _attach(env)
    _decide(env, env.large, "keep", reasons=["hands"], lane={"id": "rework", "action": "fix_hands"})

    sections = _sections(env)

    lanes = {lane["id"]: lane for lane in sections["lanes"]["body"]["lanes"]}
    library_id, sha = env.item(env.large)
    [item] = lanes["rework"]["items"]
    assert (item["library_id"], item["sha256"], item["state"]) == (library_id, sha, "waiting")
    assert item["action"] == "fix_hands" and item["reasons"] == ["hands"]
    assert lanes["rework"]["count"] == 1 and "gallery" in lanes
    assert sections["review_lists"]["body"]["default_lane"]["image"] == "gallery"
    assert str(env.root) not in json.dumps(sections)


def test_an_immich_receipt_finishes_a_gallery_item(env):
    env.gateway.features = ["catalog_sections", "review_lanes"]
    _attach(env)
    record, _row, _sha = _decide(
        env, env.large, "keep", lane={"id": "gallery", "album": {"name": "Portraits"}}
    )
    library_id, sha = env.item(env.large)

    def receipt(**extra):
        return {
            "schema_version": "stablenew.review-gateway-sync.v1",
            "type": "immich_receipt_page",
            "receipts": [
                {
                    "schema_version": "stablenew.review-gateway-sync.v1",
                    "type": "immich_receipt",
                    "record_id": record["record_id"],
                    "item": {"library_id": library_id, "sha256": sha},
                    "status": "uploaded",
                    "album": "20261125_213000_portraits",
                    "at": "2026-11-28T10:00:00Z",
                    **extra,
                }
            ],
        }

    env.gateway.immich_page = receipt()
    gallery = lambda: next(  # noqa: E731
        lane for lane in _sections(env)["lanes"]["body"]["lanes"] if lane["id"] == "gallery"
    )
    assert gallery()["waiting"] == 1  # the lane album is not confirmed yet
    env.gateway.immich_page = receipt(lane_album="Portraits")
    env.ledger.set_meta({"immich_cursor": ""})
    env.sync.run_cycle()

    assert env.ledger.immich_lane_album(record["record_id"]) == "Portraits"
    finished = gallery()
    assert finished["count"] == 0


def test_a_lane_items_results_are_the_published_outputs_of_its_jobs(env, monkeypatch):
    _record, _row, sha = _decide(env, env.large, "keep", lane={"id": "clip"})
    facts = LedgerLaneFacts(
        env.ledger, env.root, lambda job: [str(env.small)] if job == "j" else []
    )
    small_id, small_sha = env.item(env.small)
    # The published row of the output is what the phone decides: stand in for a published clip.
    env.ledger.mark_published(
        small_id,
        "v",
        env.small.relative_to(env.root).as_posix(),
        small_sha,
        "video",
        "published",
        "2026-11-28T10:00:00Z",
    )
    [entry] = [e for e in env.applier.lanes.entries() if e.digest == sha]

    assert facts.results(entry, ["j"]) == [(small_sha, "clip")]
    assert facts.results(entry, ["other"]) == []

    # A recorded path is resolved once: a build asks for thousands of them, after every queued clip.
    monkeypatch.setattr(Path, "resolve", lambda *_a, **_k: pytest.fail("resolved again"))
    assert facts.results(entry, ["j"]) == [(small_sha, "clip")]


def test_a_jobs_outputs_are_read_from_the_repository_once_finished(env):
    calls = []
    result = {"metadata": {"video_primary_artifact": {"output_paths": ["a.mp4"]}}}

    def get_job(job_id):
        calls.append(job_id)
        return SimpleNamespace(result=result if job_id == "done" else None)

    repository = SimpleNamespace(get_job=get_job, get_job_model=lambda _job: None)
    read = job_outputs_reader(lambda: repository)

    from src.video.storyboard_import import recorded_output_paths

    expected = tuple(recorded_output_paths(result))
    assert tuple(read("done")) == expected and tuple(read("done")) == expected
    assert read("running") == () and read("running") == ()
    assert calls.count("running") == 2
    assert job_outputs_reader(lambda: None)("done") == ()
