"""AUDIT-11: listing and the phone's lookups open a file again only when it changed."""

from __future__ import annotations

import builtins
import io
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from src.learning.discovered_review_models import (
    DiscoveredReviewExperiment,
    DiscoveredReviewItem,
)
from src.learning.discovered_review_store import DiscoveredReviewStore
from src.learning.experiment_store import LearningExperimentStore
from src.learning.learning_rating import current_ratings
from src.learning.library_status import ratings_by_experiment
from src.learning.phone_open import survey
from src.utils.file_cache import FileCache


@pytest.fixture
def reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[], list[str]]:
    """``reads()``: the names of the files under ``tmp_path`` opened for reading since the last call."""

    opened: list[str] = []
    real = io.open

    def spy(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if not isinstance(file, int) and not set(mode) & set("wax+"):
            path = Path(os.fsdecode(file))
            if path.is_relative_to(tmp_path):
                opened.append(path.relative_to(tmp_path).as_posix())
        return real(file, mode, *args, **kwargs)

    monkeypatch.setattr(io, "open", spy)
    monkeypatch.setattr(builtins, "open", spy)

    def take() -> list[str]:
        found = sorted(opened)
        opened.clear()
        return found

    return take


def _group(group_id: str, picture: Path) -> DiscoveredReviewExperiment:
    return DiscoveredReviewExperiment(
        group_id=group_id,
        display_name=group_id,
        stage="txt2img",
        prompt_hash="hash",
        items=[DiscoveredReviewItem(item_id="i1", artifact_path=str(picture))],
        created_at=f"2026-12-01T00:00:0{group_id[-1]}+00:00",
    )


def test_group_listing_reads_only_changed_files(tmp_path: Path, reads) -> None:
    picture = tmp_path / "a.png"
    picture.write_bytes(b"x")
    store = DiscoveredReviewStore(tmp_path)
    for group_id in ("g1", "g2"):
        store.save_group(_group(group_id, picture))
    reads()
    first = DiscoveredReviewStore(tmp_path).list_handles()
    assert len(reads()) == 4
    assert DiscoveredReviewStore(tmp_path).list_handles() == first and reads() == []
    assert store.list_group_ids() == {"g1", "g2"} and reads() == []

    # Changed by another program, added and removed.
    meta = tmp_path / "discovered_experiments" / "g1" / "meta.json"
    changed = json.loads(meta.read_text(encoding="utf-8")) | {"display_name": "renamed"}
    meta.write_text(json.dumps(changed), encoding="utf-8")
    store.save_group(_group("g3", picture))
    store.delete_group("g2")
    reads()
    handles = store.list_handles()
    assert [(h.group_id, h.display_name) for h in handles] == [("g1", "renamed"), ("g3", "g3")]
    assert reads() == [
        f"discovered_experiments/{name}"
        for name in ("g1/meta.json", "g3/items.json", "g3/meta.json")
    ]

    # Whether a picture is there is not cached.
    picture.unlink()
    assert [h.available_item_count for h in store.list_handles()] == [0, 0] and reads() == []


def _payload(experiment_id: str, note: str = "") -> dict[str, Any]:
    return {"current_experiment": {"experiment_id": experiment_id, "note": note}, "plan": []}


def test_sessions_and_names_are_read_only_when_changed(tmp_path: Path, reads) -> None:
    store = LearningExperimentStore(tmp_path)
    for identity in ("one", "two"):
        store.save_session(
            display_name=identity, payload=_payload(identity), experiment_id=identity
        )
    records = tmp_path / "records.jsonl"
    records.write_text("", encoding="utf-8")
    reads()
    first = survey(store, records)
    assert reads() == ["index.json", "one/session.json", "records.jsonl", "two/session.json"]
    assert survey(LearningExperimentStore(tmp_path), records) == first and reads() == []

    # A caller's edit of what it was given does not reach the next caller.
    store.load_session("one")["current_experiment"]["note"] = "scribble"
    assert store.load_session("one") == _payload("one") and reads() == []

    store.save_session(display_name="renamed", payload=_payload("one", "new"), experiment_id="one")
    reads()
    assert {h.display_name for h in store.list_handles()} == {"renamed", "two"}
    assert store.load_session("one") == _payload("one", "new")
    assert reads() == ["index.json", "one/session.json"]

    assert store.set_closure("one", {"note": "n"})
    assert store.load_session("one")["closure"] == {"note": "n"}
    session = tmp_path / "two" / "session.json"
    session.write_text(json.dumps(_payload("two", "elsewhere")), encoding="utf-8")
    assert store.load_session("two") == _payload("two", "elsewhere")
    session.unlink()
    assert store.load_session("two") is None


def _rating(experiment_id: str, image: str, score: int) -> str:
    metadata = {
        "record_kind": "learning_experiment_rating",
        "experiment_id": experiment_id,
        "job_id": "job",
        "image_path": image,
        "user_rating_raw": score,
    }
    return json.dumps({"metadata": metadata}) + "\n"


def test_ratings_are_read_only_when_the_log_changed(tmp_path: Path, reads) -> None:
    records = tmp_path / "records.jsonl"
    records.write_text(_rating("e", "a.png", 4), encoding="utf-8")
    reads()
    ratings_by_experiment(records)["e"]["a.png"] = 1  # the caller's own copy
    current_ratings(records, "e")["a.png"] = 1
    assert reads() == ["records.jsonl", "records.jsonl"]
    assert ratings_by_experiment(records) == {"e": {"a.png": 4}}
    assert current_ratings(records, "e") == {"a.png": 4}
    assert reads() == []

    with records.open("a", encoding="utf-8") as stream:
        stream.write(_rating("e", "b.png", 2))
    assert ratings_by_experiment(records) == {"e": {"a.png": 4, "b.png": 2}}
    assert current_ratings(records, "e") == {"a.png": 4, "b.png": 2}
    records.unlink()
    assert ratings_by_experiment(records) == {} and current_ratings(records, "e") == {}


def test_a_write_is_seen_even_when_size_and_time_are_unchanged(tmp_path: Path) -> None:
    path = tmp_path / "f"
    cache = FileCache()
    path.write_text("a", encoding="utf-8")
    stamp = path.stat()
    assert cache.read(path, path.read_text) == "a"
    path.write_text("b", encoding="utf-8")
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert cache.read(path, path.read_text) == "a"
    cache.forget(path)
    assert cache.read(path, path.read_text) == "b"

    # A write while the file is being read: what was read is returned but not kept.
    def overtaken() -> str:
        cache.forget(path)
        return "old"

    cache.forget(path)
    assert cache.read(path, overtaken) == "old" and cache.read(path, path.read_text) == "b"
