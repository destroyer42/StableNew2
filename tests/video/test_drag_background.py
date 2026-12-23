"""TTM-DRAG-INPAINT-FILL: a given background in the drag clip, and the masked edit that makes one.

GPU-free: the model's answer is a painted stand-in. It shows nothing about how good a real fill looks.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from src.pipeline import image_edit_inputs
from src.video import drag_background as fill
from src.video.drag_video_maker import (
    FILL_EDGE_PX,
    DragRefused,
    fill_hole,
    grow,
    main,
    make_drag_clip,
    write_clip,
)
from tools.qualification import ttm_fill

GREEN = (20, 160, 60)
PATH = [(0, 0), (16, 0)]


def _scene() -> tuple[np.ndarray, np.ndarray]:
    """A smooth backdrop with a red block, 48 x 80, and the block's cut-out."""

    ys, xs = np.mgrid[0:80, 0:48]
    picture = np.stack([xs * 2, ys * 2, np.full_like(xs, 90)], axis=2).astype(np.uint8)
    hole = np.zeros((80, 48), dtype=bool)
    hole[30:50, 14:26] = True
    picture[hole] = (220, 10, 10)
    return picture, hole


def _filled(picture: np.ndarray, hole: np.ndarray) -> np.ndarray:
    out = picture.copy()
    out[hole] = GREEN
    return out


# --- the clip with a given background -------------------------------------------------------------------------------


def test_only_the_hole_changes_and_frame_0_stays_the_picture() -> None:
    picture, hole = _scene()
    clip = make_drag_clip(picture, hole, PATH, 9, filled=_filled(picture, hole))
    simple = make_drag_clip(picture, hole, PATH, 9)

    assert np.array_equal(clip.frames[0], picture)
    left_open = hole & ~clip.masks[-1]
    assert (clip.frames[-1][left_open] == GREEN).all()
    for given, today, mask, today_mask in zip(
        clip.frames, simple.frames, clip.masks, simple.masks, strict=True
    ):
        assert np.array_equal(given[~hole], today[~hole])
        assert np.array_equal(mask, today_mask)


def test_the_edge_of_the_fill_is_used_and_beyond_it_the_pictures_own_pixels() -> None:
    picture, hole = _scene()
    filled = _filled(picture, hole)
    filled[grow(hole, FILL_EDGE_PX)] = GREEN
    far = ~grow(hole, FILL_EDGE_PX)
    filled[far] = np.minimum(
        filled[far] + 3, 255
    )  # within the tolerance, as a lossy save leaves it
    clip = make_drag_clip(picture, hole, [(0, 0), (500, 0)], 3, filled=filled)

    assert np.array_equal(clip.frames[0], picture)
    assert (clip.frames[-1][grow(hole, FILL_EDGE_PX)] == GREEN).all()
    assert np.array_equal(clip.frames[-1][far], picture[far])


def test_a_filled_picture_that_does_not_fit_is_refused_with_the_reason() -> None:
    picture, hole = _scene()
    filled = _filled(picture, hole)
    with pytest.raises(DragRefused, match="picture's size"):
        make_drag_clip(picture, hole, PATH, 5, filled=filled[:, :-1])
    with pytest.raises(DragRefused, match="uint8"):
        make_drag_clip(picture, hole, PATH, 5, filled=filled.astype(np.float32))
    moved = filled.copy()
    moved[0:10, 0:10] = 255
    with pytest.raises(DragRefused, match="changed outside the hole"):
        make_drag_clip(picture, hole, PATH, 5, filled=moved)
    with pytest.raises(DragRefused, match="still there"):
        make_drag_clip(picture, hole, PATH, 5, filled=picture)


def test_without_a_filled_picture_the_clip_is_todays() -> None:
    """The frames as they were built before a background could be given, pixel for pixel."""

    picture, hole = _scene()
    clip = make_drag_clip(picture, hole, PATH, 9)
    background = fill_hole(picture, hole)
    for frame, mask, (dx, _dy) in zip(clip.frames, clip.masks, clip.offsets, strict=True):
        expected = background.copy()
        expected[30:50, 14 + dx : 26 + dx] = picture[30:50, 14:26]
        assert np.array_equal(frame, expected)
        assert mask.sum() == hole.sum()


