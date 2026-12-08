"""PHONE-STORYBOARD in a real browser, at 375 x 812 and 412 x 915.

"Storyboard from this" on the picture screen and "Storyboard from this clip" and "Branch take" on the clip screen sit
in the More panel, so the picture or clip keeps its three quarters of the screen and its two thin chip rows. A new
Storyboard is created after the PC's summary and queues nothing; another take is queued like any other job.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import pair, wait_for
from tests.phone_e2e.test_clip_review import SIZES, open_clips, room, start
from tests.phone_e2e.test_continue_clip import REVISION, actions
from tests.phone_e2e.test_review_lanes_triage import publish_lists
from tests.phone_e2e.test_triage_space import check_room


def summary(gateway, action: str, title: str, line: str, *, jobs: int) -> dict:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": action,
        "revision": REVISION,
        "title": title,
        "lines": [line],
        "job_count": jobs,
        "queue_position": "last" if jobs else "none",
        "warnings": [],
    }


def asked(phone, gateway, label: str, words: str) -> dict:
    """Tap the action in the More panel, type, ask; the prepare record the PC receives."""

    phone.get_by_role("button", name=label, exact=True).click()
    phone.get_by_role("textbox", name=label, exact=True).fill(words)
    phone.get_by_role("button", name="Ask the PC", exact=True).click()
    (prepared,) = wait_for(lambda: actions(gateway, "prepare"), what="the prepare request")
    return prepared


def confirmed(gateway, prepared: dict) -> dict:
    (record,) = wait_for(lambda: actions(gateway, "confirm"), what="the confirm request")
    assert record["action_request"]["params"]["prepared_record"] == prepared["record_id"]
    return record


@pytest.mark.parametrize("size", SIZES)
def test_a_storyboard_from_a_picture_costs_the_picture_no_room(phone, gateway, size) -> None:
    gateway.publish("one")
    publish_lists(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    phone.set_viewport_size({"width": size[0], "height": size[1]})
    phone.reload()
    phone.get_by_role("button", name="Review all (1)").click()
    expect(phone.locator(".triage .stage > img")).to_be_visible()

    before = check_room(phone, size[1], "with the Storyboard entry")["picture"]
    entry = phone.get_by_role("button", name="Storyboard from this", exact=True)
    expect(entry).to_be_hidden()
    phone.get_by_role("button", name=re.compile("More info")).click()
    expect(entry).to_be_visible()
    expect(phone.get_by_role("button", name="Branch take", exact=True)).to_have_count(0)
    assert phone.locator(".triage .stage > img").bounding_box()["height"] == before["height"]

    prepared = asked(phone, gateway, "Storyboard from this", "the harbour")
    assert prepared["action_request"] == {
        "action": "storyboard_from_image",
        "params": {"step": "prepare", "text": "the harbour"},
    }
    shown = summary(
        gateway,
        "storyboard_from_image",
        "Storyboard from this picture",
        "Title: the harbour",
        jobs=0,
    )
    gateway.acknowledge(prepared["record_id"], receipt={"action_summary": shown})
    expect(phone.get_by_text("Title: the harbour")).to_be_visible()
    expect(phone.get_by_role("button", name="Queue", exact=True)).to_have_count(0)
    phone.get_by_role("button", name="Create", exact=True).click()

    made = {"storyboard_id": "a" * 32, "title": "the harbour"}
    gateway.acknowledge(
        confirmed(gateway, prepared)["record_id"],
        receipt={"action_summary": shown, "result": {"storyboard_from_image": made}},
    )
    expect(
        phone.get_by_role("heading", name="Storyboard from this: saved", exact=True)
    ).to_be_visible()
    expect(
        phone.get_by_text('The Storyboard "the harbour" is on the PC. Nothing was queued.')
    ).to_be_visible()


@pytest.mark.parametrize("size", SIZES)
def test_a_clip_offers_a_storyboard_and_another_take_under_more(phone, gateway, size) -> None:
    start(phone, gateway, size, clips=("a",), source=())
    open_clips(phone, 1)

    before = room(phone, size[1], "with the Storyboard entries")["clip"]
    take = phone.get_by_role("button", name="Branch take", exact=True)
    expect(take).to_be_hidden()
    phone.get_by_role("button", name="More", exact=True).click()
    expect(
        phone.get_by_role("button", name="Storyboard from this clip", exact=True)
    ).to_be_visible()
    expect(take).to_be_visible()
    expect(phone.get_by_role("button", name="Storyboard from this", exact=True)).to_have_count(0)
    assert room(phone, size[1], "with More open")["clip"] == before

    prepared = asked(phone, gateway, "Branch take", "she looks back")
    assert prepared["action_request"] == {
        "action": "branch_take",
        "params": {"step": "prepare", "text": "she looks back"},
    }
    shown = summary(gateway, "branch_take", "Branch this take", "Another take of shot 2", jobs=1)
    gateway.acknowledge(prepared["record_id"], receipt={"action_summary": shown})
    expect(phone.get_by_text("Another take of shot 2")).to_be_visible()
    phone.get_by_role("button", name="Queue", exact=True).click()

    gateway.acknowledge(
        confirmed(gateway, prepared)["record_id"],
        receipt={"job_ids": ["b" * 32], "action_summary": shown},
    )
    expect(phone.get_by_role("heading", name="Branch take: queued")).to_be_visible()


def test_a_video_that_is_not_a_take_says_so(phone, gateway) -> None:
    start(phone, gateway, SIZES[1], clips=("a",), source=())
    open_clips(phone, 1)
    phone.get_by_role("button", name="More", exact=True).click()

    prepared = asked(phone, gateway, "Branch take", "")
    assert prepared["action_request"]["params"] == {"step": "prepare"}
    gateway.acknowledge(
        prepared["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={"detail": "not_a_take"},
    )

    expect(phone.get_by_text("so there is no shot to branch", exact=False)).to_be_visible()
