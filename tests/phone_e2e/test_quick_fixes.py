"""PHONE-UX-06: one Undo for a whole batch, red delete confirms, the grid's Select button, in-app confirm sheets, and
Back and the highlighted tab on the screens that are opened from more than one place."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, decisions, hook, label, pair, wait_for

#: ``--delete`` (core/core.css), as the browser reports it.
RED = "rgb(196, 58, 51)"
HOLD_MS = 8000
UNSENT = "() => JSON.parse(localStorage.getItem('rg.unsent') || '[]').length"
NAMES = ("one", "two", "three")


def grid(phone: Any, gateway: Any) -> None:
    for index, name in enumerate(NAMES):
        gateway.publish(name, colour=index)
    phone.clock.install()  # the hold for Undo is timed: these tests move the page's clock past it
    pair(phone, gateway)
    phone.goto(f"/#/run/{RUN}")
    expect(hook(phone, "inbox.tile")).to_have_count(len(NAMES))


def delete_run(phone: Any) -> None:
    hook(phone, "inbox.delete-run").click()
    hook(phone, "inbox.delete-confirm").click()


def keep_rest(phone: Any) -> None:
    hook(phone, "inbox.keep-rest").click()


def nothing_was_sent(phone: Any, gateway: Any) -> None:
    phone.clock.run_for(HOLD_MS - 2000)
    assert phone.evaluate(UNSENT) == len(NAMES), "the whole batch is still on the phone"
    assert decisions(gateway.outbox()) == []


def one_undo_restores(phone: Any, gateway: Any) -> None:
    hook(phone, "core.undo").click()
    expect(hook(phone, "inbox.keep-rest")).to_have_text(label("inbox.keep_rest", n=len(NAMES)))
    expect(hook(phone, "core.undo")).to_be_hidden()
    expect(phone.locator(".grid .tile.keep, .grid .tile.delete")).to_have_count(0)
    assert phone.evaluate(UNSENT) == 0
    phone.clock.run_for(HOLD_MS * 2)
    assert decisions(gateway.outbox()) == []


def test_one_undo_takes_back_keep_the_rest(phone, gateway) -> None:
    grid(phone, gateway)
    keep_rest(phone)
    expect(phone.locator(".grid .tile.keep")).to_have_count(len(NAMES))
    nothing_was_sent(phone, gateway)
    one_undo_restores(phone, gateway)


def test_one_undo_takes_back_delete_this_run(phone, gateway) -> None:
    grid(phone, gateway)
    delete_run(phone)
    expect(phone.locator(".grid .tile.delete")).to_have_count(len(NAMES))
    nothing_was_sent(phone, gateway)
    one_undo_restores(phone, gateway)


def test_a_batch_is_sent_when_its_hold_ends(phone, gateway) -> None:
    grid(phone, gateway)
    keep_rest(phone)
    nothing_was_sent(phone, gateway)
    phone.clock.run_for(3000)
    wait_for(lambda: len(decisions(gateway.outbox())) == len(NAMES), what="three keeps", page=phone)


def test_delete_confirms_are_red(phone, gateway) -> None:
    grid(phone, gateway)
    hook(phone, "inbox.delete-run").click()
    expect(hook(phone, "inbox.delete-confirm")).to_have_css("background-color", RED)
    hook(phone, "inbox.delete-cancel").click()

    hook(phone, "inbox.grid-select").click()
    hook(phone, "inbox.select-all").click()
    hook(phone, "inbox.select-delete").click()
    expect(hook(phone, "decide.apply")).to_have_css("background-color", RED)


def test_the_select_button_starts_selecting_and_the_close_button_ends_it(phone, gateway) -> None:
    grid(phone, gateway)
    button = hook(phone, "inbox.grid-select")
    box = button.bounding_box()
    assert box is not None and box["height"] >= 44 and box["width"] >= 44, box
    assert not phone.evaluate(
        "document.documentElement.scrollWidth > document.documentElement.clientWidth"
    )
    button.click()
    expect(hook(phone, "core.selected-count")).to_have_text(label("core.selected", n=0))
    hook(phone, "inbox.tile").first.click()
    expect(hook(phone, "core.selected-count")).to_have_text(label("core.selected", n=1))
    hook(phone, "core.stop-selecting").click()
    expect(button).to_be_visible()


# --- Back and the highlighted tab ------------------------------------------------------------------------------------


def go(phone: Any, address: str) -> None:
    """A tap on what links to ``address``: the rows and cards that do only set it."""

    phone.evaluate(f"location.hash = '{address}'")


def on(phone: Any, address: str, tab: str) -> None:
    phone.wait_for_function(f"() => (location.hash || '#/') === '{address}'")
    expect(hook(phone, f"tabs.{tab}")).to_have_attribute("aria-current", "page")
    expect(phone.locator("#tabs a[aria-current]")).to_have_count(1)


def opened(phone: Any, address: str, tab: str) -> None:
    """Go there and wait until it is drawn: the address and the tab change before the screen does."""

    came_from = hook(phone, "core.title").inner_text()
    go(phone, address)
    on(phone, address, tab)
    expect(hook(phone, "core.title")).not_to_have_text(came_from)


def back(phone: Any) -> None:
    hook(phone, "core.back").click()


def test_recipes_stay_with_the_tab_they_were_opened_from(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    for root, tab in (("#/create", "create"), ("#/more", "more")):
        hook(phone, f"tabs.{tab}").click()
        on(phone, root, tab)  # its screen is up before the next tap
        go(phone, "#/recipes")
        on(phone, "#/recipes", tab)
        go(phone, "#/recipes/some-recipe")
        on(phone, "#/recipes/some-recipe", tab)
        back(phone)
        on(phone, "#/recipes", tab)
        back(phone)
        on(phone, root, tab)


def test_learned_stays_with_the_tab_it_was_opened_from(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    for root, tab in (("#/more", "more"), ("#/", "review")):
        hook(phone, f"tabs.{tab}").click()
        on(phone, root, tab)  # its screen is up before the next tap
        go(phone, "#/learned")
        on(phone, "#/learned", tab)
        go(phone, "#/learned/test/prp-0123456789abcdef")
        on(phone, "#/learned/test/prp-0123456789abcdef", tab)
        back(phone)
        on(phone, "#/learned", tab)
        back(phone)
        on(phone, root, tab)


def test_back_from_the_waiting_requests_returns_to_where_they_were_opened(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway, scopes=("review", "queue"))
    on(phone, "#/", "review")
    for start, tab in (("#/queue", "queue"), (f"#/run/{RUN}", "review")):
        opened(phone, start, tab)
        title = hook(phone, "core.title").inner_text()
        opened(phone, "#/requests", "queue")
        back(phone)
        on(phone, start, tab)
        expect(hook(phone, "core.title")).to_have_text(title)


def test_a_link_into_these_screens_still_has_a_way_back(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    for address, tab, root, root_tab in (
        ("#/recipes", "more", "#/more", "more"),
        ("#/requests", "queue", "#/queue", "queue"),
        ("#/learned", "review", "#/", "review"),
    ):
        phone.goto(f"/{address}")
        phone.reload()  # a fresh load: nothing led here
        on(phone, address, tab)
        back(phone)
        on(phone, root, root_tab)


# --- the in-app confirm sheet ----------------------------------------------------------------------------------------


def test_updating_the_pc_asks_on_a_sheet_first(phone, gateway) -> None:
    gateway.pc_status("1" * 40, "2" * 40)
    pair(phone, gateway, scopes=("review", "queue", "admin"))
    asked: list[str] = []
    phone.on(
        "request",
        lambda request: asked.append(request.url) if "/api/admin/updates" in request.url else None,
    )
    posts = lambda: [url for url in asked if url.endswith("/api/admin/updates")]  # noqa: E731
    phone.goto("/#/update")

    hook(phone, "status.update-run").click()
    expect(hook(phone, "status.update-text")).to_contain_text("2222222222")
    hook(phone, "status.update-cancel").click()
    expect(hook(phone, "core.sheet")).to_have_count(0)
    expect(hook(phone, "status.update-run")).to_be_enabled()
    hook(phone, "status.update-run").click()
    phone.go_back()  # the phone's Back is "no" as well
    expect(hook(phone, "core.sheet")).to_have_count(0)
    before = len(asked)

    hook(phone, "status.update-run").click()
    hook(phone, "status.update-confirm").click()
    wait_for(lambda: len(asked) > before, what="the update request", page=phone)
    assert posts()