def test_what_filled_the_hole_is_written_beside_the_clip(tmp_path: Path) -> None:
    pytest.importorskip("cv2")
    picture, hole = _scene()
    simple = write_clip(make_drag_clip(picture, hole, PATH, 5), tmp_path / "simple")
    record = json.loads(simple["record"].read_text(encoding="utf-8"))
    assert record["background"] == {"fill": "nearest"} and record["frames"] == 5

    filled = _filled(picture, hole)
    Image.fromarray(picture).save(tmp_path / "p.png")
    Image.fromarray((hole * 255).astype(np.uint8)).save(tmp_path / "c.png")
    Image.fromarray(filled).save(tmp_path / "f.png")
    args = [str(tmp_path / "p.png"), str(tmp_path / "c.png"), "0,0;16,0"]
    extra = ["--frames", "5", "--filled", str(tmp_path / "f.png")]
    assert main([*args, str(tmp_path / "given"), *extra]) == 0
    given = json.loads((tmp_path / "given" / "clip.json").read_text(encoding="utf-8"))["background"]
    assert given["fill"] == "given" and given["file"] == "f.png"
    assert given["file_sha256"] == hashlib.sha256((tmp_path / "f.png").read_bytes()).hexdigest()
    assert given["pixels_sha256"] == hashlib.sha256(filled.tobytes()).hexdigest()
    assert given["edge_px"] == FILL_EDGE_PX and given["changed_share_outside"] == 0

    # The same command without --filled writes the same mp4s as the maker's own clip.
    assert main([*args, str(tmp_path / "again"), "--frames", "5"]) == 0
    for name in ("drag.mp4", "mask.mp4"):
        assert (tmp_path / "again" / name).read_bytes() == (tmp_path / "simple" / name).read_bytes()


# --- the masked edit ------------------------------------------------------------------------------------------------


def test_the_edit_is_drawn_near_a_megapixel_in_whole_steps_and_in_shape() -> None:
    assert fill.edit_size(480, 832) == (720, 1248)
    width, height = fill.edit_size(1920, 1080)
    assert width % 8 == height % 8 == 0 and width / height == pytest.approx(16 / 9, rel=0.01)


def test_the_request_hides_the_cut_out_and_masks_it_with_its_fringe() -> None:
    picture, hole = _scene()
    request = fill.edit_request(picture, hole)
    width, height = fill.edit_size(48, 80)
    assert request.source.shape == (height, width, 3) and request.mask.shape == (height, width)
    assert request.source[:, :, 0].max() < 150  # no red left for the model to draw again
    share = grow(hole, FILL_EDGE_PX).mean()
    assert request.mask.mean() == pytest.approx(share, abs=0.02)
    with pytest.raises(DragRefused, match="empty"):
        fill.edit_request(picture, np.zeros_like(hole))
    with pytest.raises(DragRefused, match="picture's size"):
        fill.edit_request(picture, hole[:-1])


def test_the_edits_result_becomes_a_filled_picture_the_clip_accepts() -> None:
    picture, hole = _scene()
    request = fill.edit_request(picture, hole)
    edited = request.source.copy()
    edited[request.mask] = GREEN
    filled = fill.filled_from_edit(picture, hole, edited)

    far = ~grow(hole, FILL_EDGE_PX)
    assert np.array_equal(filled[far], picture[far])
    assert np.abs(filled[hole].astype(int) - GREEN).max() <= 2
    assert make_drag_clip(picture, hole, PATH, 5, filled=filled).background["fill"] == "given"


def test_a_result_of_another_size_or_another_picture_is_refused() -> None:
    picture, hole = _scene()
    request = fill.edit_request(picture, hole)
    with pytest.raises(DragRefused, match="picture's size"):
        fill.filled_from_edit(picture, hole, request.source[:-8])
    with pytest.raises(DragRefused, match="changed outside"):
        fill.filled_from_edit(picture, hole, 255 - request.source)


