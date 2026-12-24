"""PHONE-PICTURE-TOOLS slice 3: the PC's "Use this picture" queues the job the phone's request would.

Hermetic: the phone tests' temporary picture, models and stand-in detectors. No backend, queue or GPU.
"""

# ruff: noqa: F811, F401  (the phone tests' fixture is reused)

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control import registry, use_picture
from src.app.phone_control.plan import ActionRefused
from src.controller import use_picture_service as service
from tests.app.test_phone_use_picture import MODEL, OTHER, desk

SETTINGS = {"strength": 0.55, "start": 0.1, "end": 0.9, "steps": 22, "seed": 7}


def _controller(desk: Any) -> Any:
    return SimpleNamespace(extract_reprocess_baseline=lambda _path: dict(desk.baseline))


def _source(desk: Any) -> service.PictureSource:
    return service.PictureSource(
        _controller(desk), desk.image, desk.models, handler=use_picture.UsePictureHandler()
    )


def _job(compiled: Any) -> dict[str, Any]:
    """A job without what every compile names afresh."""

    (record,) = compiled.records
    found = dataclasses.asdict(record)
    for key in ("job_id", "created_ts"):
        found.pop(key, None)
    return found


def test_the_pc_uses_the_phones_own_handler(desk) -> None:
    source = service.PictureSource(_controller(desk), desk.image, desk.models)

    assert source._handler is registry.ACTIONS["use_picture"]


@pytest.mark.parametrize("tool", list(use_picture.TOOLS))
@pytest.mark.parametrize("changed", [{}, SETTINGS], ids=["filled-in", "changed"])
def test_the_job_from_the_pc_is_the_job_from_the_phone(desk, tool, changed) -> None:
    asked = {"tool": tool, "positive": "a harbour in fog", **changed}

    phone = desk.compile(**asked)
    pc = _source(desk).compile(asked)

    assert _job(pc) == _job(phone)
    assert (pc.lines, pc.identity, pc.title) == (phone.lines, phone.identity, phone.title)


def test_the_form_is_the_one_the_phone_is_sent(desk) -> None:
    assert _source(desk).form("pose") == desk.refused(tool="pose").settings
    assert _source(desk).form("pose", OTHER) == desk.refused(tool="pose", checkpoint=OTHER).settings


def test_cards_are_the_phones_in_its_order_and_say_why_one_is_greyed(desk) -> None:
    words = service.wording()
    desk.faces.clear()

    found = service.cards(words)

    assert [card.title for card in found] == [
        "Copy the pose",
        "Keep the outlines",
        "Keep the depth",
        "Same face",
        "Change a part",
        "Make it larger",
    ]
    assert [card.summary for card in found] == [words[key]["summary"] for key in service.CARD_ORDER]
    assert {card.key: card.why for card in found if card.why} == {
        "face": use_picture.tool_problem("face")
    }
    assert found[3].why


def test_the_handlers_tool_names_match_the_phones_wording() -> None:
    words = service.wording()

    assert {key: words[key]["title"] for key in use_picture.TOOLS} == {
        key: name for key, (name, _kind) in use_picture.TOOLS.items()
    }


def test_hidden_and_unusable_checkpoints_are_left_out(desk) -> None:
    entry = next(
        item for item in _source(desk).form("pose")["settings"] if item["key"] == "checkpoint"
    )

    assert [choice["label"] for choice in entry["choices"]] == [OTHER, MODEL]


def test_a_greyed_tools_request_is_refused_with_its_reason(desk) -> None:
    desk.faces.clear()

    with pytest.raises(ActionRefused) as refused:
        _source(desk).form("face")

    assert service.refusal_words(refused.value, service.wording()) == "The PC has no face model."


def test_queue_admits_the_checked_job_once(desk) -> None:
    compiled = _source(desk).compile({"tool": "face", "positive": "a harbour"})
    admitted: list[Any] = []
    jobs = SimpleNamespace(submit_njrs=lambda records, _policy: admitted.extend(records) or ["one"])

    assert service.queue(compiled, jobs) == 1
    assert [record.job_id for record in admitted] == [compiled.records[0].job_id]


def test_a_picture_changed_since_the_check_is_not_queued(desk) -> None:
    compiled = _source(desk).compile({"tool": "face", "positive": "a harbour"})
    desk.image.write_bytes(b"other bytes")

    with pytest.raises(ActionRefused, match="source_changed"):
        service.queue(compiled, SimpleNamespace())
