"""PHONE-AI-ASKS in a real browser: a form says whether the PC's AI would answer, and an answer outlives the form.

- the PC's "assist" section is one short line beside the AI buttons; with none, and on the review screen, nothing;
- a PC that is away is said to be away, whatever it published last;
- an ask goes on when its sheet is closed: the answer is there when the sheet is opened again, once in full and after
  that behind one button, until it is cleared;
- Motion ideas opens on Suggested while an answer has not been seen, and on Saved after that;
- "Stop waiting" and a refusal that was read leave nothing behind.

The PC (and its AI) is played through the sync API; words are neutral samples.
"""

from __future__ import annotations

import hashlib
import json

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, open_action, wait_for
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_assist import answer, answer_summary, asked, assists, fits_the_phone
from tests.phone_e2e.test_clip_lab import paired, publish_engines
from tests.phone_e2e.test_motion_ideas import publish_motion
from tests.phone_e2e.test_rework_settings import actions

IDEA = {
    "values": {"motion": "she waves slowly"},
    "label": "Motion words",
    "why": "Calmer motion.",
}


def publish_ready(gateway, state: str) -> None:
    body = {"state": state}
    response = gateway.sync.put(
        "/sync/v1/catalog-sections/assist",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": "assist",
            "revision": hashlib.sha256(json.dumps(body).encode()).hexdigest(),
            "published_at": gateway.clock.stamp(),
            "truncated": False,
            "body": body,
        },
    )
    assert response.status_code == 200, response.text


def clip_sheet(phone, gateway, *, state: str = "") -> None:
    """The Make a clip sheet of one picture, on a 375 x 812 phone, with the PC there."""

    gateway.publish("one")
    publish_engines(gateway)
    publish_motion(gateway)
    if state:
        publish_ready(gateway, state)
    paired(phone, gateway)
    phone.set_viewport_size(viewport(PHONE))
    phone.get_by_role("button", name="Review all (1)").click()
    gateway.outbox_page()
    expect(phone.locator(".ai-state")).to_have_count(0)
    open_action(phone, "Make video")


def close(phone) -> None:
    phone.locator(".sheet").get_by_role("button", name="Cancel", exact=True).last.click()
    expect(phone.locator(".sheet")).to_have_count(0)


def ask_what_next(phone) -> None:
    phone.get_by_role("button", name="What next? ✦").click()
    phone.get_by_role("button", name="Ask the AI").click()


@pytest.mark.parametrize(
    ("state", "line"),
    [
        ("ready", "AI ready"),
        ("pc_only", "AI worker away: the PC's own AI answers"),
        ("generating", "The AI runs when the queue is idle"),
    ],
)
def test_the_form_says_whether_the_ai_would_answer(phone, gateway, state, line) -> None:
    clip_sheet(phone, gateway, state=state)
    expect(phone.locator(".assist .ai-state")).to_have_text(line)
    fits_the_phone(phone)


def test_only_the_worker_reads_pictures_so_motion_ideas_say_so(phone, gateway) -> None:
    clip_sheet(phone, gateway, state="pc_only")
    phone.get_by_role("button", name="Motion ideas ▸").click()
    expect(phone.locator(".motion-panel .ai-state")).to_have_count(0)  # Saved asks nobody
    phone.get_by_role("tab", name="Suggested").click()
    expect(phone.locator(".motion-panel .ai-state")).to_have_text("AI worker away")


