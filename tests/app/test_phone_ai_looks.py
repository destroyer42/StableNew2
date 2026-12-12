"""AI-AUTO-LOOK (SR200-7): the ``ai_looks`` section the PC publishes: what it names for each picture, what stays hidden,
when it is read and sent, and what happens when the records cannot be read. Hermetic: a ledger, a records file and
invented pictures in a temporary folder."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.app.phone_control import ai_looks as section_module
from src.app.phone_control import sections
from src.app.review_gateway_store import SyncLedger
from src.learning.learning_record import LearningRecordWriter
from src.review.ai_looks import (
    ARM_DEFAULT,
    AiLook,
    LookIndex,
    append_look,
    is_held_back,
)
from src.review.review_evidence import save_disposition

AT = "2026-03-01T10:{:02d}:00Z"


def picture(folder: Path, name: str, *, held: bool = False) -> tuple[Path, str]:
    """A small neutral picture whose digest is, or is not, in the held-back quarter."""

    seed = hashlib.sha256(name.encode()).digest()[0]
    for step in range(256):
        path = folder / f"{name}.png"
        Image.new("RGB", (16, 16), (seed, step, 120)).save(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if is_held_back(digest) is held:
            return path, digest
    raise AssertionError("no such picture")


def look(digest: str, outcome: str = "suggestion", **more: Any) -> AiLook:
    answer = {
        "verdict": "defective",
        "findings": (("Hands", "bottom_right"),),
        "subject_count": "1",
    }
    if outcome != "suggestion":
        answer = {}
    return AiLook(
        file_sha256=digest,
        arm=ARM_DEFAULT,
        model_name="qwen3-vl:8b",
        model_digest="c" * 64,
        outcome=outcome,
        latency_ms=5200,
        looked_at="2026-03-01T09:00:00.000006",
        **{**answer, **more},
    )


class World:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.records = root / "learning_records.jsonl"
        self.ledger = SyncLedger(root / "ledger.sqlite3")
        self.context = SimpleNamespace(records_path=self.records, ledger=self.ledger)
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.minute = 0

    def publish(self, digest: str, *, public: str = "") -> str:
        """The picture as the publisher records it: the public digest first, then the publish row."""

        self.minute += 1
        library_id = f"lib-{self.minute:04d}"
        if public:
            self.ledger.set_public_digest(library_id, public, digest)
        self.ledger.mark_published(
            library_id,
            "v1",
            f"{library_id}.png",
            public or digest,
            "image",
            "published",
            AT.format(self.minute),
        )
        return public or digest

    def publisher(self, features: tuple[str, ...] = ("ai_looks",)) -> tuple[Any, Any]:
        sources = section_module.section_sources(self.context, sections.MAX_SECTION_BYTES - 1000)
        client = SimpleNamespace(
            features=features,
            send_catalog_section=lambda name, body: self.sent.append((name, body)) or True,
        )
        return sections.SectionPublisher(sources), client

    def built(self) -> dict[str, dict[str, Any]]:
        publisher, client = self.publisher()
        publisher.step(client, 0.0)
        name, payload = self.sent[-1]
        assert name == "ai_looks"
        return {entry["sha256"]: entry for entry in payload["body"]["items"]}


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def test_each_state_is_named_in_closed_values_and_a_picture_never_looked_at_is_left_out(
    world: World,
) -> None:
    _, faulty = picture(world.root, "faulty")
    _, clean = picture(world.root, "clean")
    _, refused = picture(world.root, "refused")
    _, unseen = picture(world.root, "unseen")
    _, hidden = picture(world.root, "hidden", held=True)
    _, hidden_refused = picture(world.root, "hidden_refused", held=True)
    for digest in (faulty, clean, refused, unseen, hidden, hidden_refused):
        world.publish(digest)
    append_look(world.records, look(faulty))
    append_look(world.records, look(clean, verdict="clean", findings=(), subject_count=""))
    append_look(world.records, look(refused, "declined"))
    append_look(world.records, look(hidden))
    append_look(world.records, look(hidden_refused, "declined"))

    found = world.built()

    assert found[faulty] == {
        "sha256": faulty,
        "status": "suggestion",
        "verdict": "defective",
        "findings": [{"category": "Hands", "region": "bottom_right"}],
        "subject_count": "1",
        "looked_at": "2026-03-01T09:00:00.000Z",
    }
    assert found[clean]["verdict"] == "clean" and found[clean]["findings"] == []
    assert "subject_count" not in found[clean]
    assert found[refused] == {"sha256": refused, "status": "no_suggestion", "reason": "declined"}
    # A hidden one says nothing, not even whether there was an answer.
    for digest in (hidden, hidden_refused):
        assert found[digest] == {"sha256": digest, "status": "held_back"}
    assert unseen not in found
    text = json.dumps(world.sent[-1][1]["body"])
    for secret in ("qwen", "lib-", ".png", str(world.root.name)):
        assert secret not in text


def test_a_hidden_answer_shows_once_the_owner_rates_the_picture(world: World) -> None:
    path, digest = picture(world.root, "waiting", held=True)
    world.publish(digest)
    append_look(world.records, look(digest))
    publisher, client = world.publisher()
    publisher.step(client, 0.0)

    writer = LearningRecordWriter(world.records)
    save_disposition(writer, image_path=path, disposition="hold")  # "Later" is not a rating
    publisher.step(client, 1.0)
    assert [body["body"]["items"][0]["status"] for _, body in world.sent] == ["held_back"]

    save_disposition(writer, image_path=path, disposition="retain")
    publisher.step(client, 2.0)  # the records moved, so it is built at once
    assert world.sent[-1][1]["body"]["items"][0]["findings"] == [
        {"category": "Hands", "region": "bottom_right"}
    ]


def test_the_phone_knows_a_picture_by_the_digest_it_was_sent(world: World) -> None:
    _, digest = picture(world.root, "copied")
    sent_as = "a" * 64
    world.publish(digest, public=sent_as)
    append_look(world.records, look(digest))

    assert list(world.built()) == [sent_as]


def test_newest_first_and_cut_to_the_size_of_a_section(world: World) -> None:
    pictures = []
    for index in range(5):
        _, digest = picture(world.root, f"row{index}")
        pictures.append(world.publish(digest))
        append_look(world.records, look(digest))
    index = LookIndex.read(world.records)
    newest = world.ledger.newest_images(10)
    assert [sent for sent, _ in newest] == pictures[::-1]

    whole = section_module.looks_section(newest, index, 10_000)
    assert [entry["sha256"] for entry in whole.body["items"]] == pictures[::-1]
    assert not whole.truncated

    cut = section_module.looks_section(newest, index, 600)
    kept = [entry["sha256"] for entry in cut.body["items"]]
    assert cut.truncated and 0 < len(kept) < 5 and kept == pictures[::-1][: len(kept)]
    assert len(json.dumps(cut.body, separators=(",", ":"))) <= 600


def test_an_older_gateway_is_sent_none_and_nothing_is_read(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, digest = picture(world.root, "older")
    world.publish(digest)
    append_look(world.records, look(digest))
    monkeypatch.setattr(LookIndex, "read", lambda *_: pytest.fail("read for an older gateway"))
    publisher, client = world.publisher(features=("catalog_sections",))

    publisher.step(client, 0.0)

    assert world.sent == []


def test_nothing_is_read_again_until_the_records_or_the_published_list_change(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, first = picture(world.root, "first")
    _, second = picture(world.root, "second")
    world.publish(first)
    append_look(world.records, look(first))
    append_look(world.records, look(second))
    reads: list[Any] = []
    real = LookIndex.read
    monkeypatch.setattr(LookIndex, "read", lambda path: reads.append(path) or real(path))
    publisher, client = world.publisher()

    for now in (0.0, 1.0, 120.0, 900.0):
        publisher.step(client, now)
    assert len(reads) == 1

    world.publish(second)
    publisher.step(client, 901.0)
    assert len(reads) == 2
    assert [entry["sha256"] for entry in world.sent[-1][1]["body"]["items"]] == [second, first]


def test_records_that_cannot_be_read_send_nothing_so_the_last_section_stays(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, digest = picture(world.root, "kept")
    world.publish(digest)
    append_look(world.records, look(digest))
    publisher, client = world.publisher()
    publisher.step(client, 0.0)
    assert len(world.sent) == 1

    def unreadable(path: Path) -> LookIndex:
        raise OSError("in use")

    real = LookIndex.read
    monkeypatch.setattr(LookIndex, "read", unreadable)
    append_look(world.records, look("b" * 64))
    publisher.step(client, 1.0)
    publisher.step(client, 1000.0)  # even when the last one is due to be sent again
    assert len(world.sent) == 1, "not known now is not 'nothing to say'"

    monkeypatch.setattr(LookIndex, "read", real)
    publisher.step(client, 2000.0)
    assert world.sent[-1][1]["body"]["items"][0]["sha256"] == digest


def test_without_a_ledger_nothing_is_due_or_built(world: World) -> None:
    context = SimpleNamespace(records_path=world.records, ledger=None)

    (source,) = section_module.section_sources(context, 1000)

    assert source.due is not None
    assert source.due() is False
    assert source.build() == ()


def test_the_section_is_among_the_ones_the_pc_publishes(world: World) -> None:
    features = {source.feature for source in section_module.section_sources(world.context, 1000)}
    assert features == {"ai_looks"}
    assert section_module.AI_LOOKS_FEATURE == "ai_looks"
