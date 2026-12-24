"""CTW-2: the checks of a reference picture, and the kept pictures they are chosen from."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from PIL import Image

from src.characters.coaching import gate
from src.characters.kept_pictures import kept_pictures
from src.characters.reference_checks import (
    NOT_CHECKED,
    PictureFacts,
    check_files,
    check_pictures,
    facts_of,
)
from src.generation_profiles.characters import Character, CharacterReference


def data(kind: str = "PNG", size: tuple[int, int] = (768, 1024)) -> bytes:
    stream = io.BytesIO()
    Image.effect_noise(size, 40).convert("RGB").save(stream, kind)
    return stream.getvalue()


@pytest.mark.parametrize("kind", ["PNG", "JPEG", "WEBP"])
def test_a_good_picture_gets_ticks_for_its_format_and_size(kind: str) -> None:
    (check,) = check_pictures([facts_of(data(kind))])

    assert check.ok and len(check.lines) == 2
    assert "768 × 1024 pixels" in check.summary


def test_a_small_picture_is_warned_about_with_its_size() -> None:
    (check,) = check_pictures([facts_of(data(size=(300, 900)))])

    assert not check.ok
    assert check.problems == ("300 × 900 pixels: small. 512 or more on the short side is better.",)


def test_a_wrong_format_a_damaged_file_and_no_picture_are_told_apart() -> None:
    whole = data()
    checks = check_pictures(
        [facts_of(data("BMP")), facts_of(whole[: len(whole) // 2]), facts_of(b"words")]
    )

    assert [check.problems for check in checks] == [
        ("BMP: use PNG, JPEG or WebP.",),
        ("The file is damaged.",),
        ("This is not a picture that can be opened.",),
    ]


def test_the_same_file_twice_names_the_first() -> None:
    one, other = facts_of(data()), facts_of(data(size=(800, 800)))
    checks = check_pictures([one, other, one])

    assert [check.ok for check in checks] == [True, True, False]
    assert checks[2].problems == ("The same file as picture 1.",)


def test_files_without_bytes_are_not_the_same_file(tmp_path: Path) -> None:
    checks = check_files([tmp_path / "a.png", tmp_path / "b.png"])

    assert [len(check.lines) for check in checks] == [1, 1]
    assert "gone" in checks[0].summary


def test_nothing_about_the_face_is_ticked() -> None:
    (check,) = check_pictures([PictureFacts("a" * 64, "PNG", 1024, 1024)])

    assert not any("face" in line.text.lower() for line in check.lines)
    assert "not checked" in NOT_CHECKED


def test_a_file_that_changed_is_read_again(tmp_path: Path) -> None:
    path = tmp_path / "picture.png"
    path.write_bytes(data())
    assert check_files([path])[0].ok
    path.write_bytes(data(size=(100, 100)))
    assert not check_files([path])[0].ok


@pytest.mark.parametrize(
    "count, blocks, enough", [(0, True, False), (1, False, False), (3, False, True)]
)
def test_the_gate_needs_one_picture_and_advises_three(
    count: int, blocks: bool, enough: bool
) -> None:
    references = tuple(
        CharacterReference(f"{number:064x}"[:16] + ".png", f"{number:064x}")
        for number in range(16**48, 16**48 + count)
    )
    lines = {
        line.label: line
        for line in gate(Character("a", 1, "A", references=references), "reference")
    }
    assert (not lines["At least 1 reference picture"].ok) is blocks
    advised = lines["Reference pictures advised"]
    assert advised.ok is enough and not advised.blocks


def row(name: Path, digest: str, disposition: str = "retain", **more: object) -> str:
    facts = {
        "record_kind": "review_disposition",
        "review_disposition": disposition,
        "artifact_sha256": digest * 64,
        "image_path": str(name),
        **more,
    }
    return json.dumps({"timestamp": "2026-12-01T10:00:00", "metadata": facts})


def test_kept_pictures_are_the_last_decision_with_a_file_newest_first(tmp_path: Path) -> None:
    one, two, three, clip = (tmp_path / name for name in ("1.png", "2.jpg", "3.webp", "4.mp4"))
    for path in (one, two, three, clip):
        path.write_bytes(b"x")
    records = tmp_path / "records.jsonl"
    records.write_text(
        "\n".join(
            [
                row(one, "a"),
                row(two, "b"),
                row(three, "c"),
                row(clip, "d"),
                row(tmp_path / "gone.png", "e"),
                "{broken review_disposition",
                row(two, "b", "discard"),
                row(one, "a"),
            ]
        ),
        encoding="utf-8",
    )

    assert kept_pictures(records) == [one, three]
    assert kept_pictures(tmp_path / "none.jsonl") == []
