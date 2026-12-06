"""CN-UX: warning-only checks of reference-map files and their fit to a target (fake Pillow images in tmp, no GPU)."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from src.conditioning.openpose_catalog import LibraryEntry
from src.conditioning.pose_advisories import (
    CODE_ASPECT,
    CODE_DUPLICATE,
    CODE_NAME_SIZE,
    CODE_NOT_POSE,
    PoseFileFacts,
    assess_geometry,
    duplicate_groups,
    library_advisories,
    looks_like_openpose,
    name_size_hint,
    read_file_facts,
    survey_library,
)
from tests.conditioning.openpose_fixtures_210 import make_library


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def skeleton(width: int = 256, height: int = 384) -> Image.Image:
    """Coloured limbs on black, like an OpenPose map."""

    image = Image.new("RGB", (width, height), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    colours = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (255, 0, 255), (0, 255, 255)]
    for index, colour in enumerate(colours):
        x = width // 2 + (index - 3) * 12
        draw.line([(x, height // 5), (x + 10, height // 2 + index * 9)], fill=colour, width=6)
    return image


def normal_map(width: int = 256, height: int = 256) -> Image.Image:
    return Image.new("RGB", (width, height), (128, 128, 255))


def photo_like(width: int = 256, height: int = 256) -> Image.Image:
    rng = np.random.default_rng(7)
    return Image.fromarray(rng.integers(0, 256, (height, width, 3), dtype=np.uint8), "RGB")


def depth_like(width: int = 256, height: int = 256) -> Image.Image:
    ramp = np.tile(np.linspace(60, 255, width, dtype=np.uint8), (height, 1))
    return Image.fromarray(np.stack([ramp] * 3, axis=2), "RGB")


def edge_map(width: int = 256, height: int = 256) -> Image.Image:
    image = Image.new("RGB", (width, height), (0, 0, 0))
    ImageDraw.Draw(image).rectangle([40, 40, 200, 200], outline=(255, 255, 255), width=3)
    return image


def entry(identity: str, sha: str = "") -> LibraryEntry:
    return LibraryEntry(identity, 1, sha or identity)


# --- (a) file name vs real size -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("identity", "expected"),
    [
        ("Standing With Arm Raised_768x1024.png", (768, 1024)),
        ("Poses/standing_756X1024.PNG", (756, 1024)),
        ("pose_2026_10_19_21_22_32.png", None),
        ("run_1x1.png", None),
        ("Folder 512x512/plain.png", None),
        ("a_100x200_b_300x400.webp", (300, 400)),
    ],
)
def test_the_size_written_in_a_name_is_read_from_the_file_stem(identity: str, expected) -> None:
    assert name_size_hint(identity) == expected


def test_a_name_that_disagrees_with_the_real_size_is_flagged_and_one_that_agrees_is_not() -> None:
    entries = [entry("Pose_768x1024.png"), entry("Pose_832x1216.png"), entry("plain.png")]
    facts = {
        "Pose_768x1024.png": PoseFileFacts(2521, 1263, True),
        "Pose_832x1216.png": PoseFileFacts(832, 1216, True),
        "plain.png": PoseFileFacts(10, 10, True),
    }

    found = library_advisories(entries, facts)

    assert set(found) == {"Pose_768x1024.png"}
    assert [item.code for item in found["Pose_768x1024.png"]] == [CODE_NAME_SIZE]
    assert (
        "768x1024" in found["Pose_768x1024.png"][0].text
        and "2521x1263" in found["Pose_768x1024.png"][0].text
    )


# --- (b) byte-identical duplicates ----------------------------------------------------------------------------------


def test_byte_identical_files_flag_each_other_and_unique_files_stay_quiet() -> None:
    entries = [
        entry("a.png", "h1"),
        entry("b.png", "h1"),
        entry("c.png", "h1"),
        entry("d.png", "h2"),
    ]

    assert duplicate_groups(entries) == {
        "a.png": ("b.png", "c.png"),
        "b.png": ("a.png", "c.png"),
        "c.png": ("a.png", "b.png"),
    }
    found = library_advisories(entries, {})
    assert set(found) == {"a.png", "b.png", "c.png"}
    assert found["a.png"][0].code == CODE_DUPLICATE and "b.png, c.png" in found["a.png"][0].text


# --- (c) canvas shape vs the job's target ---------------------------------------------------------------------------


def test_the_owner_case_a_landscape_canvas_in_a_portrait_job_shrinks_the_figure() -> None:
    geometry = assess_geometry((2521, 1263), (768, 1024), "Resize and Fill")

    assert geometry is not None and geometry.axis == "height"
    assert round(geometry.fraction, 2) == 0.38
    assert "fills only about 38% of the image height" in geometry.text
    assert "768x1024" in geometry.fix


@pytest.mark.parametrize(
    ("canvas", "target"),
    [
        ((768, 1024), (768, 1024)),
        ((756, 1024), (768, 1024)),
        ((1024, 1024), (1000, 1024)),
        ((0, 5), (4, 4)),
    ],
)
def test_shapes_within_the_tolerance_are_not_flagged(canvas, target) -> None:
    assert assess_geometry(canvas, target) is None


def test_a_just_over_tolerance_difference_is_flagged() -> None:
    assert assess_geometry((1000, 1000), (1000, 880)) is not None  # 13.6% taller canvas shape
    assert assess_geometry((1000, 1000), (1000, 950)) is None  # 5% is inside the tolerance


def test_the_shape_finding_follows_the_resize_mode_and_needs_a_target() -> None:
    entries = [entry("wide.png")]
    facts = {"wide.png": PoseFileFacts(400, 200, True)}

    assert library_advisories(entries, facts) == {}  # no target known: nothing to compare
    fill = library_advisories(entries, facts, target=(512, 512))["wide.png"][0]
    crop = library_advisories(entries, facts, target=(512, 512), resize_mode="Crop and Resize")[
        "wide.png"
    ][0]

    assert fill.code == crop.code == CODE_ASPECT
    assert "Resize and Fill" in fill.text and "Crop and Resize" in crop.text


# --- (d) is it a skeleton? ------------------------------------------------------------------------------------------


def test_a_skeleton_on_black_is_plausible_and_other_kinds_of_image_are_not() -> None:
    assert looks_like_openpose(np.asarray(skeleton())) is True
    for other in (normal_map(), photo_like(), depth_like(), edge_map(), Image.new("RGB", (64, 64))):
        assert looks_like_openpose(np.asarray(other)) is False


def test_the_heuristic_marks_a_non_pose_image_only_when_a_pose_is_expected() -> None:
    entries = [entry("normal_2026_10_18.png")]
    facts = {"normal_2026_10_18.png": PoseFileFacts(256, 256, False)}

    flagged = library_advisories(entries, facts)["normal_2026_10_18.png"]
    assert [item.code for item in flagged] == [CODE_NOT_POSE]
    assert (
        library_advisories(entries, facts, pose_expected=False) == {}
    )  # a depth or canny unit uses such maps


# --- reading real (fake) files ----------------------------------------------------------------------------------------


def test_survey_reads_real_sizes_and_the_pose_hint_and_leaves_unreadable_files_out(
    tmp_path: Path,
) -> None:
    library = make_library(
        tmp_path / "webui",
        {
            "Arm_768x1024.png": _png(skeleton(300, 150)),
            "Copy_of_arm_768x1024.png": _png(skeleton(300, 150)),
            "Normal/normal_map.png": _png(normal_map()),
            "broken.png": b"not an image",
        },
    )
    root = library
    identities = [
        "Arm_768x1024.png",
        "Copy_of_arm_768x1024.png",
        "Normal/normal_map.png",
        "broken.png",
        "gone.png",
    ]

    facts = survey_library(root, identities)

    assert set(facts) == {"Arm_768x1024.png", "Copy_of_arm_768x1024.png", "Normal/normal_map.png"}
    assert (facts["Arm_768x1024.png"].width, facts["Arm_768x1024.png"].height) == (300, 150)
    assert (
        facts["Arm_768x1024.png"].pose_like is True
        and facts["Normal/normal_map.png"].pose_like is False
    )
    assert library.is_dir()


def test_the_survey_never_modifies_a_library_file(tmp_path: Path) -> None:
    library = make_library(tmp_path / "webui", {"keep.png": _png(skeleton())})
    path = library / "keep.png"
    before = (path.read_bytes(), path.stat().st_mtime_ns)

    survey_library(library, ["keep.png"])

    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


def test_survey_cancels_between_files_and_refuses_an_escaping_identity(tmp_path: Path) -> None:
    library = make_library(
        tmp_path / "webui", {"a.png": _png(skeleton()), "b.png": _png(skeleton())}
    )
    (tmp_path / "webui" / "models" / "outside.png").write_bytes(_png(skeleton()))
    calls: list[int] = []

    def cancelled() -> bool:
        calls.append(1)
        return len(calls) > 1

    assert set(survey_library(library, ["a.png", "b.png"], cancelled=cancelled)) == {"a.png"}
    assert survey_library(library, ["../outside.png"]) == {}


def test_a_large_canvas_keeps_thin_lines_for_the_heuristic(tmp_path: Path) -> None:
    big = skeleton(2521, 1263)
    path = tmp_path / "big.png"
    path.write_bytes(_png(big))

    facts = read_file_facts(path)

    assert (
        facts is not None
        and (facts.width, facts.height) == (2521, 1263)
        and facts.pose_like is True
    )


def test_an_oversized_file_reports_its_size_without_running_the_heuristic(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("src.conditioning.pose_advisories.MAX_HEURISTIC_BYTES", 10)
    path = tmp_path / "x.png"
    path.write_bytes(_png(skeleton()))

    facts = read_file_facts(path)

    assert facts is not None and facts.pose_like is None
    assert library_advisories([entry("x.png")], {"x.png": facts}) == {}  # unknown is never flagged
