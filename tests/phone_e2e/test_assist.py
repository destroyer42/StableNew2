"""PHONE-CONTROL P7 (CTL-ASSIST) in a real browser: ask the PC's AI what to try next, apply a suggestion to the form,
and queue only through that form's own summary. The PC (and its AI) is played through the sync API."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import pair, ready, wait_for
from tests.phone_e2e.test_clip_lab import paired, publish_engines
from tests.phone_e2e.test_prompt_edit import POSITIVE, prepared, publish_sections
from tests.phone_e2e.test_rework_settings import FIX_FACE, actions, summary, unanswered

SUGGESTION_ID = "f" * 32


def assists(gateway) -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] == "control_request" and record["control_request"]["control"] == "assist"
    ]


def asked(gateway) -> dict[str, Any]:
    (found,) = wait_for(lambda: assists(gateway), what="an AI ask")
    return found


def answer_summary(gateway) -> dict[str, Any]:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "assist",
        "revision": "d" * 64,
        "title": "What next?",
        "lines": ["Suggestions from the PC's AI.", "Nothing is queued until you do."],
        "job_count": 0,
        "queue_position": "none",
        "warnings": [],
    }


def answer(
    gateway, record, target: str, *suggestions: dict, ask: str = "rework_advice", **extra
) -> None:
    result = {
        "ask": ask,
        "for": target,
        "suggestion_id": SUGGESTION_ID,
        "suggestions": list(suggestions),
        "by": "local",
        "preview": False,
        **extra,
    }
    gateway.acknowledge(
        record["record_id"],
        receipt={"action_summary": answer_summary(gateway), "result": {"assist": result}},
    )


def rework_sheet(phone, gateway) -> dict[str, str]:
    """The Fix face sheet with its settings, on a 375 x 812 phone."""

    item = gateway.publish("one")
    gateway.publish("two", colour=1)
    pair(phone, gateway, scopes=("review", "queue"))
    phone.set_viewport_size({"width": 375, "height": 812})
    phone.get_by_role("button", name="Review all (2)").click()
    ready(phone)
    expect(phone.locator(".assist")).to_have_count(
        0
    )  # nothing on the review screen: the picture keeps its room
    phone.get_by_role("button", name="Fix face", exact=True).click()
    first = unanswered(gateway, "prepare")
    gateway.acknowledge(
        first["record_id"],
        receipt={"action_summary": summary(gateway, "a" * 64), "settings": FIX_FACE},
    )
    phone.locator(".sheet details.adjust summary").click()
    return item


def fits_the_phone(phone) -> None:
    width = phone.evaluate("document.documentElement.scrollWidth")
    assert width <= 375, f"no sideways scrolling: {width}"
    box = phone.locator(".sheet .assist").bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= 375, box


def test_what_next_fills_the_rework_form_and_only_the_owner_queues(phone, gateway) -> None:
    item = rework_sheet(phone, gateway)

    phone.get_by_role("button", name="What next? ✦").click()
    phone.get_by_label("What did you want?").fill("wanted\u0007 more   change")
    phone.get_by_role("button", name="Ask the AI").click()
    record = asked(gateway)
    assert record["control_request"] == {
        "control": "assist",
        "target": {"item": item},
        "params": {
            "step": "prepare",
            "ask": "rework_advice",
            "for": "fix_face",
            "text": "wanted more change",
        },
    }
    expect(phone.get_by_text("Asking the AI on the PC…", exact=False)).to_be_visible()

    answer(
        gateway,
        record,
        "fix_face",
        {
            "values": {"ad_denoise": 0.55},
            "label": "Denoise 0.31 → 0.55",
            "why": "<b>x</b> More change.",
        },
        {
            "values": {"prompt_extra": "sharp eyes"},
            "label": 'Add to prompt: add "sharp eyes"',
            "why": "Detail.",
        },
        said="wanted more change",
    )
    expect(phone.get_by_text("✦ Denoise 0.31 → 0.55")).to_be_visible()
    expect(phone.get_by_text("<b>x</b> More change.")).to_be_visible()
    expect(phone.get_by_text("You said: wanted more change")).to_be_visible()
    expect(phone.get_by_text("Nothing is queued until you do.", exact=False)).to_be_visible()
    assert phone.locator(".sheet b").count() == 0  # the AI's words are text
    assert not actions(gateway, "prepare"), "an answer asks for nothing by itself"
    fits_the_phone(phone)

    phone.get_by_role("button", name="Apply").first.click()
    expect(phone.get_by_label("Denoise", exact=True)).to_have_value("0.55")
    expect(phone.locator(".sheet .setting-from")).to_have_text("suggested")
    expect(phone.get_by_role("button", name="Queue", exact=True)).to_be_hidden()
    phone.get_by_role("button", name="Check the changes").click()
    second = unanswered(gateway, "prepare")
    assert second["action_request"]["params"] == {
        "step": "prepare",
        "settings": {"ad_denoise": 0.55},
        "assist": {"suggestion_id": SUGGESTION_ID},
    }


def test_an_ai_that_cannot_answer_says_why_and_the_form_stays(phone, gateway) -> None:
    rework_sheet(phone, gateway)
    phone.get_by_role("button", name="What next? ✦").click()
    phone.get_by_role("button", name="Ask the AI").click()
    record = asked(gateway)
    assert "text" not in record["control_request"]["params"]

    gateway.acknowledge(
        record["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={
            "detail": "assist_unavailable",
            "result": {
                "assist": {"ask": "rework_advice", "for": "fix_face", "unavailable": "generating"}
            },
        },
    )

    expect(phone.get_by_text("The PC is making pictures or clips", exact=False)).to_be_visible()
    expect(
        phone.get_by_text("Barely changed? Raise Denoise.")
    ).to_be_visible()  # the form's own hint stays
    phone.get_by_role("button", name="Ask again").click()
    expect(phone.get_by_label("What did you want?")).to_be_visible()
    assert not actions(gateway, "prepare")


def test_suggest_rewrites_the_prompt_in_the_editor(phone, gateway) -> None:
    gateway.publish("one")
    publish_sections(gateway)
    gateway.outbox_page()
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (1)").click()
    ready(phone)
    phone.get_by_role("button", name="Edit prompt").click()
    prepared(gateway, unanswered(gateway, "prepare"))
    phone.get_by_label("Prompt", exact=True).fill("a lighthouse")
    phone.locator(".sheet details.adjust summary").click()

    phone.get_by_role("button", name="Suggest ✦").click()
    record = asked(gateway)
    assert record["control_request"]["params"] == {
        "step": "prepare",
        "ask": "prompt_rewrite",
        "for": "prompt_edit",
        "settings": {"positive": "a lighthouse"},
    }
    rewritten = "a lighthouse on a cliff at dawn"
    answer(
        gateway,
        record,
        "prompt_edit",
        {
            "values": {"positive": rewritten},
            "label": "Suggested prompt",
            "why": "A rewrite: more detail.",
        },
        ask="prompt_rewrite",
    )
    phone.get_by_role("button", name="Apply").click()

    expect(phone.get_by_label("Prompt", exact=True)).to_have_value(rewritten)
    assert POSITIVE != rewritten
    phone.get_by_role("button", name="Check the changes").click()
    checked = unanswered(gateway, "prepare")
    assert checked["action_request"]["params"] == {
        "step": "prepare",
        "settings": {"positive": rewritten, "mode": "regenerate"},
        "assist": {"suggestion_id": SUGGESTION_ID},
    }


def test_what_next_fills_a_clip_sheet(phone, gateway) -> None:
    item = gateway.publish("one")
    publish_engines(gateway)
    paired(phone, gateway)
    phone.get_by_role("button", name="Review all (1)").click()
    phone.get_by_role("button", name="Make video", exact=True).click()
    phone.get_by_label("Motion words").fill("she waves")
    phone.get_by_role("button", name="What next? ✦").click()
    phone.get_by_role("button", name="Ask the AI").click()
    expect(phone.get_by_text("The PC is away.", exact=False)).to_be_visible()
    assert not assists(gateway), "an AI ask never waits for the PC"

    gateway.outbox_page()  # the PC is back
    phone.get_by_role("button", name="Ask again").click()
    phone.get_by_role("button", name="Ask the AI").click()
    record = asked(gateway)
    assert record["control_request"]["target"] == {"item": item}
    assert record["control_request"]["params"]["for"] == "make_video"
    assert record["control_request"]["params"]["settings"] == {"motion": "she waves"}
    answer(
        gateway,
        record,
        "make_video",
        {
            "values": {"motion": "she waves slowly, hair moving"},
            "label": "Motion words",
            "why": "Calmer motion.",
        },
    )
    phone.get_by_role("button", name="Apply").click()

    expect(phone.get_by_label("Motion words")).to_have_value("she waves slowly, hair moving")
    assert not actions(gateway, "prepare"), "only Ask the PC asks for the clip"
