"""A form that was changed and closed without sending comes back as it was left (core/drafts.js)."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, label, open_action, wait_for
from tests.phone_e2e.test_clip_lab import paired, publish_engines
from tests.phone_e2e.test_prompt_edit import POSITIVE, actions, open_review, prepared, unanswered

PROMPT = '#sheet textarea[data-prompt="positive"]'


def tap_beside_the_sheet(phone) -> None:
    phone.locator("#sheet").click(position={"x": 4, "y": 4})
    expect(phone.locator("#sheet")).to_have_count(0)


def test_a_prompt_typed_and_not_sent_comes_back_after_a_tap_beside_the_sheet(
    phone, gateway
) -> None:
    open_review(phone, gateway)
    open_action(phone, "Edit prompt")
    prepared(gateway, unanswered(gateway, "prepare"))
    expect(phone.locator(PROMPT)).to_have_value(POSITIVE)
    expect(hook(phone, "core.draft-back")).to_have_count(0)
    phone.locator(PROMPT).fill("a blue heron at dawn")
    tap_beside_the_sheet(phone)

    open_action(phone, "Edit prompt")
    expect(phone.locator(PROMPT)).to_have_value("a blue heron at dawn")
    expect(hook(phone, "core.draft-back").locator("span")).to_have_text(label("core.draft_back"))
    expect(hook(phone, "core.draft-reset")).to_have_text(label("core.draft_reset"))
    # The form as it was left: the PC is not asked again (the answered request is out of its outbox).
    assert not actions(gateway, "prepare")

    # "Start over" asks the PC anew and shows the picture's own prompt, with no draft left behind.
    hook(phone, "core.draft-reset").click()
    prepared(gateway, unanswered(gateway, "prepare"))
    expect(phone.locator(PROMPT)).to_have_value(POSITIVE)
    expect(hook(phone, "core.draft-back")).to_have_count(0)
    tap_beside_the_sheet(phone)
    open_action(phone, "Edit prompt")
    unanswered(gateway, "prepare")  # a form nothing was changed in asks the PC again


def test_a_prompt_typed_and_then_put_back_leaves_no_draft(phone, gateway) -> None:
    open_review(phone, gateway)
    open_action(phone, "Edit prompt")
    prepared(gateway, unanswered(gateway, "prepare"))
    phone.locator(PROMPT).fill("something else")
    phone.locator(PROMPT).fill(POSITIVE)
    tap_beside_the_sheet(phone)

    open_action(phone, "Edit prompt")
    unanswered(gateway, "prepare")
    expect(hook(phone, "core.draft-back")).to_have_count(0)


def test_a_clip_form_that_was_changed_comes_back_after_a_tap_beside_the_sheet(
    phone, gateway
) -> None:
    gateway.publish("one")
    publish_engines(gateway)
    paired(phone, gateway)
    hook(phone, "inbox.review-all").click()
    open_action(phone, "Make clip")
    chips = phone.locator(".clip-chips button")

    def lengths() -> list[str]:
        return [text.strip() for text in chips.all_text_contents()]

    wait_for(lambda: "2.1 s" in lengths(), what=f"the lengths, not {lengths()}", page=phone)
    at = lengths().index("2.1 s")
    expect(chips.nth(at)).to_have_attribute("aria-pressed", "false")
    tap_beside_the_sheet(phone)

    # Nothing was changed, so the form is a new one.
    open_action(phone, "Make clip")
    expect(hook(phone, "core.draft-back")).to_have_count(0)
    chips.nth(at).click()
    expect(chips.nth(at)).to_have_attribute("aria-pressed", "true")
    tap_beside_the_sheet(phone)

    open_action(phone, "Make clip")
    expect(hook(phone, "core.draft-back")).to_be_visible()
    expect(chips.nth(at)).to_have_attribute("aria-pressed", "true")
    expect(hook(phone, "flow.check")).to_be_visible()

    hook(phone, "core.draft-reset").click()
    expect(hook(phone, "core.draft-back")).to_have_count(0)
    wait_for(lambda: "2.1 s" in lengths(), what="the lengths of the new form", page=phone)
    expect(chips.nth(lengths().index("2.1 s"))).to_have_attribute("aria-pressed", "false")
