"""Triage in a real browser: touch swipes, reason tags, Undo, the run grid, and what reaches the gateway's outbox.

Every outcome is asserted on the gateway (the records the PC would list), not only on the screen, so a refactor of
the page that changes what is sent fails here even when it looks the same.
"""

from __future__ import annotations

import time

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import (
    RUN,
    decisions,
    hook,
    label,
    pair,
    ready,
    release_held,
    swipe,
    wait_for,
)
from tests.phone_e2e.sizes import LARGE, SMALL


def by_item(records) -> dict[str, dict]:
    return {record["target"]["library_id"]: record for record in decisions(records)}


def test_swipes_keep_delete_and_favorite_with_tags(phone, gateway) -> None:
    for index, name in enumerate(("one", "two", "three")):
        gateway.publish(name, colour=index)
    pair(phone, gateway)
    hook(phone, "inbox.review-all").click()

    ready(phone)
    expect(hook(phone, "triage.state")).to_have_text(label("triage.not_decided"))
    swipe(phone, 220, 0)  # right: keep
    expect(hook(phone, "triage.position")).to_contain_text("2 / 3")

    ready(phone)
    hook(phone, "triage.tag-face").click()
    swipe(phone, -220, 0)  # left: delete
    expect(hook(phone, "triage.position")).to_contain_text("3 / 3")

    ready(phone)
    swipe(phone, 0, -260)  # up: favorite
    expect(hook(phone, "core.toast")).to_have_text(label("triage.nothing_more"))
    release_held(phone)

    sent = wait_for(
        lambda: len(decisions(gateway.outbox())) == 3 and gateway.outbox(), what="three decisions"
    )
    records = by_item(sent)
    assert records["lib-one_____"]["decision"] == {"verdict": "keep", "favorite": False, "tags": []}
    assert records["lib-two_____"]["decision"] == {
        "verdict": "delete",
        "favorite": False,
        "tags": ["face"],
    }
    assert records["lib-three___"]["decision"] == {"verdict": "keep", "favorite": True, "tags": []}
    assert len({record["idempotency_key"] for record in records.values()}) == 3


def test_undo_takes_back_the_held_decision_before_it_is_sent(phone, gateway) -> None:
    gateway.publish("one")
    gateway.publish("two", colour=1)
    pair(phone, gateway)
    hook(phone, "inbox.review-all").click()
    ready(phone)
    hook(phone, "triage.delete").click()
    hook(phone, "core.undo").click()
    expect(hook(phone, "core.toast")).to_have_text(label("core.undone"))
    expect(hook(phone, "triage.position")).to_contain_text("1 / 2")
    ready(phone)
    time.sleep(0.5)
    assert decisions(gateway.outbox()) == [], "an undone decision never leaves the phone"

    hook(phone, "triage.keep").click()
    release_held(phone)
    sent = wait_for(lambda: decisions(gateway.outbox()), what="the kept decision")
    assert [record["decision"]["verdict"] for record in sent] == ["keep"]


def test_the_run_grid_keeps_the_rest(phone, gateway) -> None:
    for index, name in enumerate(("one", "two", "three")):
        gateway.publish(name, colour=index)
    pair(phone, gateway)
    hook(phone, "inbox.section-pipeline").click()
    hook(phone, "inbox.run").first.click()
    expect(phone.locator(".grid .tile")).to_have_count(3)
    hook(phone, "inbox.keep-rest").click()
    expect(hook(phone, "core.toast")).to_have_text(label("inbox.kept", n=3))
    release_held(phone)

    sent = wait_for(
        lambda: len(decisions(gateway.outbox())) == 3 and gateway.outbox(), what="three keeps"
    )
    assert {record["decision"]["verdict"] for record in decisions(sent)} == {"keep"}
    assert {record["target"]["library_id"] for record in decisions(sent)} == {
        "lib-one_____",
        "lib-two_____",
        "lib-three___",
    }


def test_deleting_a_run_asks_first(phone, gateway) -> None:
    gateway.publish("one")
    gateway.publish("two", colour=1)
    pair(phone, gateway)
    phone.goto(f"/#/run/{RUN}")
    hook(phone, "inbox.delete-run").click()
    expect(hook(phone, "inbox.delete-title")).to_have_text(label("inbox.delete_question", n=2))
    assert decisions(gateway.outbox()) == [], "nothing is deleted before the owner confirms"
    hook(phone, "inbox.delete-confirm").click()
    release_held(phone)
    sent = wait_for(
        lambda: len(decisions(gateway.outbox())) == 2 and gateway.outbox(), what="two deletes"
    )
    assert {record["decision"]["verdict"] for record in decisions(sent)} == {"delete"}


def overlaps(one: dict[str, float], other: dict[str, float]) -> bool:
    return (
        one["x"] < other["x"] + other["width"]
        and other["x"] < one["x"] + one["width"]
        and one["y"] < other["y"] + other["height"]
        and other["y"] < one["y"] + one["height"]
    )


@pytest.mark.parametrize("width", (LARGE[0], SMALL[0]))
def test_undo_sits_below_the_choices_and_covers_no_tag(phone, gateway, width) -> None:
    gateway.publish("one")
    gateway.publish("two", colour=1)
    pair(phone, gateway, scopes=("review", "queue"))  # with the action row, as on the owner's phone
    phone.set_viewport_size({"width": width, "height": phone.viewport_size["height"]})
    hook(phone, "inbox.review-all").click()
    ready(phone)
    keep = hook(phone, "triage.keep")
    before = keep.bounding_box()
    keep.click()
    ready(phone)

    undo = hook(phone, "core.undo")
    expect(undo).to_be_visible()
    box = undo.bounding_box()
    for tag in hook(phone, "triage.tags").locator("button").all():
        assert not overlaps(box, tag.bounding_box()), tag.inner_text()
    for choice in phone.locator(".actions button").all():
        under = choice.bounding_box()
        assert box["y"] >= under["y"] + under["height"]
    assert box["y"] + box["height"] <= phone.viewport_size["height"]
    assert box["x"] >= 0 and box["x"] + box["width"] <= width
    assert box["height"] < before["height"], "a short button"
    assert keep.bounding_box() == before, "the choices do not move when Undo appears"
