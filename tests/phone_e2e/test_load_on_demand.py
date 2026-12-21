"""PHONE-UX-25 in a real browser: a feature's code is requested on the first use of its route, tab or slot."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair


def scripts(phone, address: str) -> set[str]:
    """The feature folders whose scripts the page asks for when it is opened at ``address``."""

    asked: list[str] = []
    phone.on("request", lambda request: asked.append(request.url))
    phone.goto(address)
    phone.reload()
    expect(hook(phone, "core.title")).to_be_visible()
    return {
        found[1] for url in asked if (found := re.search(r"/s/[0-9a-f]+/features/([a-z]+)/", url))
    }


def test_a_cold_open_asks_only_for_the_features_of_the_screen(phone, gateway) -> None:
    pair(phone, gateway)

    opened = scripts(phone, "/#/settings")

    assert {"inbox", "lanes"} <= opened, "the tab bar's features are there at start"
    # what no screen on the way asks for stays unloaded: the triage screen and what only it asks, the Queue, Movements
    assert not opened & {
        "triage",
        "compare",
        "timing",
        "clipgroup",
        "clipreview",
        "queue",
        "movements",
    }


def test_every_route_opens_directly_from_a_link(phone, gateway) -> None:
    pair(phone, gateway)

    opened = scripts(phone, "/#/recipes")

    assert "recipes" in opened
