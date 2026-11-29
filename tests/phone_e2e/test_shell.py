"""PHONE-CONTROL P0b (CTL-SHELL) in a real browser: the bottom tab bar, the five tabs' screens and their routes.

PHONE-NAV (owner, 2026-11-29): Lanes has the tab next to Review, and Rate is a row under More."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from tests.phone_e2e.harness import LOAD, RUN, pair, ready

TABS = ["Review", "Lanes", "Create", "Queue", "More"]
HEAD = "a" * 40
MAIN = "b" * 40


def tab(phone, name: str):
    return phone.locator("#tabs").get_by_role("link", name=name, exact=True)


def current(phone, name: str) -> None:
    expect(phone.locator("#tabs a[aria-current='page']")).to_have_text(name)


def test_the_tab_bar_holds_five_tabs_and_marks_the_one_shown(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway)

    expect(phone.locator("#tabs a")).to_have_text(TABS)
    current(phone, "Review")
    for name, title, address in (
        ("Lanes", "Lanes", "#/lanes"),
        ("Create", "Create", "#/create"),
        ("Queue", "Queue", "#/queue"),
        ("More", "More", "#/more"),
        ("Review", "Review", "#/"),
    ):
        tab(phone, name).click()
        expect(phone.locator("#title")).to_have_text(title)
        current(phone, name)
        assert phone.evaluate("location.hash") == address


def test_screens_below_a_tab_keep_it_marked(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway)

    phone.get_by_role("button", name="Pipeline runs, 1 to review").click()
    current(phone, "Review")
    phone.evaluate(f"location.hash = '#/run/{RUN}'")
    current(phone, "Review")
    phone.evaluate("location.hash = '#/settings'")
    current(phone, "More")
    phone.evaluate("location.hash = '#/requests'")
    current(phone, "Queue")
    phone.evaluate("location.hash = '#/lanes/rework'")
    current(phone, "Lanes")
    phone.evaluate("location.hash = '#/rate'")
    current(phone, "More")


def test_create_says_coming_soon_and_queue_leads_to_what_waits(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))

    tab(phone, "Create").click()
    expect(phone.locator("#view")).to_contain_text("coming soon")
    expect(phone.get_by_role("button", name="Back")).to_be_hidden()

    tab(phone, "Queue").click()
    expect(phone.locator("#view")).to_contain_text("has not sent its queue")
    phone.get_by_role("button", name="Waiting for the PC ›").click()
    expect(phone.locator("#title")).to_have_text("Waiting for the PC")
    current(phone, "Queue")
    phone.get_by_role("button", name="Back").click()
    expect(phone.locator("#title")).to_have_text("Queue")


def test_what_waits_on_the_phone_is_reachable_from_queue_without_the_gateway(
    phone, gateway
) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    waiting = {
        "library_id": "lib-away",
        "sha256": "a" * 64,
        "action": "fix_face",
        "params": {"step": "queue"},
        "idempotency_key": "d" * 32,
    }
    for path in ("**/api/session", "**/api/requests", "**/api/actions"):
        phone.route(path, lambda route: route.abort("internetdisconnected"))
    phone.evaluate("(entry) => localStorage.setItem('rg.unsent', JSON.stringify([entry]))", waiting)
    phone.reload()  # a fresh start: the phone has not heard what it may do

    tab(phone, "Queue").click()
    phone.get_by_role("button", name="Waiting for the PC (1) ›").click()
    expect(phone.locator("#title")).to_have_text("Waiting for the PC")


def test_a_phone_that_may_not_queue_sees_no_waiting_list_on_the_queue_tab(phone, gateway) -> None:
    pair(phone, gateway)

    tab(phone, "Queue").click()
    expect(phone.locator("#view")).to_contain_text("not allowed to queue")
    expect(phone.get_by_role("button", name="Waiting for the PC ›")).to_have_count(0)


def test_more_holds_settings_and_back_returns_to_more(phone, gateway) -> None:
    pair(phone, gateway)

    tab(phone, "More").click()
    expect(phone.get_by_role("button", name="Update the PC…")).to_have_count(0)
    phone.get_by_role("button", name="Settings", exact=True).click()
    expect(phone.locator("#title")).to_have_text("Settings")
    current(phone, "More")
    phone.get_by_role("button", name="Back").click()
    expect(phone.locator("#title")).to_have_text("More")


def test_more_offers_update_the_pc_to_a_phone_paired_for_it(phone, gateway) -> None:
    gateway.pc_status(HEAD, MAIN)
    pair(phone, gateway, scopes=("review", "queue", "admin"))

    tab(phone, "More").click()
    phone.get_by_role("button", name="Update the PC…").click()
    expect(phone.locator(".run.pc")).to_contain_text("PC last reported")
    current(phone, "More")
    phone.get_by_role("button", name="Back").click()
    expect(phone.locator("#title")).to_have_text("More")


def test_settings_opened_from_home_goes_back_home(phone, gateway) -> None:
    pair(phone, gateway)

    phone.get_by_role("button", name="Settings").click()
    expect(phone.locator("#title")).to_have_text("Settings")
    phone.get_by_role("button", name="Back").click()
    expect(phone.locator("#title")).to_have_text("Review")


def test_the_tab_bar_makes_way_for_an_item_and_for_pairing(phone, gateway) -> None:
    gateway.publish("one")
    phone.goto("/")
    expect(phone.locator("#title")).to_have_text("Pair this phone")
    expect(phone.locator("#tabs")).to_be_hidden()

    pair(phone, gateway)
    expect(phone.locator("#tabs")).to_be_visible()
    phone.get_by_role("button", name="Review all (1)").click()
    ready(phone)
    expect(phone.locator("#tabs")).to_be_hidden()
    # The decision buttons reach the bottom of the screen, as before the tab bar.
    box = phone.locator(".actions").bounding_box()
    assert box and abs(box["y"] + box["height"] - phone.viewport_size["height"]) <= 1
    phone.get_by_role("button", name="Back").click()
    expect(phone.locator("#tabs")).to_be_visible()


def test_nothing_on_a_long_screen_stays_hidden_behind_the_tab_bar(phone, gateway) -> None:
    for number in range(40):
        gateway.publish(f"n{number:02}", colour=number)
    pair(phone, gateway)
    phone.evaluate(f"location.hash = '#/run/{RUN}'")
    expect(phone.locator(".tile")).to_have_count(40)

    phone.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    last = phone.locator(".tile").last.bounding_box()
    bar = phone.locator("#tabs").bounding_box()
    assert last and bar and last["y"] + last["height"] <= bar["y"]


# --- what P2-P8 plug into -------------------------------------------------------------------------------------------


def test_a_card_contributed_to_create_replaces_coming_soon(phone, gateway) -> None:
    pair(phone, gateway)
    phone.evaluate(
        f"""async () => {{ {LOAD}
        const {{ slots }} = await load("slots.js");
        const {{ el }} = await load("dom.js");
        slots.contribute("create.cards", () => el("button", {{ type: "button", text: "Run a pack" }}));
    }}"""
    )

    tab(phone, "Create").click()
    expect(phone.get_by_role("button", name="Run a pack")).to_be_visible()
    expect(phone.locator("#view")).not_to_contain_text("coming soon")


def test_a_features_screen_replaces_the_stand_in_and_its_sub_routes_are_its_own(
    phone, gateway
) -> None:
    pair(phone, gateway)
    phone.evaluate(
        f"""async () => {{ {LOAD}
        const {{ register }} = await load("router.js");
        const {{ show, el }} = await load("dom.js");
        const screen = (text) => (params) => show(text, true, el("p", {{ text: `${{text}} ${{params.id || ""}}` }}));
        register({{ pattern: "#/create/clip", tab: "create", render: screen("Clip") }});
        register({{ pattern: "#/create/pack/:id", tab: "create", render: screen("Pack") }});
        register({{ pattern: "#/queue", tab: "queue", render: screen("My queue") }});
    }}"""
    )

    phone.evaluate("location.hash = '#/create/clip'")
    expect(phone.locator("#title")).to_have_text("Clip")
    current(phone, "Create")
    phone.evaluate("location.hash = '#/create/pack/abc'")
    expect(phone.locator("#view")).to_have_text("Pack abc")
    # A sub-address nobody registered shows the tab's own screen.
    phone.evaluate("location.hash = '#/create/nothing'")
    expect(phone.locator("#title")).to_have_text("Create")
    tab(phone, "Queue").click()
    expect(phone.locator("#view")).to_have_text(re.compile("My queue"))
