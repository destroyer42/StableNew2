"""MOTION-SCENE-1: the saved motion scenes beside the Motion Library (no media, no GPU)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from src.video.motion_library.scenes import (
    SCENES_NAME,
    MotionScene,
    MotionSceneError,
    MotionSceneStore,
    ScenePart,
)
from src.video.motion_library.store import (
    LibraryCorruptError,
    LibraryRootError,
    LibraryVersionError,
)

PART = ScenePart(sha256="a" * 64, frames=81, fps=16.0, words="walks to the window")
PARTS = (PART, replace(PART, sha256="b" * 64, start_frame=4, frames=77, join_blend_frames=3))


def _store(tmp_path: Path) -> MotionSceneStore:
    return MotionSceneStore(tmp_path / "library")


def test_a_scene_round_trips_in_order_without_a_path_or_a_picture(tmp_path: Path) -> None:
    saved = _store(tmp_path).save("  Window walk ", PARTS)

    assert _store(tmp_path).scenes() == (saved,)
    assert saved.name == "Window walk"
    assert _store(tmp_path).require(saved.scene_id).parts == PARTS
    raw = json.loads((tmp_path / "library" / SCENES_NAME).read_text(encoding="utf-8"))
    assert set(raw["scenes"][0]) == {"scene_id", "name", "created_at", "parts"}
    assert set(raw["scenes"][0]["parts"][0]) == {
        "sha256",
        "start_frame",
        "frames",
        "fps",
        "words",
        "join_blend_frames",
    }


@pytest.mark.parametrize(
    ("name", "parts", "words"),
    [
        ("", PARTS, "needs a name"),
        ("One", (PART,), "two or more parts"),
        ("Bad", (PART, replace(PART, sha256="x")), "SHA-256"),
        ("Bad", (PART, replace(PART, frames=0)), "frames"),
        ("Bad", (PART, replace(PART, fps=float("nan"))), "frame rate"),
        ("Bad", (PART, replace(PART, join_blend_frames=9)), "join blend"),
    ],
)
def test_a_scene_that_cannot_run_is_not_saved(
    tmp_path: Path, name: str, parts: tuple[ScenePart, ...], words: str
) -> None:
    with pytest.raises(MotionSceneError, match=words):
        _store(tmp_path).save(name, parts)
    assert not (tmp_path / "library" / SCENES_NAME).exists()


def test_records_this_version_cannot_read_are_kept(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first = store.save("First", PARTS)
    path = tmp_path / "library" / SCENES_NAME
    raw = json.loads(path.read_text(encoding="utf-8"))
    newer = {**raw["scenes"][0], "scene_id": "later", "camera": "orbit"}
    raw["scenes"].append(newer)
    raw["note"] = "kept"
    path.write_text(json.dumps(raw), encoding="utf-8")

    assert store.scenes() == (first,)
    with pytest.raises(MotionSceneError, match="newer StableNew"):
        store.require("later")
    store.save("Second", PARTS)
    after = json.loads(path.read_text(encoding="utf-8"))
    assert after["unparsed"] == [newer]
    assert after["note"] == "kept"
    assert [item["name"] for item in after["scenes"]] == ["First", "Second"]
    with pytest.raises(MotionSceneError, match="newer StableNew"):
        store.require("later")


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("{", LibraryCorruptError),
        ('{"schema": "other", "version": 1}', LibraryCorruptError),
        (
            '{"schema": "stablenew.motion-scenes", "version": 99, "scenes": []}',
            LibraryVersionError,
        ),
    ],
)
def test_a_file_it_cannot_read_is_left_untouched(
    tmp_path: Path, text: str, error: type[Exception]
) -> None:
    path = tmp_path / "library" / SCENES_NAME
    path.parent.mkdir()
    path.write_text(text, encoding="utf-8")
    with pytest.raises(error):
        _store(tmp_path).save("New", PARTS)
    assert path.read_text(encoding="utf-8") == text


def test_a_failed_write_keeps_the_scenes_before_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    first = store.save("First", PARTS)

    def fails(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("src.video.motion_library.scenes.atomic_write_json", fails)
    with pytest.raises(OSError, match="disk full"):
        store.save("Second", PARTS)
    assert store.scenes() == (first,)


def test_the_folder_must_be_absolute_and_outside_a_repository(tmp_path: Path) -> None:
    with pytest.raises(LibraryRootError):
        MotionSceneStore("library")
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    with pytest.raises(LibraryRootError):
        MotionSceneStore(tmp_path / "repo" / "library")


def test_a_scene_reads_only_its_own_shape() -> None:
    with pytest.raises(MotionSceneError):
        MotionScene.from_dict({"scene_id": "x"})
