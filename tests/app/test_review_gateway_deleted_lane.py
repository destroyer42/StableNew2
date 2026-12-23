"""DELETE-OWN-LANE on the PC: the "Deleted" lane, its notes and the copies sent for it (hermetic)."""

from __future__ import annotations

import json
import logging
from threading import Event
from types import SimpleNamespace

import pytest

from src.app.review_gateway_deleted import COPIES_META, DeletedCopies
from src.app.review_gateway_lanes import (
    DELETED_FEATURE,
    LaneSections,
    LedgerLaneFacts,
    lane_section_sources,
)
from src.learning.decision_rates import read_current_decisions
from src.review.review_evidence import REVIEW_REASON_NOTE, REVIEW_REASONS
from src.review.review_lists import default_lists
from tests.app.test_review_gateway_sync import Env

OLD = ["catalog_sections", "review_lanes", "lane_hold"]
NEW = [*OLD, DELETED_FEATURE]
GROUP = "0123456789abcdef"


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    environment.publish_all()
    environment.pair()
    environment.gateway.features = NEW
    facts = LedgerLaneFacts(environment.ledger, environment.root)
    environment.sync._lane_sections = LaneSections(
        lane_section_sources(
            environment.applier.lanes, environment.records, facts, lambda: default_lists()
        ),
        facts,
    )
    yield environment
    environment.applier.lanes.close()
    environment.close()


def decide(env, path, verdict="delete", **members):
    library_id, sha = env.item(path)
    record = env.gateway.decide(library_id, sha, verdict, **members)
    env.sync.run_cycle()
    assert env.ack(record)["outcome"] == "applied"
    return library_id, sha


def sections(env) -> dict[str, dict]:
    env.sync._lane_sections.forget()
    env.gateway.sections.clear()
    env.sync.run_cycle()
    return {section["name"]: section["body"] for section in env.gateway.sections}


def deleted(env) -> list[dict]:
    lanes = {lane["id"]: lane for lane in sections(env)["lanes"]["lanes"]}
    assert lanes["deleted"]["count"] == len(lanes["deleted"]["items"])
    return lanes["deleted"]["items"]


def note_of(env, path, sha) -> str:
    return env.disposition(path, sha)["metadata"].get(REVIEW_REASON_NOTE, "")


def test_a_deleted_picture_is_listed_with_its_reasons_and_note(env):
    library_id, sha = decide(env, env.large, reasons=["hands"], note="Six fingers")

    [item] = deleted(env)

    assert (item["library_id"], item["sha256"], item["state"]) == (library_id, sha, "waiting")
    assert item["reasons"] == ["hands"] and item["note"] == "Six fingers"
    assert "deleted" in {lane["id"] for lane in sections(env)["review_lists"]["lanes"]}


def test_the_newest_delete_comes_first(env):
    first, _ = decide(env, env.large)
    second, _ = decide(env, env.small)

    index = env.applier.lanes
    assert [entry.library_id for entry in index.deleted()] == [second, first]
    assert [entry.library_id for entry in index.deleted(1)] == [second]


def test_an_older_gateway_is_sent_no_note_and_no_deleted_lane(env):
    env.gateway.features = OLD
    decide(env, env.large, note="Six fingers")

    sent = sections(env)

    assert "deleted" not in {lane["id"] for lane in sent["lanes"]["lanes"]}
    assert "deleted" not in {lane["id"] for lane in sent["review_lists"]["lanes"]}
    assert "Six fingers" not in json.dumps(sent)
    assert env.ledger.get_meta(COPIES_META) == ""


def test_a_gateway_that_learns_it_is_sent_the_lane_at_once(env):
    env.gateway.features = OLD
    decide(env, env.large)
    sections(env)

    env.gateway.features = NEW

    assert len(deleted(env)) == 1


def test_a_restored_item_leaves_the_lane(env):
    decide(env, env.large, reasons=["hands"])

    decide(env, env.large, "keep")

    assert env.large.exists() and deleted(env) == []


def test_an_item_gone_from_the_archive_leaves_the_lane(env, monkeypatch):
    monkeypatch.setattr("src.app.review_gateway_lanes.LANES_MAX_AGE_SECONDS", 0)  # its next build
    decide(env, env.large)
    [archived] = (env.root / "_archive").rglob("*.png")
    archived.unlink()

    assert deleted(env) == []


def test_a_stage_version_set_aside_is_not_a_dislike(env):
    decide(env, env.large, pair={"group": GROUP, "role": "superseded"})

    assert deleted(env) == []


