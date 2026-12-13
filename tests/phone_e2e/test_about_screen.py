"""PHONE-UX-05 in a real browser: the "This screen" block under Settings, the numbers the owner reads off a phone once."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, hook, label, pair, ready
from tests.phone_e2e.sizes import PHONE, viewport

PARTS = ("size", "ratio", "safe", "mode", "picture")


def shown(phone) -> list[str]:
    return [hook(phone, f"core.screen-{part}").inner_text() for part in PARTS]


def to_settings(phone) -> None:
    phone.evaluate("location.hash = '#/settings'")  # within the app: a reload would forget the time
    expect(hook(phone, "core.title")).to_have_text(label("core.settings"))


def test_the_block_reads_this_screen_and_copies_it_as_one_line(phone, gateway) -> None:
    phone.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=gateway.url)
    phone.set_viewport_size(viewport(PHONE))
    pair(phone, gateway)
    to_settings(phone)

    ratio = phone.evaluate("window.devicePixelRatio")
    expect(hook(phone, "core.screen-size")).to_have_text(
        label("core.screen.size", width=PHONE[0], height=PHONE[1])
    )
    expect(hook(phone, "core.screen-ratio")).to_have_text(label("core.screen.ratio", ratio=ratio))
    expect(hook(phone, "core.screen-safe")).to_have_text(label("core.screen.safe", top=0, bottom=0))
    expect(hook(phone, "core.screen-mode")).to_have_text(label("core.screen.tab"))
    expect(hook(phone, "core.screen-picture")).to_have_text(label("core.screen.no_picture"))

    hook(phone, "core.screen-copy").click()
    expect(hook(phone, "core.toast")).to_have_text(label("core.screen.copied"))
    assert phone.evaluate("navigator.clipboard.readText()") == " · ".join(shown(phone))


def test_the_time_to_the_first_picture_is_the_last_runs(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway)
    phone.evaluate(f"location.hash = '#/triage/{RUN}'")
    ready(phone)
    to_settings(phone)

    took = re.escape(label("core.screen.picture", ms="MS")).replace("MS", r"\d+")
    expect(hook(phone, "core.screen-picture")).to_have_text(re.compile(f"^{took}$"))
    assert phone.evaluate("performance.getEntriesByName('rg:time-to-first-picture').length") == 1
