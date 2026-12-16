"""MOVE-B2: a "Movement setup" sitting on the gateway, and its parity with the PC's rules."""

from __future__ import annotations

from pathlib import Path

import pytest
from review_gateway import movement_setup

from src.video import movement_setup as pc_setup
from src.video.video_eval_rating_task import RatingSpecError, validate_spec
from tests.review_gateway_service import rating_samples as samples
from tests.review_gateway_service.conftest import Rig
from tests.review_gateway_service.test_rating import answer, detail, pending, submit

_REPO = Path(__file__).resolve().parents[2]
_GATEWAY = _REPO / "services" / "review_gateway" / "review_gateway"


def _document(width: int = 832, height: int = 480) -> dict:
    return {
        "version": 1,
        "frame": {
            "width": width,
            "height": height,
            "crop": {"x": 0, "y": 0, "width": 1, "height": 1},
        },
        "paths": [
            {
                "kind": "move",
                "spot": {"x": 0.3, "y": 0.5, "radius": 0.1},
                "line": [{"x": 0.3, "y": 0.5}, {"x": 0.7, "y": 0.5}],
            },
            {"kind": "hold", "spot": {"x": 0.8, "y": 0.2, "radius": 0.08}},
        ],
    }


def _used(count: int = 1, **changes) -> dict:
    setup = {"prompt": "the boat drifts to the right", "paths": {**_document(), **changes}}
    return {"use": True, "setups": [setup] * count}


def _bad() -> list[dict]:
    path = _document()["paths"][0]
    return [
        {"use": "yes"},
        {"use": False, "setups": []},
        {"use": True, "setups": []},
        _used(3),
        {"use": True, "setups": [{"prompt": " ", "paths": _document()}]},
        {"use": True, "setups": [{"prompt": "x" * 501, "paths": _document()}]},
        _used(paths=[]),
        _used(paths=[path, path]),
        _used(paths=[_document()["paths"][1]]),
        _used(paths=[{**path, "line": [{"x": 0.6, "y": 0.5}, {"x": 0.7, "y": 0.5}]}]),
        _used(paths=[{**path, "line": [{"x": 0.3, "y": 0.5}, {"x": 0.301, "y": 0.5}]}]),
        _used(frame=_document(640, 640)["frame"]),
    ]


def test_the_gateway_copies_are_the_pc_files() -> None:
    pc = _REPO / "src" / "video"
    assert (_GATEWAY / "movement_paths.py").read_bytes() == (pc / "movement_paths.py").read_bytes()
    ours = (_GATEWAY / "movement_setup.py").read_text(encoding="utf-8")
    theirs = (pc / "movement_setup.py").read_text(encoding="utf-8")

    def body(text: str) -> str:
        return text[text.index('FORM = "setup"') :]

    assert body(ours) == body(theirs)


@pytest.mark.parametrize("module", [movement_setup, pc_setup])
def test_an_answer_is_checked(module) -> None:
    assert module.check_answer({"use": False}) == 0
    assert module.check_answer(_used()) == 1
    assert module.check_answer(_used(2)) == 2
    assert module.check_answer(_used(frame=_document(480, 832)["frame"])) == 1
    for value in _bad():
        with pytest.raises(module.SetupError):
            module.check_answer(value)


def _spec(tmp_path: Path, **changes) -> dict:
    return {
        "schema": "stablenew.rating-set.v1",
        "task_id": "movement-setup-1",
        "title": "Movement setup",
        "kind": "choice",
        "form": "setup",
        "created_at": "2026-12-15T12:00:00+00:00",
        "root": str(tmp_path),
        "criteria": [
            {"criterion_id": "setup", "label": "Set up", "type": "setup", "required": True}
        ],
        "items": [{"item_id": "p01", "reference": "sources/p01.jpg"}],
        "result": {"adapter": "answer_file", "path": "answers/movement-setup-1.json"},
        **changes,
    }


def test_the_pc_accepts_only_a_whole_setup_sitting(tmp_path: Path) -> None:
    assert validate_spec(_spec(tmp_path))
    enum = {
        "criterion_id": "a",
        "label": "A",
        "type": "enum",
        "required": True,
        "options": [{"value": "y", "label": "y"}, {"value": "n", "label": "n"}],
    }
    for changes in (
        {"items": [{"item_id": "p01"}]},
        {"criteria": [enum]},
        {"form": "probe"},
    ):
        with pytest.raises(RatingSpecError):
            validate_spec(_spec(tmp_path, **changes))


def _task() -> dict:
    task = samples.choice_task("demo-setup")
    task["form"] = "setup"
    task["criteria"] = [
        {"criterion_id": "setup", "label": "Set up", "type": "setup", "required": True}
    ]
    task["items"] = [
        {"item_id": f"p{n:02d}", "reference": samples.media(samples.REFERENCE, "image/webp")}
        for n in range(1, 6)
    ]
    return task


def test_setups_are_saved_checked_and_counted(rig: Rig) -> None:
    rig.pair()
    assert "movement_setup" in rig.sync.get("/sync/v1/health").json()["features"]
    samples.publish(rig, _task())
    assert detail(rig, "demo-setup")["form"] == "setup"

    refused = answer(rig, "demo-setup", "p01", {"setup": _used(paths=[])})
    assert refused.status_code == 422
    assert refused.json() == {
        "error": "invalid_setup",
        "reason": "setup 1: paths needs 1 to 6 entries, got 0",
    }
    assert answer(rig, "demo-setup", "p01", {"setup": "yes"}).status_code == 422

    for number in range(1, 6):
        value = _used() if number <= 3 else {"use": False}
        assert answer(rig, "demo-setup", f"p{number:02d}", {"setup": value}).status_code == 200
    few = submit(rig, "demo-setup")
    assert few.json() == {"error": "setup_count", "reason": "choose 4 to 12 setups; you have 3"}

    assert answer(rig, "demo-setup", "p01", {"setup": _used(2)}).status_code == 200
    assert detail(rig, "demo-setup")["answers"][0]["values"]["setup"] == _used(2)
    assert submit(rig, "demo-setup").status_code == 200
    assert len(pending(rig)[0]["answers"]) == 5
