"""The rules a new rating set meets at registration: inputs shown, repairs with the original, visible differences."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from src.video import rating_set_rules as rules
from src.video.video_eval_rating_task import SCHEMA, validate_spec
from tests.app.test_review_gateway_ratings import Env
from tools.review_gateway_rating import main


def _picture(path: Path, colour: tuple[int, int, int], patch: int = 0) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (256, 256), colour)
    if patch:
        ImageDraw.Draw(image).rectangle((40, 40, 71, 71), fill=(patch, patch, patch))
    image.save(path)
    return path.name


def _set(root: Path, *, second: tuple[int, int, int] = (200, 30, 30), **item: object) -> dict:
    _picture(root / "a.png", (30, 30, 30))
    _picture(root / "b.png", second)
    clips = [{"clip_id": c, "label": c, "path": f"{c.lower()}.png"} for c in "AB"]
    options = [{"value": v, "label": v} for v in ("A", "B")]
    return {
        "schema": SCHEMA,
        "task_id": "made-up",
        "title": "Made up",
        "kind": "choice",
        "created_at": "2026-01-02T03:04:05+00:00",
        "root": str(root),
        "criteria": [
            {
                "criterion_id": "better",
                "label": "Better?",
                "type": "enum",
                "required": True,
                "options": options,
            }
        ],
        "items": [{"item_id": "s01", "context": "a prompt", "clips": clips, **item}],
        "result": {"adapter": "answer_file", "path": "answers/made-up.json"},
    }


RULE = "win: the changed clip is picked; need: 4 of 6; tie: it counts for neither"
NOTE = "opened: s01, s02; seen: both move as asked, no black frames"
WRITTEN = ("--pass-rule", RULE, "--pilot-note", NOTE)


def _register(tmp_path: Path, data: dict, *extra: str, written: tuple[str, ...] = WRITTEN) -> int:
    source = tmp_path / "set.json"
    source.write_text(json.dumps(data), encoding="utf-8")
    return main(
        [
            "--folder",
            str(tmp_path / "to-rate"),
            "register",
            str(source),
            "--on-purpose",
            "none",
            *written,
            *extra,
        ]
    )


def _registered(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "to-rate" / "made-up.json").read_text(encoding="utf-8"))


def test_an_input_picture_that_is_not_shown_is_named(tmp_path: Path, capsys) -> None:
    root = tmp_path / "set"
    _picture(root / "source.png", (10, 200, 10))
    _picture(root / "pose.png", (10, 10, 200))
    data = _set(root, reference="source.png", inputs={"source": "source.png", "pose": "pose.png"})

    assert _register(tmp_path, data) == 1
    said = capsys.readouterr().err
    assert "not shown: pose." in said


def test_inputs_composed_into_the_reference_are_shown(tmp_path: Path) -> None:
    root = tmp_path / "set"
    _picture(root / "source.png", (10, 200, 10))
    _picture(root / "pose.png", (10, 10, 200))
    both = [str(root / "source.png"), str(root / "pose.png")]
    assert main(["compose", str(root / "inputs.png"), *both]) == 0
    data = _set(root, reference="inputs.png", inputs={"source": "source.png", "pose": "pose.png"})

    assert _register(tmp_path, data) == 0
    spec = _registered(tmp_path)
    assert "inputs" not in spec["items"][0]
    validate_spec(spec)


def test_an_input_saved_again_as_the_reference_is_shown(tmp_path: Path) -> None:
    root = tmp_path / "set"
    _picture(root / "mask.png", (10, 200, 10))
    _picture(root / "copy.png", (10, 200, 10))

    assert _register(tmp_path, _set(root, reference="copy.png", inputs={"mask": "mask.png"})) == 0


@pytest.mark.parametrize("problem", ["no original", "not asked first", ""])
def test_a_repair_set_shows_the_original_and_asks_did_it_fix_it_first(
    tmp_path: Path, capsys, problem: str
) -> None:
    root = tmp_path / "set"
    _picture(root / "original.png", (90, 90, 90))
    data = _set(root, **({} if problem == "no original" else {"reference": "original.png"}))
    fixed = {**data["criteria"][0], "criterion_id": "fixed", "label": "Did it fix it?"}
    order = [fixed, data["criteria"][0]]
    data["criteria"] = order[::-1] if problem == "not asked first" else order

    assert _register(tmp_path, data, "--type", "repair") == (1 if problem else 0)
    said = capsys.readouterr().err
    assert {"no original": "original", "not asked first": "first question", "": ""}[problem] in said


def test_a_pair_that_looks_the_same_needs_a_written_reason(tmp_path: Path, capsys) -> None:
    data = _set(tmp_path / "set", second=(31, 31, 31))

    assert _register(tmp_path, data) == 1
    assert "no visible difference" in capsys.readouterr().err
    assert _register(tmp_path, data, "--near-identical", "a drift check") == 0
    assert "a drift check" in _registered(tmp_path)["instructions"]


def test_a_small_local_change_counts_as_visible(tmp_path: Path) -> None:
    _picture(tmp_path / "a.png", (30, 30, 30))
    _picture(tmp_path / "b.png", (30, 30, 30), patch=90)

    found = rules.difference(tmp_path / "a.png", tmp_path / "b.png")

    assert found is not None and found > rules.VISIBLE_DIFFERENCE


def test_each_sitting_builder_shows_a_prompt_or_says_why_not() -> None:
    qualification = Path(__file__).resolve().parents[2] / "tools" / "qualification"
    silent = []
    for path in sorted(qualification.glob("*/sitting*.py")):
        text = path.read_text(encoding="utf-8")
        said = (
            '"context"',
            "on purpose",
            "Rating-set rules:",
            "originals",
            "no_prompt=",
            "cls1_sittings.",
        )
        if not any(word in text for word in said):
            silent.append(f"{path.parent.name}/{path.name}")
    assert not silent


@pytest.mark.parametrize(
    ("written", "said"),
    [
        (("--pilot-note", NOTE), "add a pass rule"),
        (("--pass-rule", RULE), "add a pilot note"),
        (("--pass-rule", "most are picked", "--pilot-note", NOTE), "no 'win, need, tie' part"),
        (("--pass-rule", "win: a; need: 4", "--pilot-note", NOTE), "no 'tie' part"),
        (("--pass-rule", RULE, "--pilot-note", "opened: s01; seen: fine"), "two different items"),
        (
            ("--pass-rule", RULE, "--pilot-note", "opened: s01, s01; seen: fine"),
            "two different items",
        ),
        (("--pass-rule", RULE, "--pilot-note", "opened: s01, s02"), "says what was seen"),
    ],
)
def test_a_new_set_without_its_pass_rule_or_pilot_note_is_refused(
    tmp_path: Path, written: tuple[str, ...], said: str, capsys
) -> None:
    assert _register(tmp_path, _set(tmp_path / "set"), written=written) == 1

    assert said in capsys.readouterr().err
    assert not (tmp_path / "to-rate" / "made-up.json").exists()


def test_the_rules_file_in_the_sets_folder_serves_and_a_part_may_hold_a_semicolon(
    tmp_path: Path,
) -> None:
    data = _set(tmp_path / "set")
    rule = "win: picked; need: 4 of 6; tie: neither; run again"
    (tmp_path / "set" / "made-up.rules.json").write_text(
        json.dumps({"pass_rule": rule, "pilot_note": NOTE}), encoding="utf-8"
    )

    assert _register(tmp_path, data, written=()) == 0
    kept = tmp_path / "to-rate" / "rules" / "made-up.json"
    assert json.loads(kept.read_text(encoding="utf-8")) == {"pass_rule": rule, "pilot_note": NOTE}


def test_the_pilot_note_is_in_no_set_and_on_neither_screen(tmp_path: Path) -> None:
    """The PC's rating desk shows the registered file; the phone gets the task the sync sends."""

    env = Env(tmp_path)
    try:
        path = rules.register_checked(
            _set(tmp_path / "set"),
            env.folder,
            on_purpose="none",
            pass_rule=RULE,
            pilot_note=NOTE,
        )
        env.step()
        env.phone()

        assert "black frames" not in path.read_text(encoding="utf-8")
        assert [task["task_id"] for task in env.tasks()] == ["made-up"]
        assert "black frames" not in json.dumps([env.tasks(), env.task("made-up")])
    finally:
        env.rig.close()


