"""MOTION-PROMPTS in a real browser: motion words to pick from in the clip sheets (saved, suggested by the PC's AI,
from kept clips), and ☆ to save the sheet's words. The PC is stood in through the real sync API; words are neutral
samples."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, open_action, wait_for
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_assist import SUGGESTION_ID, answer, asked
from tests.phone_e2e.test_clip_lab import FULL, engine, paired, publish_engines
from tests.phone_e2e.test_clip_review import open_clips, start
from tests.phone_e2e.test_continue_clip import publish_clip
from tests.phone_e2e.test_rework_settings import actions

BODY = {
    "can_save": True,
    "saved": [
        {
            "text": "a small wave at the camera",
            "name": "Little wave",
            "id": "clip-0001",
            "revision": 1,
        }
    ],
    "kept": [
        {"text": "turns to look out of the window", "kept": 2, "tried": 3, "rating": 4.5},
        {"text": "x" * 300, "kept": 1, "tried": 1},
    ],
}


def publish_motion(gateway, body: dict[str, Any] = BODY) -> None:
    section = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": "motion_prompts",
        "revision": hashlib.sha256(json.dumps(body).encode()).hexdigest(),
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put("/sync/v1/catalog-sections/motion_prompts", json=section)
    assert response.status_code == 200, response.text


def publish_line_engines(gateway, *, item_motion: bool = True) -> None:
    """The engines section of a PC that does (or does not yet) take a motion line of its own for each picture."""

    batch: dict[str, Any] = {"max_items": 50}
    if item_motion:
        batch["item_motion"] = True
    body = {"engines": [engine(FULL, "A14B full picture", recommended=True)], "batch": batch}
    section = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": "engines",
        "revision": hashlib.sha256(json.dumps(body).encode()).hexdigest(),
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put("/sync/v1/catalog-sections/engines", json=section)
    assert response.status_code == 200, response.text


def controls(gateway, control: str, step: str) -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] == "control_request"
        and record["control_request"]["control"] == control
        and record["control_request"]["params"]["step"] == step
    ]


def make_clip_sheet(phone, gateway) -> dict[str, str]:
    item = gateway.publish("one")
    publish_engines(gateway)
    publish_motion(gateway)
    paired(phone, gateway)
    phone.set_viewport_size(viewport(PHONE))
    phone.get_by_role("button", name="Review all (1)").click()
    expect(phone.locator(".motion-tool")).to_have_count(
        0
    )  # nothing on the review screen: the picture keeps its room
    open_action(phone, "Make video")
    return item


def fits_the_phone(phone) -> None:
    width = phone.evaluate("document.documentElement.scrollWidth")
    assert width <= PHONE[0], f"no sideways scrolling: {width}"
    box = phone.locator(".sheet .motion-tool").bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= PHONE[0], box


def test_saved_and_kept_motion_words_fill_the_make_clip_sheet(phone, gateway) -> None:
    make_clip_sheet(phone, gateway)
    phone.get_by_role("button", name="Motion ideas ▸").click()

    expect(phone.get_by_text("a small wave at the camera")).to_be_visible()
    expect(phone.get_by_text("Saved as Little wave")).to_be_visible()
    phone.get_by_role("tab", name="From kept clips").click()
    expect(phone.get_by_text("Worked in 2 of 3 clips · rated 4.5")).to_be_visible()
    fits_the_phone(phone)

    phone.get_by_text("turns to look out of the window").click()
    expect(phone.get_by_label("Motion words")).to_have_value("turns to look out of the window")
    assert not actions(gateway, "prepare"), "picking only fills the form"


def test_suggested_asks_the_pcs_ai_for_this_picture_and_fills_on_pick(phone, gateway) -> None:
    item = make_clip_sheet(phone, gateway)
    gateway.outbox_page()  # the PC is there
    phone.get_by_role("button", name="Motion ideas ▸").click()
    phone.get_by_role("tab", name="Suggested").click()
    phone.get_by_role("button", name="Suggest ✦").click()

    record = asked(gateway)
    assert record["control_request"] == {
        "control": "assist",
        "target": {"item": item},
        "params": {"step": "prepare", "ask": "motion_ideas", "for": "make_video"},
    }
    answer(
        gateway,
        record,
        "make_video",
        {
            "values": {"motion": "leaves drift past"},
            "label": "leaves drift past",
            "why": "For this picture.",
        },
        {"values": {"motion": "<b>the door</b> opens"}, "label": "x", "why": "For this picture."},
        ask="motion_ideas",
    )
    expect(phone.get_by_text("<b>the door</b> opens")).to_be_visible()
    assert phone.locator(".sheet b").count() == 0  # the AI's words are text
    fits_the_phone(phone)
    phone.get_by_text("leaves drift past").click()
    expect(phone.get_by_label("Motion words")).to_have_value("leaves drift past")
    assert not actions(gateway, "prepare")


def test_the_star_saves_the_sheets_words_after_the_pcs_summary(phone, gateway) -> None:
    make_clip_sheet(phone, gateway)
    phone.get_by_label("Motion words").fill("the camera  pans left")
    phone.get_by_role("button", name="Save to my motion prompts").click()

    (prepare,) = wait_for(
        lambda: controls(gateway, "recipe_save", "prepare"), what="the save's summary ask"
    )
    assert prepare["control_request"]["target"] == {"recipe": None}
    assert prepare["control_request"]["params"] == {
        "step": "prepare",
        "name": "the camera pans left",
        "for": "make_video",
        "values": {"motion": "the camera pans left"},
        "settings_version": 1,
    }
    summary = {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "recipe_save",
        "revision": "c" * 64,
        "title": "Save a recipe",
        "lines": ["Saves Motion words for Make a clip."],
        "job_count": 0,
        "queue_position": "none",
        "warnings": [],
    }
    gateway.acknowledge(prepare["record_id"], receipt={"action_summary": summary})
    phone.get_by_role("button", name="Save", exact=True).click()
    (confirm,) = wait_for(
        lambda: controls(gateway, "recipe_save", "confirm"), what="the save's confirm"
    )
    assert confirm["control_request"]["params"]["summary_revision"] == "c" * 64
    gateway.acknowledge(confirm["record_id"])
    expect(
        phone.get_by_text("Saved “the camera pans left” to your motion prompts.")
    ).to_be_visible()


def test_continue_fills_what_happens_next_and_has_no_star(phone, gateway) -> None:
    publish_clip(gateway)
    publish_engines(gateway)
    publish_motion(gateway)
    paired(phone, gateway)
    phone.set_viewport_size(viewport(PHONE))
    phone.get_by_role("button", name="Review all (1)").click()
    open_action(phone, "Continue clip")

    expect(phone.get_by_role("button", name="Save to my motion prompts")).to_have_count(0)
    phone.get_by_role("button", name="Motion ideas ▸").click()
    phone.get_by_text("a small wave at the camera").click()
    expect(phone.get_by_role("textbox", name="Motion", exact=True)).to_have_value(
        "a small wave at the camera"
    )
    fits_the_phone(phone)


def test_a_pc_without_the_list_says_so(phone, gateway) -> None:
    gateway.publish("one")
    publish_engines(gateway)
    paired(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()
    open_action(phone, "Make video")
    phone.get_by_role("button", name="Motion ideas ▸").click()
    expect(phone.get_by_text("The PC has not sent its motion prompts yet.")).to_be_visible()
    assert SUGGESTION_ID  # the shared answer helper is the P7 one


def branch_box(phone, gateway, *, item_motion: bool = True):
    """Branch take's words box on a clip, with Motion ideas open on a 375 px phone."""

    publish_line_engines(gateway, item_motion=item_motion)
    publish_motion(gateway)
    start(phone, gateway, PHONE, clips=("a",), source=())
    gateway.outbox_page()  # the PC is there
    open_clips(phone, 1)
    phone.get_by_role("button", name="More", exact=True).click()
    phone.get_by_role("button", name="Branch take", exact=True).click()
    phone.get_by_role("button", name="Motion ideas ▸").click()
    return phone.get_by_role("textbox", name="Branch take", exact=True)


