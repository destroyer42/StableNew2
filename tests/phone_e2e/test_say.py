"""PHONE-AI-SAY in a real browser: type what you want, and the chosen action's own form opens with its
suggestions as cards. Nothing is put into the form without a tap.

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
TWO = {"ad_denoise": 0.55, "prompt_extra": "softer light"}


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
    gateway,
    record,
    action: str,
    offered: list[str],
    values: dict[str, Any],
    clamped: str = "",
    **extra: Any,
) -> None:
    answer(
        gateway,
        record,
        "say",
        # One entry for each setting, as the PC sends rework-advice.
        *(
            {
                "values": {key: value},
                "label": f"Change {key}",
                "why": "From your words.",
                **({"note": "clamped"} if key == clamped else {}),
            }
            for key, value in values.items()
        ),
        ask="phone_action",
        action=action,
        offered=offered,
        **extra,
    )


def cards(phone):
    return hook(phone, "say.suggestion")


def use(phone, index: int):
    return hook(cards(phone).nth(index), "say.use")


def unused(phone, index: int) -> None:
    expect(use(phone, index)).to_be_enabled()
    expect(use(phone, index)).to_have_text(label("say.use"))


def used(phone, index: int) -> None:
    expect(use(phone, index)).to_be_disabled()
    expect(use(phone, index)).to_have_text(label("say.used"))


def prepared(gateway, record, **receipt: Any) -> None:
    gateway.acknowledge(record["record_id"], receipt=receipt)


def fix_face_form(phone, gateway, values: dict[str, Any]) -> dict[str, Any]:
    """Say something, and answer the chosen Fix face form; returns the request that opened it."""

    picture(phone, gateway)
    ask(phone, "rework", "fix the face, change it more")
    chosen(gateway, asked(gateway), "fix_face", ["fix_face"], values)
    first = unanswered(gateway, "prepare")
    prepared(gateway, first, action_summary=summary(gateway, "a" * 64), settings=FIX_FACE)
    expect(cards(phone)).to_have_count(len(values))
    return first


def test_a_sentence_opens_the_form_unfilled_and_a_tap_fills_only_that_card(phone, gateway) -> None:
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

    chosen(gateway, record, "fix_face", ["fix_face", "make_video"], TWO)
    first = unanswered(gateway, "prepare")  # the action's own form, opened the usual way
    prepared(gateway, first, action_summary=summary(gateway, "a" * 64), settings=FIX_FACE)

    expect(cards(phone)).to_have_count(2)
    expect(cards(phone).first).to_be_visible()  # with "Adjust settings" still folded away
    expect(cards(phone).first).to_contain_text("Change ad_denoise")
    expect(cards(phone).first).to_contain_text("From your words.")
    expect(phone.locator("#sheet .adjust")).to_have_js_property("open", False)
    expect(phone.locator(".sheet .setting-from")).to_have_count(0)

    use(phone, 0).click()
    expect(phone.locator("#sheet .adjust")).to_have_js_property("open", True)
    expect(phone.locator(".sheet .setting-from")).to_have_text(["suggested"])
    used(phone, 0)
    unused(phone, 1)

    phone.locator("#sheet button.primary:visible").click()  # Check the changes
    second = unanswered(gateway, "prepare")
    assert second["action_request"]["params"] == {
        "step": "prepare",
        "settings": {"ad_denoise": TWO["ad_denoise"]},
        "assist": {"suggestion_id": SUGGESTION_ID},
    }
    prepared(gateway, second, action_summary=summary(gateway, "b" * 64), settings=FIX_FACE)

    expect(cards(phone)).to_have_count(2)  # the form is drawn again, and so are its cards
    used(phone, 0)
    unused(phone, 1)
    fits(phone)
    assert not actions(gateway, "confirm")


def test_a_form_queued_without_a_tap_sends_no_suggestion(phone, gateway) -> None:
    first = fix_face_form(phone, gateway, {**TWO, "sampler": "other"})
    params = first["action_request"]["params"]
    assert "settings" not in params and "assist" not in params

    queue = phone.locator("#sheet .sheet-actions button.primary:visible")
    queue.scroll_into_view_if_needed()  # three cards, and the sheet still reaches its button
    expect(queue).to_be_in_viewport()
    fits(phone)
    queue.click()

    assert unanswered(gateway, "confirm")["action_request"]["params"] == {
        "step": "confirm",
        "prepared_record": first["record_id"],
        "summary_revision": "a" * 64,
    }
    assert not actions(gateway, "prepare")


def test_a_clip_form_takes_only_the_tapped_cards_and_keeps_them_after_back(phone, gateway) -> None:
    gateway.publish("one")
    publish_engines(gateway)
    publish_say(gateway)
    paired(phone, gateway)
    phone.set_viewport_size(viewport(PHONE))
    hook(phone, "inbox.review-all").click()
    ready(phone)

    ask(phone, "clip", SENTENCE)
    record = asked(gateway)
    wanted = {"duration_seconds": 3.1, "motion": "she turns slowly", "no_such_setting": 1}
    chosen(gateway, record, "make_video", ["make_video"], wanted, clamped="duration_seconds")

    note = hook(phone, "clips.suggested")
    ask_pc = phone.locator("#sheet .sheet-actions button.primary")
    buttons = phone.locator("#sheet .sheet-actions button")
    clip_summary = {**summary(gateway, "a" * 64), "action": "make_video", "title": "Make a clip"}

    def asked_for_a_clip() -> dict[str, Any]:
        ask_pc.click()
        found = unanswered(gateway, "prepare")
        prepared(gateway, found, action_summary=clip_summary)
        expect(buttons).to_have_count(2)  # the summary: Back, then Queue (waiting has one button)
        buttons.first.click()  # Back
        return found["action_request"]["params"]

    expect(cards(phone)).to_have_count(3)
    expect(cards(phone).first).to_be_in_viewport(
        ratio=1
    )  # seen as the form opens, above its default values
    expect(cards(phone).first).to_contain_text(label("say.kept").strip())
    expect(note).not_to_be_visible()
    expect(hook(phone, "say.why")).to_have_count(0)
    assert not actions(gateway, "prepare"), "only Ask the PC asks for the clip"

    untouched = asked_for_a_clip()
    assert not untouched.get("settings") and "assist" not in untouched

    expect(cards(phone)).to_have_count(3)
    expect(cards(phone).first).to_be_in_viewport(ratio=1)  # and again after Back
    unused(phone, 0)
    use(phone, 0).click()
    use(phone, 2).click()  # a setting this form does not have
    expect(note).to_be_visible()
    fits(phone)

    params = asked_for_a_clip()
    assert params["settings"] == {"duration_seconds": 3.0625}
    assert params["assist"] == {"suggestion_id": SUGGESTION_ID}
    assert "recipe" not in params

    used(phone, 0)
    unused(phone, 1)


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
    expect(cards(phone)).to_have_count(0)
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