# --- the operator's tool --------------------------------------------------------------------------------------------


@pytest.fixture
def folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    monkeypatch.setattr(
        image_edit_inputs, "default_snapshot_root", lambda: tmp_path / "state" / "image_edit_inputs"
    )
    inputs, work = tmp_path / "inputs", tmp_path / "work"
    picture, hole = _scene()
    for name in ("one", "two"):
        (inputs / name).mkdir(parents=True)
        Image.fromarray(picture).save(inputs / name / "start.png")
        Image.fromarray((hole * 255).astype(np.uint8)).save(inputs / name / "cutout.png")
    spec = {"one": {"offset": [0.25, 0.0]}, "two": {"offset": [-0.25, 0.0]}}
    (inputs / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    return inputs, work


def test_each_fill_is_one_masked_edit_job_with_the_modules_settings(
    folders: tuple[Path, Path],
) -> None:
    inputs, work = folders
    assert ttm_fill.write_requests(inputs, work) == ["one", "two"]
    pairs, rows = ttm_fill.compile_jobs(work, {"one": "an empty field", "two": "an empty road"})

    assert [(row["picture"], row["seed"]) for row in rows.values()] == [
        ("one", 2099),
        ("one", 2100),
        ("two", 2100),
        ("one", 2101),
        ("two", 2101),
    ]
    record = pairs[1][1]
    assert record.stage_chain_labels == ["img2img"]
    stage = record.config["img2img"]
    assert stage["denoising_strength"] == 1.0 and stage["seed"] == 2100
    assert (stage["width"], stage["height"]) == fill.edit_size(48, 80)
    edit = stage["image_edit_inputs"]
    for key in ("source", "mask"):
        sent = Path(edit[key]["path"]).read_bytes()
        assert sent == (work / "one" / f"{key}.png").read_bytes()


def test_the_clips_come_from_the_chosen_seed_and_a_missing_one_is_said(
    folders: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("cv2")
    inputs, work = folders
    ttm_fill.write_requests(inputs, work)
    rows = []
    for name, seed in (("one", 2100), ("one", 2101)):
        edited = np.asarray(Image.open(work / name / "source.png")).copy()
        mask = np.asarray(Image.open(work / name / "mask.png")) > 127
        edited[mask] = GREEN if seed == 2101 else (90, 90, 200)
        Image.fromarray(edited).save(work / f"{name}_{seed}.png")
        rows.append({"picture": name, "seed": seed, "path": str(work / f"{name}_{seed}.png")})
    (work / ttm_fill.RUN).mkdir()
    (work / ttm_fill.RUN / "results.json").write_text(json.dumps({"jobs": rows}), encoding="utf-8")
    (work / "picks.json").write_text('{"one": 2101}', encoding="utf-8")

    where = ["--inputs", str(inputs), "--work", str(work)]
    assert ttm_fill.main(["clips", *where, "--picks", str(work / "picks.json")]) == 1
    said = capsys.readouterr().out
    assert "one: ok" in said and "two: no finished picture" in said
    filled = np.asarray(Image.open(work / "one" / "filled.png"))
    assert np.abs(filled[40, 20].astype(int) - GREEN).max() <= 2
    assert (work / "one" / "drag" / "drag.mp4").is_file()


def test_nothing_starts_while_the_app_or_a_forge_is_up(folders: tuple[Path, Path]) -> None:
    inputs, work = folders
    ttm_fill.write_requests(inputs, work)
    busy = ttm_fill.base.Guards(app_running=lambda: True, forge_listening=lambda: None)
    forge = SimpleNamespace(acquire=lambda _needs: pytest.fail("started"), close=lambda: None)
    with pytest.raises(ttm_fill.base.RunRefused, match="is running"):
        ttm_fill.run_fills(work, {"one": "an empty field"}, guards=busy, forge=forge)
