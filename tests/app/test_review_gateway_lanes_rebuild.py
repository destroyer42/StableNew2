"""SYNC-SPEED-3 (1): the lanes section is built again only when what it is made from changed (hermetic)."""

from __future__ import annotations

import pytest

from src.app import review_gateway_lanes
from src.app.review_gateway_lanes import (
    LANES_MAX_AGE_SECONDS,
    LedgerLaneFacts,
    lane_section_sources,
)
from src.review.review_lists import default_lists
from tests.app.test_review_gateway_sync import Env


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    environment.publish_all()
    environment.pair()
    yield environment
    environment.applier.lanes.close()
    environment.close()


@pytest.fixture
def lanes(env, monkeypatch):
    """The lanes source, and how many times its documents were built."""

    built: list[int] = []
    real = review_gateway_lanes.lane_documents

    def counting(*args, **kwargs):
        built.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(review_gateway_lanes, "lane_documents", counting)
    clock = Clock()
    facts = LedgerLaneFacts(env.ledger, env.root)
    facts.lane_hold = True
    source = lane_section_sources(
        env.applier.lanes, env.records, facts, default_lists, timer=clock
    )[1]

    class Handle:
        def build(self):
            return source.build()

        count = property(lambda self: len(built))
        tick = clock

    return Handle()


def _keep(env, path, **members):
    library_id, sha = env.item(path)
    record = env.gateway.decide(library_id, sha, "keep", **members)
    env.sync.run_cycle()
    assert env.ack(record)["outcome"] == "applied"
    return library_id, sha


def test_an_unchanged_refresh_builds_nothing(env, lanes):
    _keep(env, env.large, lane={"id": "rework", "action": "fix_hands"})

    first = lanes.build()
    assert lanes.count == 1
    for _ in range(5):
        assert lanes.build() is first  # the very sections, not a rebuilt copy
    assert lanes.count == 1


def test_a_decision_builds_the_lanes_again(env, lanes):
    _keep(env, env.large, lane={"id": "rework"})
    lanes.build()
    _keep(env, env.small, lane={"id": "gallery"})

    sections = {section.name: section for section in lanes.build()}

    assert lanes.count == 2
    counts = {lane["id"]: lane["count"] for lane in sections["lanes"].body["lanes"]}
    assert counts["rework"] == 1 and counts["gallery"] == 1


def test_a_publish_row_for_a_lane_item_builds_the_lanes_again_and_one_for_another_file_does_not(
    env, lanes
):
    library_id, sha = _keep(env, env.large, lane={"id": "rework"})
    lanes.build()

    env.ledger.mark_published(
        "some-other-item",
        "v",
        "elsewhere/a.png",
        "f" * 64,
        "image",
        "published",
        "2026-12-04T01:00:00Z",
    )
    env.ledger.mark_missing([("temp-item", "v", "tmp/b.png", "image")], "2026-12-04T01:00:00Z")
    lanes.build()
    assert lanes.count == 1  # nothing the lanes look at was written

    row = env.ledger.published(library_id)
    env.ledger.mark_published(
        library_id,
        row["version"],
        row["rel_path"],
        row["sha256"],
        row["kind"],
        "published",
        "2026-12-04T02:00:00Z",
    )
    lanes.build()
    assert lanes.count == 2


def test_a_deleted_publish_row_builds_the_lanes_again(env, lanes):
    _keep(env, env.large, lane={"id": "rework"})
    lanes.build()
    env.ledger.mark_published(
        "gone-soon", "v", "x/y.png", "e" * 64, "image", "frame", "2026-12-04T01:00:00Z"
    )
    with env.ledger._transaction() as db:
        db.execute("DELETE FROM published WHERE library_id = 'gone-soon'")

    lanes.build()

    assert lanes.count == 2


def test_the_lanes_are_built_again_after_a_while_whatever_the_inputs_say(env, lanes):
    _keep(env, env.large, lane={"id": "rework"})
    lanes.build()
    lanes.tick.now += LANES_MAX_AGE_SECONDS - 1
    lanes.build()
    assert lanes.count == 1

    lanes.tick.now += 2
    lanes.build()
    assert lanes.count == 2


def test_a_change_to_the_evidence_builds_the_lanes_again(env, lanes):
    _keep(env, env.large, lane={"id": "rework"})
    lanes.build()
    with open(env.records, "ab") as stream:
        stream.write(b'{"metadata": {"source": "something_else"}}\n')

    lanes.build()

    assert lanes.count == 2


def test_a_ledger_that_cannot_say_what_changed_keeps_nothing(env, monkeypatch):
    built: list[int] = []
    real = review_gateway_lanes.lane_documents
    monkeypatch.setattr(
        review_gateway_lanes,
        "lane_documents",
        lambda *a, **k: built.append(1) or real(*a, **k),
    )

    class Plain:
        """A ledger without ``lane_revision``."""

        def __getattr__(self, name):
            if name in ("lane_revision", "lane_watch"):
                raise AttributeError(name)
            return getattr(env.ledger, name)

    facts = LedgerLaneFacts(Plain(), env.root)
    source = lane_section_sources(env.applier.lanes, env.records, facts, default_lists)[1]
    source.build()
    source.build()

    assert len(built) == 2
