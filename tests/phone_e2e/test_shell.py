"""PHONE-CONTROL P0b (CTL-SHELL) in a real browser: the bottom tab bar, the five tabs' screens and their routes.

PHONE-NAV (owner, 2026-11-29): Lanes has the tab next to Review, and Rate is a row under More."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from tests.phone_e2e.harness import LOAD, RUN, hook, label, pair, ready

# The five tabs in their order. The Lanes screens' wording moves to the labels file with their own package.
TABS = {
    "review": label("inbox.tab"),
    "lanes": "Lanes",
    "create": label("core.tab.create"),
    "queue": label("core.tab.queue"),
    "more": label("core.tab.more"),
}
HEAD = "a" * 40
MAIN = "b" * 40


def tab(phone, name: str):
    return hook(phone, f"tabs.{name}")


def current(phone, name: str) -> None:
    expect(phone.locator("#tabs a[aria-current='page']")).to_have_text(TABS[name])


def test_the_tab_bar_holds_five_tabs_and_marks_the_one_shown(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway)

    expect(phone.locator("#tabs a")).to_have_text(list(TABS.values()))
    current(phone, "review")
    for name, address in (
        ("lanes", "#/lanes"),
        ("create", "#/create"),
        ("queue", "#/queue"),
        ("more", "#/more"),
        ("review", "#/"),
    ):
        tab(phone, name).click()
        expect(hook(phone, "core.title")).to_have_text(TABS[name])
        current(phone, name)
        assert phone.evaluate("location.hash") == address


def test_screens_below_a_tab_keep_it_marked(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway)

    hook(phone, "inbox.section-pipeline").click()
    current(phone, "review")
    phone.evaluate(f"location.hash = '#/run/{RUN}'")
    current(phone, "review")
    phone.evaluate("location.hash = '#/settings'")
    current(phone, "more")
    phone.evaluate("location.hash = '#/requests'")
    current(phone, "queue")
    phone.evaluate("location.hash = '#/lanes/rework'")
    current(phone, "lanes")
    phone.evaluate("location.hash = '#/rate'")
    current(phone, "more")


def test_create_greys_its_cards_with_reasons_and_queue_leads_to_what_waits(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))

    tab(phone, "create").click()
    for card in ("create.packs", "clips.lab", "create.learn", "create.movements", "create.recipes"):
        expect(hook(phone, card)).to_have_attribute(
            "aria-disabled", "true"
        )  # greyed, with its reason
    expect(hook(phone, "create.packs")).to_contain_text(label("create.packs.off"))
    expect(phone.locator("#view")).not_to_contain_text("coming soon")
    expect(hook(phone, "core.back")).to_be_hidden()

    tab(phone, "queue").click()
    expect(phone.locator("#view")).to_contain_text("has not sent its queue")
    hook(phone, "queued.waiting").click()
    expect(hook(phone, "core.title")).to_have_text("Sent")
    current(phone, "queue")
    hook(phone, "core.back").click()
    expect(hook(phone, "core.title")).to_have_text(label("core.tab.queue"))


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

    tab(phone, "queue").click()
    expect(hook(phone, "queued.waiting")).to_contain_text("(1)")
    hook(phone, "queued.waiting").click()
    expect(hook(phone, "core.title")).to_have_text("Sent")


def test_a_phone_that_may_not_queue_sees_no_waiting_list_on_the_queue_tab(phone, gateway) -> None:
    pair(phone, gateway)

    tab(phone, "queue").click()
    expect(phone.locator("#view")).to_contain_text("not allowed to queue")
    expect(hook(phone, "queued.waiting")).to_have_count(0)


def test_a_phone_without_the_update_grant_is_told_why_and_where_to_get_it(phone, gateway) -> None:
    pair(phone, gateway)

    tab(phone, "more").click()
    expect(hook(phone, "status.update-pc")).to_have_count(0)
    expect(hook(phone, "status.update-why")).to_have_text(label("status.update_not_granted"))
    assert "Pair for remote update" in label("status.update_not_granted")

    phone.evaluate("location.hash = '#/update'")
    expect(hook(phone, "status.update-why")).to_have_text(label("status.update_not_granted"))


def test_more_holds_settings_and_back_returns_to_more(phone, gateway) -> None:
    pair(phone, gateway)

    tab(phone, "more").click()
    expect(hook(phone, "status.update-pc")).to_have_count(0)
    hook(phone, "core.settings").click()
    expect(hook(phone, "core.title")).to_have_text(label("core.settings"))
    current(phone, "more")
    hook(phone, "core.back").click()
    expect(hook(phone, "core.title")).to_have_text(label("core.tab.more"))


def test_more_offers_update_the_pc_to_a_phone_paired_for_it(phone, gateway) -> None:
    gateway.pc_status(HEAD, MAIN)
    pair(phone, gateway, scopes=("review", "queue", "admin"))

    tab(phone, "more").click()
    hook(phone, "status.update-pc").click()
    expect(hook(phone, "status.pc")).to_contain_text("PC last reported")
    current(phone, "more")
    hook(phone, "core.back").click()
    expect(hook(phone, "core.title")).to_have_text(label("core.tab.more"))


def test_home_leaves_lanes_settings_and_the_update_to_their_own_places(phone, gateway) -> None:
    gateway.pc_status(HEAD, MAIN)
    gateway.publish("one")
    pair(phone, gateway, scopes=("review", "queue", "admin"))

    expect(hook(phone, "inbox.review-all")).to_be_visible()
    for name in ("core.settings", "status.update-pc"):
        expect(hook(phone, name)).to_have_count(0)
    expect(phone.locator("#view")).not_to_contain_text(TABS["lanes"])


def test_continue_opens_the_run_and_the_picture_the_owner_left(phone, gateway) -> None:
    for name in ("one", "two", "three"):
        gateway.publish(name)
    pair(phone, gateway)
    expect(hook(phone, "inbox.continue")).to_have_count(0)  # nothing has been left yet

    hook(phone, "inbox.review-all").click()
    ready(phone)
    hook(phone, "triage.next").click()
    ready(phone)
    left = phone.evaluate("location.hash")
    tab_home = "location.hash = '#/'"
    phone.evaluate(tab_home)
    phone.reload()

    hook(phone, "inbox.continue").click()
    ready(phone)
    assert phone.evaluate("location.hash") == left
    expect(hook(phone, "triage.position")).to_contain_text("2 / 3")

    for _ in range(2):  # to the end of the run
        hook(phone, "triage.keep").click()
        phone.wait_for_timeout(400)
    expect(hook(phone, "triage.summary")).to_be_visible()
    phone.evaluate(tab_home)
    expect(hook(phone, "core.title")).to_have_text(label("core.review"))
    expect(hook(phone, "inbox.continue")).to_have_count(0)


def test_the_tab_bar_makes_way_for_an_item_and_for_pairing(phone, gateway) -> None:
    gateway.publish("one")
    phone.goto("/")
    expect(hook(phone, "core.title")).to_have_text("Pair this phone")
    expect(phone.locator("#tabs")).to_be_hidden()

    pair(phone, gateway)
    expect(phone.locator("#tabs")).to_be_visible()
    hook(phone, "inbox.review-all").click()
    ready(phone)
    expect(phone.locator("#tabs")).to_be_hidden()
    # The decision buttons reach the bottom of the screen, as before the tab bar.
    box = hook(phone, "triage.last").bounding_box()  # the zone under the choices is the last
    assert box and abs(box["y"] + box["height"] - phone.viewport_size["height"]) <= 1
    hook(phone, "triage.close").click()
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


def test_a_card_contributed_to_create_replaces_the_empty_line(phone, gateway) -> None:
    pair(phone, gateway)
    phone.evaluate(
        f"""async () => {{ {LOAD}
        const {{ slots }} = await load("slots.js");
        const {{ el }} = await load("dom.js");
        slots.contribute("create.cards", () => el("button", {{ type: "button", text: "Run a pack", hook: "test.card" }}));
    }}"""
    )

    tab(phone, "create").click()
    expect(hook(phone, "test.card")).to_be_visible()
    expect(hook(phone, "core.create-none")).to_have_count(0)


def test_a_features_screen_replaces_the_stand_in_and_its_sub_routes_are_its_own(
    phone, gateway
) -> None:
    pair(phone, gateway)
    phone.evaluate(
        f"""async () => {{ {LOAD}
        const {{ register, route }} = await load("router.js");
        const {{ show, el }} = await load("dom.js");
        location.hash = "#/queue"; // the queue's own screen comes with its tab; what is registered later replaces it
        await route();
        const screen = (text) => (params) => show(text, true, el("p", {{ text: `${{text}} ${{params.id || ""}}` }}));
        register({{ pattern: "#/create/clip", tab: "create", render: screen("Clip") }});
        register({{ pattern: "#/create/pack/:id", tab: "create", render: screen("Pack") }});
        register({{ pattern: "#/queue", tab: "queue", render: screen("My queue") }});
    }}"""
    )

    phone.evaluate("location.hash = '#/create/clip'")
    expect(hook(phone, "core.title")).to_have_text("Clip")
    current(phone, "create")
    phone.evaluate("location.hash = '#/create/pack/abc'")
    expect(phone.locator("#view")).to_have_text("Pack abc")
    # A sub-address nobody registered shows the tab's own screen.
    phone.evaluate("location.hash = '#/create/nothing'")
    expect(hook(phone, "core.title")).to_have_text(label("core.tab.create"))
    tab(phone, "queue").click()
    expect(phone.locator("#view")).to_have_text(re.compile("My queue"))


def test_create_cards_are_ordered_and_one_that_cannot_run_is_greyed_with_its_reason(
    phone, gateway
) -> None:
    pair(phone, gateway)
    phone.evaluate(
        f"""async () => {{ {LOAD}
        const {{ slots }} = await load("slots.js");
        slots.contribute("create.cards", () => ({{ id: "b", order: 2, hook: "test.b", title: "Second", summary: "Does b.", open: () => {{}} }}));
        slots.contribute("create.cards", () => ({{ id: "a", order: 1, hook: "test.a", title: "First", summary: "Does a.", reason: "Not here.", open: () => {{}} }}));
    }}"""
    )

    tab(phone, "create").click()
    first, second = hook(phone, "test.a"), hook(phone, "test.b")
    expect(first).to_have_attribute("aria-disabled", "true")
    expect(first).to_contain_text("Not here.")
    expect(first).not_to_contain_text("Does a.")
    expect(second).to_contain_text("Does b.")
    expect(phone.locator("#view")).not_to_contain_text("coming soon")
    assert first.bounding_box()["y"] < second.bounding_box()["y"], (
        "ordered by the order each card declares"
    )
