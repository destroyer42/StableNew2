"""PHONE-UX-25 in a real browser: a feature's code is requested on the first use of its route, tab or slot."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, label, pair


def scripts(phone, address: str) -> set[str]:
    """The feature folders whose scripts the page asks for when it is opened at ``address``.

    Only scripts count: the page links the styles of every feature at once."""

    asked: list[str] = []
    phone.on("request", lambda request: asked.append(request.url))
    phone.goto(address)
    phone.reload()
    # "Review" is in the page's own HTML; another heading means that the app has started and drawn this screen.
    expect(hook(phone, "core.title")).not_to_have_text(label("core.review"))
    return {
        found[1]
        for url in asked
        if (found := re.search(r"/s/[0-9a-f]+/features/([a-z]+)/[^?#]*\.js", url))
    }


def test_a_cold_open_asks_only_for_the_features_of_the_screen(phone, gateway) -> None:
    pair(phone, gateway)

    opened = scripts(phone, "/#/settings")

    assert {"inbox", "lanes"} <= opened, "the tab bar's features are there at start"
    # the features that read the PC's lists start with the app; the item screen's own code and what only it asks wait
    assert not opened & {"triage", "compare", "timing", "clipgroup", "clipreview"}


def test_every_route_opens_directly_from_a_link(phone, gateway) -> None:
    pair(phone, gateway)

    opened = scripts(phone, "/#/recipes")

    assert "recipes" in opened
