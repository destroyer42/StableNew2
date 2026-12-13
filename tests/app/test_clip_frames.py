"""OUTPUT-INDEX-FRAMES: a clip's frames are not indexed, and none is sent to the phone while the clip is being made
(hermetic: temporary roots, synthetic files)."""

from __future__ import annotations

import json
import os
from datetime import timedelta
from pathlib import Path

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from src.app import site_library_reconcile
from src.app.clip_frames import is_unrecorded_run_frame, recorded_frames
from src.app.site_library_reconcile import Reconciliation
from src.app.site_output_library import LibraryItem
from tests.app.test_review_gateway_sources import absolute, publish, state, write_manifest
from tests.app.test_review_gateway_sync import RUN, Env
from tests.app.test_site_library_incremental_scan import Library

RUN_A = "Pipeline/run_a"
#: What ComfyUI's ``SaveImage`` writes into every frame it saves.
GRAPH = json.dumps({"1": {"class_type": "UNETLoader", "inputs": {}}})


# -- the index ------------------------------------------------------------------------------------------------------


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setattr(Reconciliation, "_stable", lambda *_args: True)
    return Library(tmp_path)


def manifest(library, folder: str, name: str, **payload) -> Path:
    path = library.root / folder / "manifests" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def clip(library, folder: str, *frames: str, poster: str = "") -> None:
    """A finished clip: its movie, and the manifest listing its frames as recorded, with full paths."""

    (library.root / folder).mkdir(parents=True, exist_ok=True)
    (library.root / folder / "movie.mp4").write_bytes(b"x")
    manifest(
        library,
        folder,
        "movie",
        video_path=str(library.root / folder / "movie.mp4"),
        frame_paths=[str(library.root / folder / name) for name in frames],
        thumbnail_path=str(library.root / folder / poster) if poster else None,
    )


def in_folder(library, folder: str) -> set[str]:
    return {path.rsplit("/", 1)[1] for path in library.paths() if path.startswith(folder + "/")}


def test_a_scan_leaves_out_the_frames_of_a_run_that_recorded_nothing_and_keeps_a_batch(library):
    """OUTPUT-INDEX-OLD-FRAMES: eight runs of 2026-11-29 have an empty manifests folder."""

    run, batch = "Reprocess/20261129_005619_clip", "Reprocess/20261129_201402_batch"
    frame = "wan_a14b_e4acedc8db85674e078cda7448c7b641_00001_.png"
    library.add(f"{run}/{frame}")
    library.add(f"{batch}/01-1_txt2img_model_a1b2.png")
    library.add(f"{batch}/wan_a14b_{'0' * 32}_00001_.png")
    (library.root / run / "manifests").mkdir()

    assert library.inventory(full=True) == "complete"

    assert in_folder(library, run) == set()
    assert in_folder(library, batch) == {
        "01-1_txt2img_model_a1b2.png",
        f"wan_a14b_{'0' * 32}_00001_.png",
    }
    assert is_unrecorded_run_frame(frame.upper())
    assert not is_unrecorded_run_frame(frame.replace("_00001_", "_copy"))


def test_a_scan_leaves_out_the_frames_and_poster_of_a_clip_and_keeps_the_pictures(library):
    for name in ("f_00001_.png", "f_00002_.png", "poster.png", "portrait.png"):
        library.add(f"{RUN_A}/{name}")
    clip(library, RUN_A, "f_00001_.png", "F_00002_.PNG", poster="poster.png")

    assert library.inventory(full=True) == "complete"

    assert in_folder(library, RUN_A) == {
        "img0.png",
        "img1.png",
        "img2.png",
        "portrait.png",
        "movie.mp4",
    }


def test_every_image_under_movie_clips_is_a_frame_and_the_movies_are_indexed(library):
    library.add("movie_clips/a/frame_000001.png")
    library.add("movie_clips/a/deeper/still.png")
    (library.root / "movie_clips/a/movie.mp4").write_bytes(b"x")

    assert library.inventory(full=True) == "complete"

    assert {path for path in library.paths() if path.startswith("movie_clips/")} == {
        "movie_clips/a/movie.mp4",
    }


