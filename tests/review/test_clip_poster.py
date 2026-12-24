"""PC-LAST-DECISION-LOOKS: the still a clip's own run saved (temporary roots, synthetic files only)."""

from __future__ import annotations

import json
from pathlib import Path

from src.gui.views.review_last_decision_v2 import lane_word
from src.review.clip_poster import clip_poster
from src.review.review_lists import default_lists


def _manifest(run: Path, name: str, **payload: object) -> None:
    (run / "manifests").mkdir(parents=True, exist_ok=True)
    (run / "manifests" / f"{name}.json").write_text(json.dumps(payload), encoding="utf-8")


def test_the_poster_of_the_manifest_that_names_the_clip(tmp_path: Path) -> None:
    poster = tmp_path / "poster.png"
    poster.write_bytes(b"x")
    _manifest(tmp_path, "other", video_path="other.mp4", thumbnail_path=str(poster))
    assert clip_poster(tmp_path / "clip.mp4") is None

    # Paths recorded on Windows are found beside the clip; the manifest is named after the run.
    gone = "X:/gone".replace("/", chr(92))
    _manifest(
        tmp_path,
        "run",
        video_path=gone + chr(92) + "clip.mp4",
        frame_paths=[gone + chr(92) + "poster.png"],
    )
    assert clip_poster(tmp_path / "clip.mp4") == poster


def test_no_poster_without_a_manifest_or_its_file(tmp_path: Path) -> None:
    assert clip_poster(tmp_path / "clip.mp4") is None
    _manifest(tmp_path, "clip", video_path="clip.mp4", thumbnail_path="missing.png")
    (tmp_path / "manifests" / "broken.json").write_text("{", encoding="utf-8")
    assert clip_poster(tmp_path / "clip.mp4") is None


def test_the_usual_lane_has_no_word_of_its_own() -> None:
    lists = default_lists()
    image = Path("a.png")
    assert lane_word(lists, {}, image) == ""
    assert lane_word(lists, {"id": lists.default_lane_for("image")}, image) == ""
    assert lane_word(lists, {"id": "gone"}, image) == "gone"
