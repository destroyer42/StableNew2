"""PHONE-REQUEST-LOOKUP, PHONE-TRY-AGAIN-FORM and PHONE-EDIT-MODE-SETTINGS in a real browser. The PC is stood in
through the real sync API.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

import contextlib
import re

import pytest
from playwright.sync_api import Error, expect

from tests.phone_e2e.harness import hook, open_action, wait_for
from tests.phone_e2e.test_clip_lab import latest, paired, publish_engines, summary
from tests.phone_e2e.test_continue_clip import actions
from tests.phone_e2e.test_pc_away import publish_catalog
from tests.phone_e2e.test_prompt_edit import (
    NEGATIVE,
    POSITIVE,
    descriptors,
    open_review,
    unanswered,
)
from tests.phone_e2e.test_prompt_edit import summary as prompt_summary

SENDS = "**/api/actions"
LOOKUP = re.compile(r"/api/actions\?idempotency_key=")


def send_and_close_unanswered(phone, gateway, *, arrives: bool) -> None:
    """Press the outcome button and close the app while the gateway's answer is still out."""

    gateway.publish("one")
    publish_engines(gateway)
    paired(phone, gateway)
    hook(phone, "inbox.review-all").click()
    open_action(phone, "Make clip")
    hook(phone, "flow.check").click()
    asked = latest(gateway, "prepare")
    gateway.acknowledge(
        asked["record_id"],
        receipt={"action_summary": summary(gateway, "make_video", "Make a video", 1)},
    )
    held = []

    def hold(route) -> None:
        if arrives:
            route.fetch()  # the gateway has it; the phone is never told
        held.append(route)

    phone.route(SENDS, hold)
    hook(phone, "flow.go").click()
    wait_for(lambda: held, what="the confirm on its way", page=phone)
    phone.goto("about:blank")
    for route in held if not arrives else ():
        with contextlib.suppress(Error):  # the closed page may have taken the request with it
            route.abort()  # else ``unroute`` could still let it through to the gateway
    phone.unroute(SENDS)


def test_a_request_that_arrived_is_found_by_its_key(phone, gateway) -> None:
    send_and_close_unanswered(phone, gateway, arrives=True)
    (confirmed,) = actions(gateway, "confirm")
    phone.goto("/#/create/recent")
    expect(hook(phone, "create.recent-state")).to_have_text("Sent to the PC…")
    expect(hook(phone, "create.recent-retry")).to_have_count(0)
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={
            "job_ids": ["a" * 32],
            "action_summary": summary(gateway, "make_video", "Make a video", 1),
        },
    )
    phone.reload()
    expect(hook(phone, "create.recent-row")).to_have_count(1)
    expect(hook(phone, "create.recent-state")).to_have_count(0)


def test_a_request_that_never_arrived_says_so_and_is_sent_once_more(phone, gateway) -> None:
    send_and_close_unanswered(phone, gateway, arrives=False)
    assert not actions(gateway, "confirm")
    phone.goto("/#/create/recent")
    expect(hook(phone, "create.recent-state")).to_have_text("This never reached the PC.")
    hook(phone, "create.recent-retry").click()
    expect(hook(phone, "create.recent-state")).to_have_text("Sent to the PC…")
    expect(hook(phone, "create.recent-retry")).to_have_count(0)
    phone.reload()
    expect(hook(phone, "create.recent-row")).to_have_count(1)
    assert len(actions(gateway, "confirm")) == 1


def test_a_gateway_without_the_lookup_is_answered_as_before(phone, gateway) -> None:
    send_and_close_unanswered(phone, gateway, arrives=False)
    phone.route(LOOKUP, lambda route: route.fulfill(status=422, json={"error": "invalid_request"}))
    phone.goto("/#/create/recent")
    expect(hook(phone, "create.recent-row")).to_have_count(1)
    expect(hook(phone, "create.recent-retry")).to_have_count(0)
    expect(phone.locator("body")).not_to_contain_text("This never reached the PC.")


def test_try_again_reopens_the_clip_form_with_what_was_asked(phone, gateway) -> None:
    gateway.publish("one")
    publish_engines(gateway)
    paired(phone, gateway)
    hook(phone, "inbox.review-all").click()
    open_action(phone, "Make clip")
    chips = phone.locator(".clip-chips button")
    wait_for(lambda: "2.1 s" in chips.all_inner_texts(), what="the engine's lengths", page=phone)
    chips.nth(chips.all_inner_texts().index("2.1 s")).click()
    hook(phone, "clips.motion-words").fill("she waves")
    hook(phone, "clips.variants").click()
    hook(phone, "clips.vary").select_option("preset")
    presets = phone.locator("#sheet input[type='checkbox']")
    presets.and_(phone.locator("[value='none']")).check()
    presets.and_(phone.locator("[value='gesture']")).check()

    phone.route(SENDS, lambda route: route.abort("internetdisconnected"))
    hook(phone, "flow.check").click()
    expect(hook(phone, "flow.later")).to_be_visible(timeout=15_000)
    phone.unroute(SENDS)
    hook(phone, "flow.later").click()
    queued = wait_for(lambda: actions(gateway, "queue"), what="the waiting clip", page=phone)[0]
    asked = queued["action_request"]["params"]
    gateway.acknowledge(queued["record_id"], "refused", reason_code="queue_unavailable")
    # Try again needs the PC's published choices; before the form opens they would read as PC away.
    publish_catalog(gateway)

    phone.goto("/#/requests")
    phone.reload()
    hook(phone, "queued.retry").click()
    expect(phone.locator("#sheet h2")).to_have_text("Make a clip")
    expect(hook(phone, "clips.motion-words")).to_have_value("she waves")
    expect(presets.and_(phone.locator("[value='gesture']"))).to_be_checked()
    hook(phone, "flow.check").click()
    again = latest(gateway, "prepare")["action_request"]["params"]
    assert again == {**asked, "step": "prepare"}


@pytest.mark.parametrize("away", [False, True])
def test_settings_come_back_with_the_mode_they_were_chosen_under(phone, gateway, away) -> None:
    open_review(phone, gateway)
    if away:
        wait_for(
            lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.settings'))"),
            what="the settings section on the phone",
            page=phone,
        )
        gateway.stop()
    open_action(phone, "Edit prompt")

    def answer(mode: str) -> None:
        if away:
            return
        record = unanswered(gateway, "prepare")
        gateway.acknowledge(
            record["record_id"],
            receipt={
                "action_summary": prompt_summary(gateway, "a" * 64),
                "settings": descriptors(mode, values={"positive": POSITIVE, "negative": NEGATIVE}),
            },
        )

    steps = hook(phone, "core.setting.steps").locator("input")
    answer("regenerate")
    hook(phone, "core.adjust").click()
    steps.fill("33")
    steps.blur()
    hook(phone, "prompt.mode-rework").click()
    answer("rework")
    expect(hook(phone, "prompt.mode-rework")).to_have_attribute("aria-pressed", "true")
    expect(steps).to_have_count(0)
    hook(phone, "prompt.mode-regenerate").click()
    answer("regenerate")
    expect(steps).to_have_value("33")
    if away:
        gateway.start()