def test_a_registered_set_still_registers_again_without_them(tmp_path: Path) -> None:
    data = _set(tmp_path / "set")
    assert _register(tmp_path, data) == 0

    assert _register(tmp_path, data, written=()) == 0


def _clip_set(root: Path, second: bytes) -> dict:
    data = _set(root)
    (root / "a.mp4").write_bytes(b"first")
    (root / "b.mp4").write_bytes(second)
    for clip in data["items"][0]["clips"]:
        clip["path"] = f"{clip['clip_id'].lower()}.mp4"
    return data


def test_a_pair_of_identical_clips_is_refused(tmp_path: Path, capsys) -> None:
    assert _register(tmp_path, _clip_set(tmp_path / "set", b"first")) == 1

    assert "no visible difference" in capsys.readouterr().err


def _frames(greys: tuple[int, ...]) -> list[Image.Image]:
    return [Image.new("RGB", (64, 64), (grey, grey, grey)) for grey in greys]


@pytest.mark.parametrize(
    ("second", "refused"),
    [((10, 11, 12), True), ((10, 11, 200), False), ((10, 11, 12, 13, 14), False)],
)
def test_clips_are_compared_frame_by_frame(
    tmp_path: Path, monkeypatch, second: tuple[int, ...], refused: bool
) -> None:
    frames = {"a.mp4": _frames((10, 11, 12)), "b.mp4": _frames(second)}
    monkeypatch.setattr(rules, "_clip_frames", lambda path: frames[path.name])

    assert _register(tmp_path, _clip_set(tmp_path / "set", b"other bytes")) == int(refused)


def test_identical_clips_may_be_kept_on_purpose(tmp_path: Path) -> None:
    data = _clip_set(tmp_path / "set", b"first")

    assert _register(tmp_path, data, "--near-identical", "a repeat, on purpose") == 0
