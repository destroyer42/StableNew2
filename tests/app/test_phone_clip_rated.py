"""PC-RATINGS-LEFT: the ``clip_rated`` section: the rating that stands for each clip the phone has, from either side.
Hermetic: a ledger and a records file in a temporary folder; the clips are digests only."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control import clip_rated, sections
from src.app.review_gateway_store import SyncLedger
from src.learning.learning_record import LearningRecordWriter
from src.review.clip_review import parse_clip_review, save_clip_review
from tests.helpers.review_gateway_fakes import validate_def

NOON = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
ONE, TWO, SENT, ELSEWHERE = ("1" * 64, "2" * 64, "3" * 64, "4" * 64)


class World:
    def __init__(self, root: Path) -> None:
        self.records = root / "learning_records.jsonl"
        self.ledger = SyncLedger(root / "ledger.sqlite3")
        self.context = SimpleNamespace(records_path=self.records, ledger=self.ledger)
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.saves = 0

    def publish(self, digest: str, *, public: str = "", at: str = "2026-03-01T10:00:00Z") -> None:
        library_id = f"lib-{digest[:8]}"
        if public:
            self.ledger.set_public_digest(library_id, public, digest)
        self.ledger.mark_published(
            library_id, "v1", f"{library_id}.mp4", public or digest, "video", "published", at
        )

    def rate(self, digest: str, minute: int, *, source: str = "desk", **answers: str) -> None:
        self.saves += 1
        save_clip_review(
            LearningRecordWriter(self.records),
            parse_clip_review({"v": 1, **answers}),
            job_id=f"job-{digest[:4]}",
            artifact_sha256=digest,
            decision_record_id=f"{source}-{self.saves}",
            given_at=NOON + timedelta(minutes=minute),
        )

    def publisher(self, features: tuple[str, ...] = ("clip_rated",)) -> tuple[Any, Any]:
        sources = clip_rated.section_sources(self.context, sections.MAX_SECTION_BYTES - 1000)
        client = SimpleNamespace(
            features=features,
            send_catalog_section=lambda name, body: self.sent.append((name, body)) or True,
        )
        return sections.SectionPublisher(sources), client


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def test_the_rating_that_stands_is_said_in_the_phones_words_and_digest(world: World) -> None:
    world.publish(ONE)
    world.publish(TWO, public=SENT)
    world.rate(ONE, 0, source="phone", motion="good")
    world.rate(ONE, 1, motion="bad", action="partly")
    world.rate(TWO, 2, prompt="good")
    world.rate(TWO, 3)  # taken away
    world.rate(ELSEWHERE, 4, motion="good")  # a clip the phone does not have
    publisher, client = world.publisher()

    publisher.step(client, 0.0)

    [(name, payload)] = world.sent
    assert name == "clip_rated"
    assert payload["body"]["items"] == [
        {"sha256": SENT, "ratings": {}, "rated_at": "2026-03-01T12:03:00.000Z"},
        {
            "sha256": ONE,
            "ratings": {"motion": "bad", "action": "partly"},
            "rated_at": "2026-03-01T12:01:00.000Z",
        },
    ]
    validate_def("section_body_clip_rated", payload["body"])


def test_a_new_rating_or_clip_is_sent_at_once_and_nothing_new_is_not(world: World) -> None:
    world.publish(ONE)
    world.rate(ONE, 0, motion="good")
    publisher, client = world.publisher()
    publisher.step(client, 0.0)
    publisher.step(client, 1.0)
    assert len(world.sent) == 1

    world.rate(ONE, 1, motion="bad")
    publisher.step(client, 2.0)
    assert world.sent[-1][1]["body"]["items"][0]["ratings"] == {"motion": "bad"}

    world.rate(TWO, 2, motion="good")
    publisher.step(client, 3.0)
    world.publish(TWO, at="2026-03-01T13:00:00Z")
    publisher.step(client, 4.0)
    assert [entry["sha256"] for entry in world.sent[-1][1]["body"]["items"]] == [TWO, ONE]


def test_an_older_gateway_is_sent_none(world: World) -> None:
    world.publish(ONE)
    world.rate(ONE, 0, motion="good")
    publisher, client = world.publisher(features=())
    publisher.step(client, 0.0)
    assert world.sent == []


def test_the_clips_rated_last_are_kept_when_the_section_is_full(world: World) -> None:
    digests = [f"{index:064x}" for index in range(6)]
    for index, digest in enumerate(digests):
        world.rate(digest, index, motion="good")
    ratings = clip_rated.current_by_clip(world.records)

    cut = clip_rated.rated_section(ratings, lambda digest: digest, 500)

    kept = [entry["sha256"] for entry in cut.body["items"]]
    assert cut.truncated and 0 < len(kept) < 6 and kept == digests[::-1][: len(kept)]
    assert len(json.dumps(cut.body, separators=(",", ":"))) <= 500
