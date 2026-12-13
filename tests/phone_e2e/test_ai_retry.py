"""PHONE-AI-RETRY in a real browser: after a refusal the PC says may be retried, one press asks the uncensored model.

- the button stands beside "Ask again" in one row of a 375 px phone, and only where the PC offers it;
- the press sends the refused ask again with one closed word; the wait and the answer say which model it is, also after
  the sheet was closed and opened again;
- a second refusal offers nothing more, and "Ask again" goes to the normal model.

The PC (and its AI) is played through the sync API; words are invented samples.
"""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import open_action, wait_for
from tests.phone_e2e.test_ai_answers import IDEA, clip_sheet, close
from tests.phone_e2e.test_assist import answer, assists, fits_the_phone
from tests.phone_e2e.test_pack_variations import edit_row_one, publish_slot_pack
from tests.phone_e2e.test_rework_settings import actions

TRY = "Try with the uncensored model"
FROM = "From the uncensored model."


def next_ask(gateway, *seen: dict) -> dict:
    known = {record["record_id"] for record in seen}
    (found,) = wait_for(
        lambda: [record for record in assists(gateway) if record["record_id"] not in known],
        what="the next AI ask",
    )
    return found


def params(record: dict) -> dict:
    return record["control_request"]["params"]


def refuse(
    gateway, record, *, unavailable: str = "refused", offer: bool = True, ask: str = "rework_advice"
) -> None:
    said = {"ask": ask, "for": params(record)["for"], "unavailable": unavailable}
    gateway.acknowledge(
        record["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={
            "detail": "assist_unavailable",
            "result": {"assist": {**said, **({"retry": "uncensored"} if offer else {})}},
        },
    )


def ask_with_words(phone, words: str) -> None:
    phone.get_by_role("button", name="What next? ✦").click()
    phone.get_by_label("What did you want?").fill(words)
    phone.get_by_role("button", name="Ask the AI").click()


def test_one_press_asks_the_uncensored_model_and_the_answer_says_so(phone, gateway) -> None:
    clip_sheet(phone, gateway)
    ask_with_words(phone, "slower, with more wind")
    first = next_ask(gateway)
    close(phone)
    refuse(gateway, first)

    open_action(phone, "Make video")  # the refusal is read after the sheet was closed
    panel = phone.locator(".assist-panel")
    again = panel.get_by_role("button", name="Ask again")
    retry = panel.get_by_role("button", name=TRY)
    expect(panel.get_by_text("The AI on the PC would not answer this.")).to_be_visible()
    assert again.bounding_box()["y"] == retry.bounding_box()["y"], "one row"
    fits_the_phone(phone)
    assert [record["record_id"] for record in assists(gateway)] in ([], [first["record_id"]])

    retry.click()
    second = next_ask(gateway, first)
    assert params(second) == {**params(first), "retry": "uncensored"}
    expect(panel.get_by_text("Asking the uncensored model", exact=False)).to_be_visible()
    close(phone)
    open_action(phone, "Make video")
    expect(
        panel.get_by_text("Waiting for the uncensored model's answer", exact=False)
    ).to_be_visible()
    close(phone)
    answer(gateway, second, "make_video", IDEA)

    open_action(phone, "Make video")
    expect(panel.get_by_text(FROM)).to_be_visible()
    expect(panel.get_by_text("Calmer motion.")).to_be_visible()
    fits_the_phone(phone)
    close(phone)
    open_action(phone, "Make video")
    phone.get_by_role("button", name="Last answer (just now) ▸").click()
    expect(panel.get_by_text(FROM)).to_be_visible()
    assert not actions(gateway, "prepare"), "an answer queues nothing"


def test_a_second_refusal_offers_nothing_and_ask_again_is_the_normal_model(phone, gateway) -> None:
    clip_sheet(phone, gateway)
    ask_with_words(phone, "slower")
    first = next_ask(gateway)
    refuse(gateway, first)
    panel = phone.locator(".assist-panel")

    panel.get_by_role("button", name=TRY).click()
    second = next_ask(gateway, first)
    refuse(gateway, second, offer=True)  # even if a PC said so, a retry is never offered again

    expect(panel.get_by_text("The uncensored model would not answer this either.")).to_be_visible()
    expect(panel.get_by_role("button", name=TRY)).to_have_count(0)
    panel.get_by_role("button", name="Ask again").click()
    phone.get_by_label("What did you want?").fill("slower")
    phone.get_by_role("button", name="Ask the AI").click()
    third = next_ask(gateway, first, second)
    assert "retry" not in params(third)
    expect(panel.get_by_text("Asking the AI on the PC", exact=False)).to_be_visible()

    refuse(gateway, third, offer=False)  # a PC that offers none, as before
    expect(panel.get_by_text("The AI on the PC would not answer this.")).to_be_visible()
    expect(panel.get_by_role("button", name=TRY)).to_have_count(0)


def test_a_retry_the_pc_can_no_longer_send_says_so(phone, gateway) -> None:
    clip_sheet(phone, gateway)
    ask_with_words(phone, "slower")
    first = next_ask(gateway)
    refuse(gateway, first)
    panel = phone.locator(".assist-panel")

    panel.get_by_role("button", name=TRY).click()
    refuse(gateway, next_ask(gateway, first), unavailable="retry_gone", offer=False)

    expect(panel.get_by_text("Nothing was sent. Ask again.", exact=False)).to_be_visible()
    expect(panel.get_by_role("button", name=TRY)).to_have_count(0)
    fits_the_phone(phone)


def test_variation_ideas_are_retried_with_the_words_that_were_refused(phone, gateway) -> None:
    publish_slot_pack(gateway)
    gateway.outbox_page()
    edit_row_one(phone, gateway)
    phone.get_by_label("What should vary").fill("colder weather")
    phone.get_by_role("button", name="Ask the AI for variations").click()
    first = next_ask(gateway)
    panel = phone.locator(".variation-ideas")
    refuse(gateway, first, ask="slot_proposal")
    phone.get_by_label("What should vary").fill("something else by now")

    panel.get_by_role("button", name=TRY).click()
    second = next_ask(gateway, first)

    assert params(second) == {**params(first), "retry": "uncensored"}
    result = {"ask": "slot_proposal", "for": "pack_row", "suggestion_id": "a" * 32}
    result |= {"variations": [{"name": "weather", "values": ["hail"]}], "by": "remote"}
    summary = {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "assist",
        "revision": "d" * 64,
        "title": "Variation ideas",
        "lines": ["Nothing is added until you tick it."],
        "job_count": 0,
        "queue_position": "none",
        "warnings": [],
    }
    gateway.acknowledge(
        second["record_id"],
        receipt={"action_summary": summary, "result": {"assist": {**result, "preview": True}}},
    )
    expect(panel.get_by_text(FROM)).to_be_visible()
    expect(panel.locator(".variation-idea")).to_have_count(1)
