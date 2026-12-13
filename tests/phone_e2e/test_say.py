"""PHONE-AI-SAY in a real browser: type what you want, and the chosen action's own form opens filled in.

The PC (and its AI) is played through the sync API. Asking queues nothing; only the form's own summary does.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, pair, ready
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_assist import SUGGESTION_ID, answer, asked, assists
from tests.phone_e2e.test_clip_lab import paired, publish_engines
from tests.phone_e2e.test_rework_settings import FIX_FACE, actions, summary, unanswered
from tests.review_gateway_service.labels_file import label

SENTENCE = "make this a slow 3-second clip"


def publish_say(gateway, *, say: bool = True) -> None:
    """The PC's "assist" section; an older PC leaves ``say`` out."""

    body: dict[str, Any] = {"state": "ready", **({"say": True} if say else {})}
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
    gateway.outbox_page()  # the PC is there


def picture(phone, gateway, *, say: bool = True) -> dict[str, str]:
    item = gateway.publish("one")
    publish_say(gateway, say=say)
    pair(phone, gateway, scopes=("review", "queue"))
    phone.set_viewport_size(viewport(PHONE))
    hook(phone, "inbox.review-all").click()
    ready(phone)
    return item


def in_sheet(phone):
    """The button on the open workflow sheet (the folded "More info" panel holds one too)."""

    return phone.locator("#sheet [data-hook='say.open']")


def fits(phone) -> None:
    width = phone.evaluate("document.documentElement.scrollWidth")
    assert width <= PHONE[0], f"no sideways scrolling: {width}"


def ask(phone, place: str, words: str) -> None:
    hook(phone, f"triage.open-{place}").click()
    in_sheet(phone).click()
    hook(phone, "say.words").fill(words)
    hook(phone, "say.ask").click()


def chosen(
    gateway, record, action: str, offered: list[str], values: dict[str, Any], **extra: Any
) -> None:
    answer(
        gateway,
        record,
        "say",
        # One entry for each setting, as the PC sends rework-advice.
        *(
            {"values": {key: value}, "label": "Suggested", "why": "From your words."}
            for key, value in values.items()
        ),
        ask="phone_action",
        action=action,
        offered=offered,
        **extra,
    )


def test_a_sentence_opens_the_chosen_form_filled_and_only_the_owner_queues(phone, gateway) -> None:
    item = picture(phone, gateway)
    expect(phone.locator("[data-hook='say.open']:visible")).to_have_count(
        0
    )  # not on the review screen itself

    ask(phone, "rework", "fix\u0007 the   face, change it more")
    record = asked(gateway)
    assert record["control_request"] == {
        "control": "assist",
        "target": {"item": item},
        "params": {
            "step": "prepare",
            "ask": "phone_action",
            "for": "say",
            "text": "fix the face, change it more",
        },
    }
    assert not actions(gateway, "prepare")

    two = {"ad_denoise": 0.55, "prompt_extra": "softer light"}
    chosen(gateway, record, "fix_face", ["fix_face", "make_video"], two)
    first = unanswered(gateway, "prepare")  # the action's own form, opened the usual way
    gateway.acknowledge(
        first["record_id"],
        receipt={"action_summary": summary(gateway, "a" * 64), "settings": FIX_FACE},
    )

    expect(phone.locator(".sheet .setting-from")).to_have_text(["suggested", "suggested"])
    phone.locator("#sheet button.primary:visible").click()  # Check the changes
    second = unanswered(gateway, "prepare")
    assert second["action_request"]["params"] == {
        "step": "prepare",
        "settings": two,
        "assist": {"suggestion_id": SUGGESTION_ID},
    }
    assert not actions(gateway, "confirm")


def test_a_sentence_fills_a_clip_form_and_its_job_names_the_suggestion(phone, gateway) -> None:
    gateway.publish("one")
    publish_engines(gateway)
    publish_say(gateway)
    paired(phone, gateway)
    hook(phone, "inbox.review-all").click()
    ready(phone)

    ask(phone, "clip", SENTENCE)
    record = asked(gateway)
    chosen(
        gateway,
        record,
        "make_video",
        ["make_video"],
        {"duration_seconds": 3.1, "motion": "she turns slowly", "no_such_setting": 1},
    )

    note = hook(phone, "clips.suggested")
    expect(note).to_be_visible()
    expect(note).to_contain_text("motion words")
    expect(hook(phone, "say.why")).to_have_count(0)
    assert not actions(gateway, "prepare"), "only Ask the PC asks for the clip"
    phone.locator("#sheet .sheet-actions button.primary").click()
    params = unanswered(gateway, "prepare")["action_request"]["params"]
    assert params["settings"] == {"duration_seconds": 3.0625, "motion": "she turns slowly"}
    assert params["assist"] == {"suggestion_id": SUGGESTION_ID}
    assert "recipe" not in params and "no_such_setting" not in params["settings"]


