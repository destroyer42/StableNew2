"""An AI suggestion on a one-item clip form, in a real browser: it fills every setting the form has, says what it could
not set, changes nothing else, and its id goes with the request. The PC (and its AI) is played through the sync API."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e import test_clip_helpers as helper_forms
from tests.phone_e2e import test_continue_clip as continuing
from tests.phone_e2e.harness import hook, open_action
from tests.phone_e2e.test_assist import SUGGESTION_ID, answer, asked
from tests.phone_e2e.test_clip_lab import latest, paired, publish_engines, summary
from tests.phone_e2e.test_motion_ideas import make_clip_sheet
from tests.review_gateway_service.labels_file import label

ASSIST = {"suggestion_id": SUGGESTION_ID}


def what_next(phone, gateway, target: str, values: dict[str, Any]) -> None:
    """Ask "What next?" on the open form, have the PC answer with one suggestion, and apply it."""

    gateway.outbox_page()  # the PC is there
    phone.locator(".sheet .assist-row button").first.click()
    phone.locator(".sheet .assist-panel button.primary").click()
    record = asked(gateway)
    answer(gateway, record, target, {"values": values, "label": "A change", "why": "Try it."})
    phone.locator(".sheet .assist-suggestion button").click()


def ask_the_pc(phone) -> None:
    phone.locator(".sheet .sheet-actions button.primary").click()


def test_a_length_from_what_next_is_set_on_make_a_clip(phone, gateway) -> None:
    make_clip_sheet(phone, gateway)
    said = hook(phone, "clips.suggested")
    expect(said).to_be_hidden()
    prompt = phone.locator(".sheet textarea").last
    prompt.fill("a quiet harbour")

    what_next(
        phone,
        gateway,
        "make_video",
        {"duration_seconds": 3.1, "smooth": False, "more_motion": True},
    )

    expect(prompt).to_have_value("a quiet harbour")  # not named, so not touched
    expect(phone.locator(".sheet .clip-chips [aria-pressed=true]")).to_contain_text("3.1")
    expect(said).to_contain_text("3.1 s")
    expect(said).to_contain_text("only Again with changes moves the movement by a step")
    ask_the_pc(phone)
    params = latest(gateway, "prepare")["action_request"]["params"]
    assert params["assist"] == ASSIST
    assert params["settings"] == {
        "duration_seconds": 3.0625,
        "prompt": "a quiet harbour",
        "smooth": False,
    }


def test_what_next_on_again_sets_the_length_and_says_what_the_form_has_not(phone, gateway) -> None:
    continuing.publish_clip(gateway)
    publish_engines(gateway)
    paired(phone, gateway)
    hook(phone, "inbox.review-all").click()
    open_action(phone, "Again with changes")

    what_next(
        phone,
        gateway,
        "rerun_clip",
        {
            "duration_seconds": 3.1,
            "preset": "gesture",
            "seed": "keep",
            "smooth": True,
            "less_motion": False,
        },
    )

    said = hook(phone, "clips.suggested")
    expect(said).to_contain_text("3.1 s")
    expect(said).to_contain_text("smooth playback (this form has no such setting)")
    expect(said).not_to_contain_text("less motion")  # off changes nothing
    ask_the_pc(phone)
    params = latest(gateway, "prepare")["action_request"]["params"]
    assert params["assist"] == ASSIST
    assert params["settings"] == {"preset": "gesture", "duration_seconds": 3.1, "seed": "keep"}


def test_what_next_on_continue_fills_the_words_and_waits_for_the_clips_own(phone, gateway) -> None:
    _clip, opened = continuing.open_sheet(phone, gateway)

    what_next(
        phone,
        gateway,
        "continue_clip",
        {"motion": "waves once", "prompt": "a harbour at dawn", "duration_seconds": 3},
    )
    ask_the_pc(phone)
    expect(phone.locator(".sheet p.error")).to_have_text(label("clips.wait_suggested"))

    continuing.answer(gateway, opened, settings=continuing.sheet_set())
    expect(continuing.box(phone, "Negative prompt")).to_have_value(continuing.NEGATIVE)
    ask_the_pc(phone)
    params = continuing.asked(gateway, opened)
    assert params["assist"] == ASSIST
    assert params["settings"] == {
        "motion": "waves once",
        "prompt": "a harbour at dawn",
        "duration_seconds": 3,
    }


def test_a_picked_motion_idea_sends_its_id_until_something_else_fills_the_words(
    phone, gateway
) -> None:
    make_clip_sheet(phone, gateway)
    gateway.outbox_page()  # the PC is there
    phone.locator(".sheet .motion-row button").first.click()
    tabs = phone.locator(".sheet .motion-tabs button")
    tabs.nth(1).click()
    phone.locator(".sheet .motion-body button").click()
    answer(
        gateway,
        asked(gateway),
        "make_video",
        {"values": {"motion": "leaves drift past"}, "label": "x", "why": "For this picture."},
        ask="motion_ideas",
    )
    phone.locator(".sheet .motion-pick").first.click()
    expect(hook(phone, "clips.suggested")).to_contain_text("motion words")
    ask_the_pc(phone)
    first = latest(gateway, "prepare")
    assert first["action_request"]["params"]["assist"] == ASSIST
    gateway.acknowledge(
        first["record_id"],
        receipt={"action_summary": summary(gateway, "make_video", "Make a clip", 1, "One clip")},
    )

    # Back on the form, a saved idea replaces the words and drops the id, as on the other forms.
    phone.locator(".sheet .sheet-actions button:not(.primary)").click()
    tabs.first.wait_for(state="attached")
    if not tabs.first.is_visible():
        phone.locator(".sheet .motion-row button").first.click()
    tabs.first.click()
    phone.locator(".sheet .motion-pick").first.click()
    expect(hook(phone, "clips.suggested")).to_be_hidden()
    ask_the_pc(phone)
    newest = latest(gateway, "prepare")["action_request"]["params"]
    assert "assist" not in newest, newest


def test_a_suggested_helper_strength_keeps_the_rest_of_the_choice(phone, gateway) -> None:
    helper_forms.again_sheet(
        phone, gateway, {"helpers": [{"id": "helper-a", "high": 0.9, "low": 0.9}]}
    )

    what_next(phone, gateway, "rerun_clip", {"helper_1_low": 0.4})

    ask_the_pc(phone)
    settings = latest(gateway, "prepare")["action_request"]["params"]["settings"]
    assert settings == {"helper_1": "helper-a", "helper_1_high": 0.9, "helper_1_low": 0.4}


def test_a_strength_with_no_helper_chosen_is_said_and_not_sent(phone, gateway) -> None:
    helper_forms.make_sheet(phone, gateway)

    what_next(phone, gateway, "make_video", {"helper_1_high": 0.5})

    expect(hook(phone, "clips.suggested")).to_contain_text(label("clips.no_helper"))
    ask_the_pc(phone)
    params = latest(gateway, "prepare")["action_request"]["params"]
    assert "settings" not in params, params
