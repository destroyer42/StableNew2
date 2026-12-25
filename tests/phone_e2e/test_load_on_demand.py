"""PHONE-UX-25 in a real browser: a feature's code is requested on the first use of its route, tab or slot."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, label, pair

#: 32 of 39 before PHONE-LOADER-NARROW, 27 before PHONE-START-SPLIT. The same number as in tests/review_gateway_service/test_loader_places.py.
FIRST_SCREEN = 15


def scripts(phone, address: str, drawn: str = "") -> set[str]:
    """The feature folders whose scripts the page asks for when it is opened at ``address``; ``drawn`` is a script that
    waits until that screen is drawn, for one whose heading is "Review" too.

    Only scripts count: the page links the styles of every feature at once."""

    asked: list[str] = []
    phone.on("request", lambda request: asked.append(request.url))
    phone.goto(address)
    phone.reload()
    # "Review" is in the page's own HTML; another heading means that the app has started and drawn this screen.
    if drawn:
        phone.wait_for_function(drawn)
    else:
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
    # the core reads the PC's lists for the features that name them, so neither they nor the item screen's code load;
    # Settings is a screen of More, so the features with a row there (characters, recipes) do
    assert not opened & {"triage", "compare", "timing", "clipgroup", "clipreview"}
    assert not opened & {"ailook", "batch", "clips", "movements", "replay", "say"}


def test_the_first_screen_asks_only_for_the_features_it_draws(phone, gateway) -> None:
    pair(phone, gateway)

    # The page's own "Loading" text and the router's are both a lone paragraph with no hook of home's.
    drawn = '() => document.querySelector(`#view > *:not(p), [data-hook="inbox.nothing-yet"]`)'
    opened = scripts(phone, "/", drawn)

    assert "inbox" in opened
    assert not opened & {"actions", "assist", "harvest", "info", "prompt", "triage"}
    assert len(opened) <= FIRST_SCREEN, sorted(opened)


def test_every_route_opens_directly_from_a_link(phone, gateway) -> None:
    pair(phone, gateway)

    opened = scripts(phone, "/#/recipes")

    assert "recipes" in opened