def test_branch_take_offers_the_motion_ideas_that_fit_its_box(phone, gateway) -> None:
    box = branch_box(phone, gateway)
    expect(phone.get_by_role("button", name="Save to my motion prompts")).to_have_count(0)
    phone.get_by_role("tab", name="From kept clips").click()
    expect(phone.get_by_text("turns to look out of the window")).to_be_visible()
    expect(phone.get_by_text("x" * 300)).to_have_count(0)  # longer than the box takes

    phone.get_by_role("tab", name="Suggested").click()
    phone.get_by_role("button", name="Suggest ✦").click()
    record = asked(gateway)
    assert record["control_request"]["params"] == {
        "step": "prepare",
        "ask": "motion_ideas",
        "for": "branch_take",
    }
    answer(
        gateway,
        record,
        "branch_take",
        {"values": {"motion": "y" * 201}, "label": "y", "why": "w"},
        {"values": {"motion": "leaves drift past"}, "label": "x", "why": "w"},
        ask="motion_ideas",
    )
    expect(phone.get_by_text("leaves drift past")).to_be_visible()
    expect(phone.get_by_text("y" * 201)).to_have_count(0)
    fits_the_phone(phone)
    phone.get_by_text("leaves drift past").click()
    expect(box).to_have_value("leaves drift past")
    assert not actions(gateway, "prepare"), "picking only fills the box"

    phone.get_by_role("button", name="Ask the PC", exact=True).click()
    (prepared,) = wait_for(lambda: actions(gateway, "prepare"), what="the prepare request")
    assert prepared["action_request"] == {
        "action": "branch_take",
        "params": {"step": "prepare", "text": "leaves drift past"},
    }


def test_an_older_pc_is_not_asked_about_a_branch_take(phone, gateway) -> None:
    branch_box(phone, gateway, item_motion=False)
    expect(phone.get_by_role("tab", name="Saved")).to_be_visible()
    expect(phone.get_by_role("tab", name="Suggested")).to_have_count(0)
