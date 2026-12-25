"""HARD-CASE-SET: the loader and check, on made-up pictures."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from PIL import Image

from src.video.video_eval_rating_task import apply_answers, validate_spec
from tools import review_gateway_rating
from tools.qualification import hard_case_set as subject


def _set(folder: Path, cases: dict[str, int]) -> Path:
    folder.mkdir()
    candidates = []
    for case_id, count in cases.items():
        for number in range(count):
            name = f"{case_id}-{number}"
            path = folder / f"{name}.png"
            Image.new("RGB", (16, 16), (number * 40, len(candidates) * 20, 0)).save(path)
            candidates.append(
                {
                    "id": name,
                    "case": case_id,
                    "file": path.name,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    "generated": True,
                    "seed": number,
                    "prompt": "made-up words",
                }
            )
    _write(folder, {"schema": subject.SCHEMA, "candidates": candidates})
    return folder


def _data(folder: Path) -> dict:
    return json.loads((folder / subject.MANIFEST).read_text(encoding="utf-8"))


def _write(folder: Path, data: dict) -> None:
    (folder / subject.MANIFEST).write_text(json.dumps(data), encoding="utf-8")


def test_a_case_without_picks_is_refused(tmp_path: Path) -> None:
    found = subject.load_hard_case_set(_set(tmp_path / "set", {"two-people": 2}))

    assert [c.candidate_id for c in found.candidates_of("two-people")] == [
        "two-people-0",
        "two-people-1",
    ]
    with pytest.raises(subject.HardCaseError, match="not picked"):
        found.picked("two-people")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"case": "nonsense"}, "unknown case"),
        ({"generated": False}, "generated"),
        ({"file": "../outside.png"}, "outside"),
        ({"file": "gone.png"}, "missing"),
        ({"sha256": "0" * 64}, "SHA-256"),
    ],
)
def test_a_bad_entry_is_refused(tmp_path: Path, change: dict, message: str) -> None:
    folder = _set(tmp_path / "set", {"two-people": 1})
    data = _data(folder)
    data["candidates"][0].update(change)
    _write(folder, data)

    with pytest.raises(subject.HardCaseError, match=message):
        subject.load_hard_case_set(folder)


def test_a_pick_from_another_case_is_refused(tmp_path: Path) -> None:
    folder = _set(tmp_path / "set", {"two-people": 1, "small-face": 1})
    _write(folder, {**_data(folder), "picks": {"two-people": ["small-face-0"]}})

    with pytest.raises(subject.HardCaseError, match="not one of its candidates"):
        subject.load_hard_case_set(folder)


def test_the_sitting_registers_and_its_answers_become_picks(tmp_path: Path) -> None:
    folder = _set(tmp_path / "set", {"two-people": 3, "small-face": 2, "from-behind": 1})
    assert subject.main(["sitting", str(folder)]) == 0
    sitting = folder / "sitting"

    registered = review_gateway_rating.main(
        ["--folder", str(tmp_path / "ratings"), "ranking", str(sitting)]
        + ["--task-id", "made-up-set", "--title", "Made up"]
        + ["--on-purpose", "none", "--no-prompt", "made-up pictures"]
    )

    assert registered == 0
    assert subject.main(["picks", str(folder)]) == 1  # not answered yet
    spec = validate_spec(review_gateway_rating.ranking_set(sitting, "made-up-set", "Made up"))
    reject = next(c for c in spec.criteria if c["criterion_id"] == "reject")
    # The answers go through the gateway's own writer, so the sheet has its real shape.
    apply_answers(
        spec,
        [
            {"item_id": "two-people", "clip_id": "", "values": {"rank": "C>A"}, "notes": ""},
            {
                "item_id": "two-people",
                "clip_id": "B",
                "values": {"reject": reject["options"][0]["value"]},
                "notes": "",
            },
            {"item_id": "small-face", "clip_id": "", "values": {"rank": "none"}, "notes": ""},
            *(
                {
                    "item_id": "small-face",
                    "clip_id": letter,
                    "values": {"reject": reject["options"][0]["value"]},
                    "notes": "",
                }
                for letter in "AB"
            ),
        ],
    )
    assert subject.main(["picks", str(folder)]) == 0

    found = subject.load_hard_case_set(folder)
    assert [c.candidate_id for c in found.picked("two-people")] == ["two-people-2", "two-people-0"]
    assert found.picks["small-face"] == ()  # everything rejected
    assert subject.main(["check", str(folder), "--picked"]) == 1


def test_an_existing_sitting_folder_is_not_overwritten(tmp_path: Path) -> None:
    folder = _set(tmp_path / "set", {"two-people": 2})
    assert subject.main(["sitting", str(folder)]) == 0

    assert subject.main(["sitting", str(folder)]) == 1
