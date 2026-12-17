"""MOVE-B2 in a real browser: place a circle, draw a path, save, come back to it; skip a picture; submit."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, png, sha, wait_for
from tests.phone_e2e.sizes import SIZES, viewport
from tests.phone_e2e.test_rating_kinds import open_task
from tests.review_gateway_service.rating_samples import choice_task

TITLE = "Movement setup"
PICTURE = png(960, 480, (90, 140, 200))


def _publish(gateway: Any) -> None:
    task = choice_task("demo-setup")
    task["title"] = TITLE
    task["form"] = "setup"
    task["criteria"] = [
        {"criterion_id": "setup", "label": "Set up", "type": "setup", "required": True}
    ]
    reference = {"sha256": sha(PICTURE), "bytes": len(PICTURE), "content_type": "image/png"}
    task["items"] = [
        {"item_id": f"p{n:02d}", "title": f"Picture {n}", "reference": reference}
        for n in range(1, 6)
    ]
    first = gateway.sync.post("/sync/v1/rating-tasks", json=task)
    assert first.status_code == 200, first.text
    for digest in first.json()["missing"]:
        assert (
            gateway.sync.put(f"/sync/v1/rating-media/{digest}", content=PICTURE).status_code < 300
        )
    assert gateway.sync.post("/sync/v1/rating-tasks", json=task).json()["status"] == "ready"


def _start(phone: Any, gateway: Any) -> None:
    _publish(gateway)
    pair(phone, gateway)
    open_task(phone, TITLE)
    expect(hook(phone, "setup.use")).to_be_visible()


def _at(phone: Any, x: float, y: float) -> tuple[float, float]:
    """A place on the picture, as shares of it, in viewport pixels."""

    draw = hook(phone, "setup.draw")
    expect(draw).to_have_attribute("viewBox", "0 0 960 480")
    draw.scroll_into_view_if_needed()
    box = draw.bounding_box()
    return box["x"] + x * box["width"], box["y"] + y * box["height"]


def _circle_and_path(
    phone: Any, end: tuple[float, float] = (0.7, 0.45), words: str = "the boat drifts right"
) -> None:
    hook(phone, "setup.use").check()
    phone.mouse.click(*_at(phone, 0.4, 0.5))
    expect(hook(phone, "setup.spot")).to_have_count(1)
    hook(phone, "setup.tool-path").click()
    start = _at(phone, 0.4, 0.5)
    phone.mouse.move(*start)
    phone.mouse.down()
    phone.mouse.move(*_at(phone, *end), steps=40)
    phone.mouse.up()
    hook(phone, "setup.prompt").fill(words)


def _save(phone: Any) -> None:
    hook(phone, "setup.save").click()
    expect(hook(phone, "setup.status")).to_contain_text("Saved")


def _answers(gateway: Any, phone: Any) -> dict[str, Any]:
    task = phone.evaluate(
        "fetch('/api/rating/tasks/demo-setup', {headers: {'X-Review-Gateway': '1'}})"
        ".then((r) => r.json())"
    )
    return {a["item_id"]: a["values"]["setup"] for a in task["answers"]}


@pytest.mark.parametrize("size", SIZES)
def test_a_drawn_setup_is_saved_and_shown_again(phone, gateway, size) -> None:
    phone.set_viewport_size(viewport(size))
    _start(phone, gateway)
    _circle_and_path(phone)
    for name in ("setup.tool-circle", "setup.undo", "setup.save", "setup.prompt"):
        assert hook(phone, name).bounding_box()["height"] >= 44, name
    assert phone.evaluate("document.documentElement.scrollWidth") <= size[0]
    _save(phone)

    answer = _answers(gateway, phone)["p01"]
    (setup,) = answer["setups"]
    frame, (move,) = setup["paths"]["frame"], setup["paths"]["paths"]
    assert (frame["width"], frame["height"]) == (832, 480)
    # A wider picture loses its sides: the frame is the middle of it, and places are shares of the frame.
    assert frame["crop"]["width"] == pytest.approx(832 / 960, abs=1e-4)
    assert move["line"][0] == {"x": move["spot"]["x"], "y": move["spot"]["y"]}
    assert 2 <= len(move["line"]) <= 24
    assert move["spot"]["x"] == pytest.approx((0.4 - 64 / 960) / (832 / 960), abs=0.01)

    phone.reload()
    # Like every To Rate set, it opens at the first picture without an answer.
    expect(hook(phone, "rating.position")).to_have_text("2 of 5")
    hook(phone, "rating.previous").click()
    expect(hook(phone, "rating.position")).to_have_text("1 of 5")
    expect(hook(phone, "setup.use")).to_be_checked()
    expect(hook(phone, "setup.prompt")).to_have_value("the boat drifts right")
    expect(hook(phone, "setup.spot")).to_have_count(1)
    expect(hook(phone, "setup.line")).to_have_count(1)


def test_a_bad_path_is_refused_with_the_reason(phone, gateway) -> None:
    _start(phone, gateway)
    # Under 8 pixels of the frame: movement_paths calls that too short to move.
    _circle_and_path(phone, end=(0.407, 0.5))
    hook(phone, "setup.save").click()
    expect(hook(phone, "setup.status")).to_contain_text("Needs you: setup 1:")
    assert _answers(gateway, phone) == {}


def test_skipped_pictures_and_two_setups_are_submitted(phone, gateway) -> None:
    _start(phone, gateway)
    button = phone.locator("#rt-submit")
    _save(phone)  # picture 1 is left out
    assert _answers(gateway, phone) == {"p01": {"use": False}}
    expect(button).to_be_disabled()

    for picture in (1, 2):
        hook(phone, "rating.next").click()
        expect(hook(phone, "rating.position")).to_have_text(f"{picture + 1} of 5")
        _circle_and_path(phone, words=f"motion {picture}")
        hook(phone, "setup.add").click()
        phone.mouse.click(*_at(phone, 0.5, 0.3))
        hook(phone, "setup.tool-path").click()
        phone.mouse.click(*_at(phone, 0.5, 0.7))
        _save(phone)
    expect(button).to_be_enabled()
    button.click()
    hook(phone, "rating.submit-confirm").click()
    (submission,) = wait_for(gateway.rating_submissions, what="the submission")
    used = [a["values"]["setup"] for a in submission["answers"]]
    assert sorted(len(v.get("setups", [])) for v in used) == [0, 0, 0, 2, 2]