@pytest.mark.parametrize("manifests_already", [False, True])
def test_frames_indexed_before_their_clip_was_recorded_are_dropped(library, manifests_already):
    library.add(f"{RUN_A}/f_00001_.png")
    if manifests_already:
        kept = manifest(library, RUN_A, "img0", generation={})
        os.utime(kept.parent, (1_000_000, 1_000_000))
    assert library.inventory(full=True) == "complete"
    assert "f_00001_.png" in in_folder(library, RUN_A)

    clip(library, RUN_A, "f_00001_.png")
    assert library.inventory(full=False) == "complete"

    assert in_folder(library, RUN_A) == {"img0.png", "img1.png", "img2.png", "movie.mp4"}


def test_only_a_video_manifest_leaves_a_picture_out_and_an_unreadable_one_leaves_none(library):
    manifest(library, RUN_A, "stage", frame_paths=[str(library.root / RUN_A / "img0.png")])
    manifest(library, RUN_A, "broken", video_path="x").write_text("{", encoding="utf-8")

    assert library.inventory(full=True) == "complete"

    assert {"img0.png", "img1.png", "img2.png"} <= in_folder(library, RUN_A)


def test_a_scan_does_not_open_the_records_of_pictures(library, monkeypatch):
    for number in range(3):
        manifest(library, RUN_A, f"img{number}", generation={})
        manifest(library, RUN_A, f"img{number}.prompt_optimizer_v3", schema="x")
    manifest(library, "Pipeline/run_b", "txt2img_of_a_deleted_picture", generation={})
    clip(library, RUN_A)
    opened: list[str] = []
    real = site_library_reconcile.open_scoped

    def counted(root, path):
        opened.append(path.name)
        return real(root, path)

    monkeypatch.setattr(site_library_reconcile, "open_scoped", counted)

    assert library.inventory(full=True) == "complete"

    assert opened == ["movie.json"]


def test_the_frame_names_of_a_manifest():
    found = recorded_frames(
        {
            "video_path": "movie.mp4",
            "frame_paths": [r"C:\out\run\A_00001_.png"],
            "artifact": {"thumbnail_path": "out/run/Poster.png"},
        }
    )

    assert found == {"a_00001_.png", "poster.png"}
    assert recorded_frames({"frame_paths": ["a.png"]}) == set()


# -- the publisher, while the clip is being made --------------------------------------------------------------------


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    environment.large.unlink()
    environment.small.unlink()
    yield environment
    environment.close()


def comfy_frame(env, name: str, *, minutes_old: float = 0) -> LibraryItem:
    """A frame as ComfyUI saves it, described by the index's own reader."""

    path = env.root / RUN / name
    text = PngInfo()
    text.add_text("prompt", GRAPH)
    Image.new("RGB", (64, 48), "#224466").save(path, pnginfo=text)
    if minutes_old:
        then = path.stat().st_mtime - timedelta(minutes=minutes_old).total_seconds()
        os.utime(path, (then, then))
    found = path.stat()
    basic = LibraryItem(
        f"{RUN}/{name}",
        "image/png",
        (found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns, found.st_ctime_ns),
    )
    item = env.library._metadata(path, basic)
    assert item.provenance == "legacy"  # the workflow reads as an old prompt
    return item


def test_a_frame_with_comfys_workflow_waits_for_its_manifest(env, monkeypatch):
    frame = comfy_frame(env, "A14B_00081_.png")

    result = publish(env, monkeypatch, frame, hold_unlabelled_video=True)
    assert state(env, frame) is None and result.pending == 1

    write_manifest(
        env,
        RUN,
        video_path=absolute(env, RUN, "clip.mp4"),
        frame_paths=[absolute(env, RUN, "A14B_00081_.png")],
    )
    result = publish(env, monkeypatch, frame, hold_unlabelled_video=True)

    assert state(env, frame) == "frame" and result.pending == 0
    assert env.gateway.uploads == []


def test_an_old_picture_with_a_workflow_is_not_held_by_a_busy_queue(env, monkeypatch):
    picture = comfy_frame(env, "ComfyUI_00001_.png", minutes_old=45)

    publish(env, monkeypatch, picture, hold_unlabelled_video=True)

    assert state(env, picture) == "published"