def test_a_sentence_that_names_no_setting_opens_the_plain_form(phone, gateway) -> None:
    picture(phone, gateway)
    ask(phone, "rework", "fix the face")
    chosen(gateway, asked(gateway), "fix_face", ["fix_face"], {})

    first = unanswered(gateway, "prepare")
    gateway.acknowledge(
        first["record_id"],
        receipt={"action_summary": summary(gateway, "a" * 64), "settings": FIX_FACE},
    )

    expect(phone.locator("#sheet .adjust")).to_be_visible()
    expect(hook(phone, "say.why")).to_have_count(0)
    expect(hook(phone, "say.retry")).to_have_count(0)
    expect(phone.locator(".sheet .setting-from")).to_have_count(0)
    assert not actions(gateway, "confirm")


def second_step_failed(gateway, record, reason: str, **extra: Any) -> None:
    """The action was picked, and the question about its settings then ended without any."""

    answer(
        gateway,
        record,
        "say",
        ask="phone_action",
        action="fix_face",
        offered=["fix_face"],
        unavailable=reason,
        **extra,
    )


def test_a_form_opened_without_settings_says_why(phone, gateway) -> None:
    picture(phone, gateway)
    ask(phone, "rework", SENTENCE)
    second_step_failed(gateway, asked(gateway), "timed_out")

    first = unanswered(gateway, "prepare")
    gateway.acknowledge(
        first["record_id"],
        receipt={"action_summary": summary(gateway, "a" * 64), "settings": FIX_FACE},
    )

    why = hook(phone, "say.why")
    expect(why).to_be_visible()
    expect(why).to_contain_text("took too long and was stopped")
    expect(why).to_contain_text("No settings were suggested.")
    fits(phone)
    assert not actions(gateway, "confirm")


def test_a_refused_second_question_offers_the_retry_before_anything_opens(phone, gateway) -> None:
    picture(phone, gateway)
    ask(phone, "rework", SENTENCE)
    second_step_failed(gateway, asked(gateway), "refused", retry="uncensored")

    expect(hook(phone, "say.why")).to_contain_text("would not answer this")
    expect(hook(phone, "say.open-action")).to_be_visible()
    assert not actions(gateway, "prepare")

    hook(phone, "say.retry").click()
    again = asked(gateway)["control_request"]["params"]
    assert again["retry"] == "uncensored" and again["text"] == SENTENCE
    assert not actions(gateway, "prepare")


def test_none_of_these_says_what_the_phone_can_do_and_opens_nothing(phone, gateway) -> None:
    picture(phone, gateway)
    ask(phone, "rework", "email this to a friend")
    chosen(gateway, asked(gateway), "none", ["fix_face", "make_video"], {})

    expect(hook(phone, "say.none")).to_have_text(label("say.none"))
    expect(hook(phone, "say.offered").locator("li")).to_have_count(2)
    expect(hook(phone, "say.open-action")).to_have_count(0)
    fits(phone)
    assert not actions(gateway, "prepare")


def test_a_words_box_takes_the_sentence_only_on_a_press_and_only_this_time(phone, gateway) -> None:
    picture(phone, gateway)
    ask(phone, "rework", "a red coat instead")
    record = asked(gateway)  # the PC's answer says back what was asked
    chosen(gateway, record, "prompt_tweak", ["prompt_tweak"], {}, said="a red coat instead")

    box = phone.locator("#sheet input[maxlength='200']")
    expect(box).to_have_value("")
    expect(hook(phone, "say.why")).to_have_count(0)  # it has no settings to ask about
    hook(phone, "say.use-words").click()
    expect(box).to_have_value("a red coat instead")

    phone.locator("#sheet .sheet-actions button").first.click()  # Cancel
    hook(phone, "triage.open-rework").click()
    phone.locator("#sheet .fixes button").last.click()
    expect(box).to_be_visible()
    expect(hook(phone, "say.use-words")).to_have_count(0)
    assert not actions(gateway, "prepare")


def test_more_info_offers_the_box_too(phone, gateway) -> None:
    picture(phone, gateway)
    hook(phone, "triage.position").click()
    hook(phone, "say.open").click()
    expect(hook(phone, "say.words")).to_be_visible()
    fits(phone)
    assert not assists(gateway)


def test_an_older_pc_offers_no_box(phone, gateway) -> None:
    picture(phone, gateway, say=False)
    hook(phone, "triage.open-rework").click()
    expect(hook(phone, "triage.tool-sheet")).to_be_visible()
    expect(hook(phone, "say.open")).to_have_count(0)
    assert not assists(gateway)


def test_a_pc_that_cannot_answer_says_why(phone, gateway) -> None:
    picture(phone, gateway)
    ask(phone, "rework", SENTENCE)
    record = asked(gateway)
    gateway.acknowledge(
        record["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={
            "detail": "assist_unavailable",
            "result": {
                "assist": {"ask": "phone_action", "for": "say", "unavailable": "generating"}
            },
        },
    )

    expect(hook(phone, "say.panel")).to_contain_text("The PC is making pictures or clips")
    fits(phone)
    assert not actions(gateway, "prepare")
