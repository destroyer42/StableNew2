"""PHONE-UX-18B in a real browser: Create > From a picture or clip.

- each choice for a picture and for a clip opens the flow its own button on the item opens;
- a choice that cannot run is greyed with its reason and is never left out;
- a phone that may not queue sees the card greyed.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, wait_for
from tests.phone_e2e.sizes import SIZES, viewport
from tests.phone_e2e.test_clip_lab import publish_engines
from tests.phone_e2e.test_continue_clip import publish_clip
from tests.phone_e2e.test_phone_replay_job import publish_replay
from tests.phone_e2e.test_review_lanes_view import entry, lane, publish_lanes
from tests.review_gateway_service.labels_file import label

FIXES = ("fix_face", "fix_hands", "fix_both")


def asked(gateway: Any) -> list[str]:
    return [
        record["action_request"]["action"]
        for record in gateway.outbox()
        if record["kind"] == "action_request"
    ]


def open_picker(phone: Any, gateway: Any, *sections: str) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    hook(phone, "tabs.create").click()
    hook(phone, "create.item").click()
    expect(hook(phone, "core.title")).to_have_text(label("create.item.title"))
    expect(hook(phone, "start.pick").first).to_be_visible()
    for name in sections:
        wait_for(
            lambda name=name: phone.evaluate(f"localStorage.getItem('rg.section.{name}') !== null"),
            what=f"the {name} section on the phone",
            page=phone,
        )


def choose(phone: Any, action: str) -> None:
    hook(phone, "start.pick").click()
    hook(phone, f"create.do-{action}").click()
    expect(hook(phone, "create.choices")).to_have_count(0)
    expect(hook(phone, "core.sheet")).to_be_visible()


def greyed(phone: Any, action: str, reason: str) -> None:
    choice = hook(phone, f"create.do-{action}")
    expect(choice).to_have_attribute("aria-disabled", "true")
    expect(choice).to_contain_text(reason)


@pytest.mark.parametrize("action", [*FIXES, "prompt_edit", "replay_job"])
def test_a_choice_for_a_picture_asks_the_pc_for_that_action(phone, gateway, action) -> None:
    gateway.publish("one")
    publish_engines(gateway)
    publish_replay(gateway)
    gateway.outbox()  # the PC is there: with it away, each flow offers to wait instead of asking
    open_picker(phone, gateway, "engines", "replay")

    choose(phone, action)

    assert wait_for(lambda: asked(gateway), what="the request") == [action]


@pytest.mark.parametrize("action", ["make_video", "continue_clip", "rerun_clip"])
def test_a_choice_that_makes_a_clip_opens_the_clip_sheet(phone, gateway, action) -> None:
    if action == "make_video":
        gateway.publish("one")
    else:
        publish_clip(gateway)
    publish_engines(gateway)
    open_picker(phone, gateway, "engines")

    choose(phone, action)

    expect(hook(phone, "clips.problem")).to_have_count(1)  # the clip sheet's own line
    # Continue reads the clip's own words from the PC as it opens (a "prepare", which admits nothing).
    reads = ["continue_clip"] if action == "continue_clip" else []
    wait_for(lambda: asked(gateway) == reads, what="only what the sheet reads on opening")


def test_a_choice_that_cannot_run_is_greyed_with_its_reason(phone, gateway) -> None:
    publish_clip(gateway)
    open_picker(phone, gateway)
    hook(phone, "start.pick").click()

    for action in FIXES:
        greyed(phone, action, label("create.item.pictures_fix"))
    greyed(phone, "prompt_edit", label("create.item.pictures_prompt"))
    greyed(phone, "rerun_clip", label("create.item.no_again"))
    expect(hook(phone, "create.do-continue_clip")).to_be_enabled()
    expect(hook(phone, "create.choices").locator(".create-card")).to_have_count(6)


def test_a_picture_whose_model_cannot_be_fixed_says_so(phone, gateway) -> None:
    ref = gateway.publish("one")
    blocked = {"family": "flux", "actions": ["fix_face", "fix_hands", "fix_both"]}
    listed = [entry(gateway, ref, unavailable=blocked)]
    publish_lanes(gateway, {"lanes": [lane("rework", listed)], "not_on_phone": {}})
    open_picker(phone, gateway, "lanes")
    hook(phone, "start.pick").click()

    for action in FIXES:
        greyed(phone, action, "FLUX")
    greyed(phone, "replay_job", label("create.item.no_again"))
    expect(hook(phone, "create.do-prompt_edit")).to_be_enabled()
    expect(hook(phone, "create.do-make_video")).to_be_enabled()


def test_a_phone_that_may_not_queue_sees_the_card_greyed(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway)
    hook(phone, "tabs.create").click()
    greyed_card = hook(phone, "create.item")
    expect(greyed_card).to_have_attribute("aria-disabled", "true")
    expect(greyed_card).to_contain_text(label("create.needs_queue"))


@pytest.mark.parametrize("size", SIZES)
def test_every_choice_can_be_reached_at_every_size(phone, gateway, size) -> None:
    gateway.publish("one")
    phone.set_viewport_size(viewport(size))
    open_picker(phone, gateway)
    hook(phone, "start.pick").click()

    cards = hook(phone, "create.choices").locator(".create-card")
    expect(cards).to_have_count(6)
    for at in range(6):
        cards.nth(at).scroll_into_view_if_needed()
        expect(cards.nth(at)).to_be_in_viewport()
    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    hook(phone, "create.choices-close").click()
    expect(hook(phone, "core.sheet")).to_have_count(0)
