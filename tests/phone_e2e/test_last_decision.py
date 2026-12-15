"""PHONE-UX-08: the last decision bar at the bottom of the decide screen.

It says the previous picture's decision, takes its reasons and undoes it; its room is kept whether it is full or empty.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import (
    decisions,
    hook,
    label,
    pair,
    ready,
    release_held,
    wait_for,
)
from tests.phone_e2e.sizes import SIZES
from tests.phone_e2e.test_review_lanes_triage import LISTS, publish_lists

ZONES = ("strip", "stage", "tray", "decisions", "last")


def open_review(phone, gateway, *, lists: bool = True) -> None:
    for index in range(3):
        gateway.publish(f"n{index}", colour=index)
    if lists:
        publish_lists(gateway, {**LISTS, "lane_hold": True})  # as the owner's PC does
    pair(phone, gateway, scopes=("review", "queue"))
    if lists:
        wait_for(
            lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.review_lists'))"),
            what="the lists on the phone",
            page=phone,
        )
    hook(phone, "inbox.review-all").click()
    ready(phone)


def zones(phone) -> dict[str, dict[str, float]]:
    return {name: hook(phone, f"triage.{name}").bounding_box() for name in ZONES}


def thumb(phone) -> str:
    return hook(phone, "triage.last-thumb").get_attribute("src")


def test_undo_from_the_bar_restores_the_previous_picture(phone, gateway) -> None:
    open_review(phone, gateway)
    hook(phone, "triage.delete").click()
    ready(phone)
    expect(hook(phone, "triage.position")).to_contain_text("2 / 3")
    expect(hook(phone, "triage.last-word")).to_have_text(label("triage.deleted"))
    assert thumb(phone).startswith("/media/lib-n0______/")
    expect(hook(phone, "core.undo-left")).to_have_text(re.compile(r"[1-8]"))
    bar, undo = hook(phone, "triage.last").bounding_box(), hook(phone, "core.undo").bounding_box()
    assert undo["height"] >= 43.5 and undo["y"] >= bar["y"] - 0.5, (bar, undo)

    hook(phone, "core.undo").click()

    expect(hook(phone, "triage.position")).to_contain_text("1 / 3")
    expect(hook(phone, "triage.chips")).to_be_hidden()
    release_held(phone)
    phone.wait_for_timeout(500)
    assert decisions(gateway.outbox()) == []


def test_reasons_attach_to_the_previous_decision(phone, gateway) -> None:
    open_review(phone, gateway)
    hook(phone, "triage.delete").click()
    ready(phone)

    reason = hook(phone, "triage.last").locator("[data-chip='hands']")
    assert min(reason.bounding_box()[side] for side in ("width", "height")) >= 43.5
    reason.click()
    expect(reason).to_have_attribute("aria-pressed", "true")
    expect(hook(phone, "triage.position")).to_contain_text("2 / 3")
    release_held(phone)

    sent = wait_for(lambda: decisions(gateway.outbox()), what="the delete")
    assert [record["target"]["library_id"] for record in sent] == ["lib-n0______"]
    assert sent[0]["decision"]["reasons"] == ["hands"]


@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size[0]}x{size[1]}")
def test_the_stage_keeps_three_quarters_with_the_bar_full_and_empty(phone, gateway, size) -> None:
    phone.set_viewport_size({"width": size[0], "height": size[1]})
    open_review(phone, gateway)
    empty = zones(phone)
    assert empty["stage"]["height"] >= 0.75 * size[1], empty
    expect(hook(phone, "triage.chips")).to_be_hidden()

    hook(phone, "triage.delete").click()
    ready(phone)
    expect(hook(phone, "core.undo")).to_be_visible()
    assert zones(phone) == empty

    release_held(phone)  # the hold is over: the reasons stay, Undo goes, its room stays
    expect(hook(phone, "core.undo")).to_be_hidden()
    expect(hook(phone, "triage.chips")).to_be_visible()
    assert zones(phone) == empty


def test_a_lane_tap_gets_the_same_feedback_and_undo(phone, gateway) -> None:
    open_review(phone, gateway)
    lane = hook(phone, "triage.tray").locator("[data-chip='inbox']")

    lane.click()

    expect(hook(phone, "triage.last-word")).to_have_text("Later")
    assert thumb(phone).startswith("/media/lib-n0______/")
    expect(hook(phone, "core.undo")).to_be_visible()
    hook(phone, "core.undo").click()
    expect(hook(phone, "triage.chips")).to_be_hidden()
    expect(lane).to_have_attribute("aria-pressed", "false")


def test_without_the_pcs_lists_the_bar_still_says_and_undoes(phone, gateway) -> None:
    open_review(phone, gateway, lists=False)
    hook(phone, "triage.favorite").click()
    ready(phone)
    expect(hook(phone, "triage.last-word")).to_have_text(label("triage.kept_favorite"))
    hook(phone, "core.undo").click()
    expect(hook(phone, "triage.position")).to_contain_text("1 / 3")