def test_a_later_delete_without_a_note_keeps_the_saved_one(env):
    _id, sha = decide(env, env.large, reasons=["hands"], note="Six fingers")

    decide(env, env.large, reasons=["hands", "face"])

    row = env.disposition(env.large, sha)
    assert row["metadata"][REVIEW_REASONS] == ["hands", "face"]
    assert note_of(env, env.large, sha) == "Six fingers"
    assert deleted(env)[0]["note"] == "Six fingers"


def test_only_an_empty_note_clears_it(env):
    _id, sha = decide(env, env.large, note="Six fingers")

    decide(env, env.large, note="")

    assert note_of(env, env.large, sha) == ""
    assert "note" not in deleted(env)[0]


def test_a_changed_delete_keeps_its_place_and_counts_once(env):
    decide(env, env.large)
    [before] = env.applier.lanes.deleted()

    decide(env, env.large, reasons=["face"], note="odd eyes")

    [after] = env.applier.lanes.deleted()
    assert after.since == before.since and after.reasons == ("face",)
    assert len(read_current_decisions(env.records)) == 1


def test_a_replay_of_the_evidence_makes_the_same_lane(env):
    decide(env, env.large, reasons=["hands"], note="Six fingers")
    decide(env, env.small)
    decide(env, env.small, "keep")
    before = env.applier.lanes.deleted()

    env.applier.lanes.rebuild(env.records)

    assert env.applier.lanes.deleted() == before and len(before) == 1


def test_the_note_is_not_logged(env, caplog):
    caplog.set_level(logging.DEBUG)
    decide(env, env.large, note="private words")
    sections(env)

    assert "private words" not in caplog.text


# -- the copies ------------------------------------------------------------------------------------------------------


def test_the_copy_is_sent_again_under_the_same_id_and_digest(env):
    library_id, sha = decide(env, env.large)
    env.gateway.media.clear()
    env.gateway.manifests.clear()
    env.ledger.set_meta({COPIES_META: ""})

    sections(env)

    manifest = env.gateway.manifests[library_id]
    assert manifest["item"] == {"library_id": library_id, "sha256": sha}
    assert {"original", "thumb_320", "preview_1080"} <= set(manifest["media"])
    assert sha in env.gateway.media
    assert json.loads(env.ledger.get_meta(COPIES_META)) == [[library_id, sha]]


def test_a_copy_known_to_be_there_is_not_sent_again(env):
    library_id, _sha = decide(env, env.large)
    sections(env)
    env.gateway.manifests.clear()

    sections(env)

    assert library_id not in env.gateway.manifests


def listed(*names):
    entry = SimpleNamespace(image_path="C:/out/a.png", digest="d" * 64)
    return [(entry, (name, "b" * 64)) for name in names]


class Copies:
    def __init__(self, monkeypatch, tmp_path, answers=None):
        monkeypatch.setattr("src.app.review_gateway_deleted.archived_file", lambda *_: tmp_path)
        monkeypatch.setattr("src.app.review_gateway_deleted.send_archived", self.send_archived)
        self.meta: dict[str, str] = {}
        self.sent: list[str] = []
        self.now = 0.0
        self.answers = answers or {}
        ledger = SimpleNamespace(
            get_meta=lambda key: self.meta.get(key, ""), set_meta=self.meta.update
        )
        self.copies = DeletedCopies(ledger, tmp_path, timer=lambda: self.now)

    def send_archived(self, _publisher, _client, ref, _digest, _path, _cancel) -> bool:
        self.sent.append(ref[0])
        return self.answers.get(ref[0], True)

    def step(self, *names):
        self.copies.step(None, self, listed(*names), Event())


def test_one_copy_goes_a_cycle_and_a_failed_one_holds_up_nothing(monkeypatch, tmp_path):
    rig = Copies(monkeypatch, tmp_path, {"a": False})

    for _ in range(4):
        rig.step("a", "b", "c")
    assert rig.sent == ["a", "b", "c"]
    rig.now = 601.0
    rig.step("a", "b", "c")

    assert rig.sent == ["a", "b", "c", "a"]


def test_an_item_that_left_the_lane_and_came_back_is_sent_again(monkeypatch, tmp_path):
    rig = Copies(monkeypatch, tmp_path)
    rig.step("a")
    rig.step()

    rig.step("a")

    assert rig.sent == ["a", "a"]


def test_nothing_is_sent_while_a_job_runs(env):
    decide(env, env.large)
    env.gateway.manifests.clear()
    env.ledger.set_meta({COPIES_META: ""})
    env.sync._busy = lambda: True

    sections(env)

    assert env.ledger.get_meta(COPIES_META) == ""