def test_a_pc_that_is_away_is_said_to_be_away(phone, gateway) -> None:
    gateway.publish("one")
    publish_engines(gateway)
    publish_ready(gateway, "ready")
    paired(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()
    open_action(phone, "Make video")  # no PC has read the outbox yet
    expect(phone.locator(".assist .ai-state")).to_have_text("PC away")


def test_a_pc_that_does_not_say_leaves_the_form_as_it_was(phone, gateway) -> None:
    clip_sheet(phone, gateway)
    expect(phone.locator(".assist .ai-state")).to_be_hidden()
    expect(phone.locator(".assist .ai-state")).to_have_text("")


def test_an_answer_outlives_its_sheet_until_it_is_cleared(phone, gateway) -> None:
    clip_sheet(phone, gateway)
    ask_what_next(phone)
    record = asked(gateway)
    close(phone)
    answer(gateway, record, "make_video", IDEA)

    open_action(phone, "Make video")
    expect(phone.get_by_text("Calmer motion.")).to_be_visible()  # not seen yet: at once
    fits_the_phone(phone)
    close(phone)

    open_action(phone, "Make video")
    expect(phone.get_by_text("Calmer motion.")).to_have_count(0)  # seen: one button
    phone.get_by_role("button", name="Last answer (just now) ▸").click()
    phone.get_by_role("button", name="Apply", exact=True).click()
    expect(phone.get_by_label("Motion words")).to_have_value("she waves slowly")
    assert not actions(gateway, "prepare"), "an answer queues nothing"

    phone.get_by_role("button", name="Clear", exact=True).click()
    expect(phone.locator(".assist-panel")).to_be_empty()
    close(phone)
    open_action(phone, "Make video")
    expect(phone.locator(".assist-panel")).to_be_empty()
    assert not assists(gateway), "nothing was asked twice"


def test_motion_ideas_open_on_an_answer_that_was_not_seen(phone, gateway) -> None:
    clip_sheet(phone, gateway)
    phone.get_by_role("button", name="Motion ideas ▸").click()
    phone.get_by_role("tab", name="Suggested").click()
    phone.get_by_role("button", name="Suggest ✦").click()
    record = asked(gateway)
    phone.get_by_role("tab", name="Saved").click()  # another tab does not lose the ask
    phone.get_by_role("tab", name="Suggested").click()
    expect(phone.get_by_text("Waiting for the AI's answer", exact=False)).to_be_visible()
    close(phone)
    answer(
        gateway,
        record,
        "make_video",
        {"values": {"motion": "leaves drift past"}, "label": "x", "why": "For this picture."},
        ask="motion_ideas",
    )

    open_action(phone, "Make video")
    expect(phone.locator(".assist-panel")).to_be_empty()  # each ask has its own place
    phone.get_by_role("button", name="Motion ideas ▸").click()
    expect(phone.get_by_role("tab", name="Suggested")).to_have_attribute("aria-selected", "true")
    expect(phone.get_by_text("leaves drift past")).to_be_visible()
    close(phone)

    open_action(phone, "Make video")
    phone.get_by_role("button", name="Motion ideas ▸").click()
    expect(phone.get_by_role("tab", name="Saved")).to_have_attribute("aria-selected", "true")
    phone.get_by_role("tab", name="Suggested").click()
    phone.get_by_text("leaves drift past").click()
    expect(phone.get_by_label("Motion words")).to_have_value("leaves drift past")


def test_an_ask_that_was_stopped_or_refused_leaves_nothing_behind(phone, gateway) -> None:
    clip_sheet(phone, gateway)
    ask_what_next(phone)
    asked(gateway)
    phone.get_by_role("button", name="Stop waiting").click()
    expect(phone.locator(".assist-panel")).to_be_empty()
    wait_for(lambda: not assists(gateway), what="the ask taken back")
    close(phone)

    open_action(phone, "Make video")
    expect(phone.locator(".assist-panel")).to_be_empty()
    ask_what_next(phone)
    record = asked(gateway)
    close(phone)
    gateway.acknowledge(
        record["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={
            "detail": "assist_unavailable",
            "result": {
                "assist": {
                    "ask": "rework_advice",
                    "for": "make_video",
                    "unavailable": "worker_away",
                }
            },
        },
    )

    open_action(phone, "Make video")
    expect(phone.get_by_text("The AI worker did not answer", exact=False)).to_be_visible()
    close(phone)
    open_action(phone, "Make video")
    expect(phone.locator(".assist-panel")).to_be_empty()


FINDING = "Used what the AI saw: hands, bottom left; face, top (unverified)"
KEPT = "Used what you keep with this model: 30 steps kept more often (a tendency, not proof)"


@pytest.mark.parametrize(
    "used",
    [[FINDING], [KEPT], [FINDING, KEPT], []],
    ids=["a_finding", "what_you_keep", "both", "neither"],
)
def test_the_answer_says_what_went_into_the_question(phone, gateway, used) -> None:
    clip_sheet(phone, gateway)
    phone.get_by_role("button", name="What next? ✦").click()
    box = phone.get_by_text("It does not see the picture.", exact=False)
    expect(box).to_contain_text("It may also read what you keep with this model.")
    phone.get_by_role("button", name="Ask the AI").click()
    record = asked(gateway)
    summary = answer_summary(gateway)
    result = {"ask": "rework_advice", "for": "make_video", "suggestion_id": "e" * 64}
    result |= {"suggestions": [IDEA], "by": "local", "preview": False}
    gateway.acknowledge(
        record["record_id"],
        receipt={
            # A line of another start is not one of these and is not drawn.
            "action_summary": {**summary, "lines": [*summary["lines"], *used, "Used no other."]},
            "result": {"assist": result},
        },
    )
    line = phone.locator(".assist-panel").get_by_text("Used ", exact=False)

    expect(phone.get_by_text("Calmer motion.")).to_be_visible()
    expect(line).to_have_text(used)
    fits_the_phone(phone)

    close(phone)
    open_action(phone, "Make video")
    phone.get_by_role("button", name="Last answer (just now) ▸").click()
    expect(phone.get_by_text("Calmer motion.")).to_be_visible()
    expect(line).to_have_text(used)  # kept with the answer
