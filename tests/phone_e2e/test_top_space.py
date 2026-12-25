"""PHONE-TOP-SPACE in a real browser: one header line, no empty band under it, and a long sheet's or form's buttons at
the top as well.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, pair, wait_for
from tests.phone_e2e.sizes import OWNER, viewport
from tests.phone_e2e.test_create_recent import open_pack
from tests.phone_e2e.test_run_pack import controls, publish_pack

#: A sheet made by the shared ``sheet()``: ``lines`` of words, a button that counts its presses and one that is off.
SHEET = """async (lines) => {
  const version = document.querySelector("meta[name=rg-version]").content;
  const { el, sheet } = await import(`/s/${version}/core/dom.js`);
  window.presses = 0;
  sheet(
    ...Array.from({ length: lines }, (_, at) => el("p", { text: `line ${at}` })),
    el("div", { class: "sheet-actions" }, [
      el("button", { type: "button", hook: "test.send", class: "primary", text: "Send", onclick: () => (window.presses += 1) }),
      el("button", { type: "button", hook: "test.off", text: "Off", disabled: "" }),
    ]),
  );
}"""

TOP = "#sheet .top-actions button"

HEADING = """() => {
  const box = (id) => document.getElementById(id).getBoundingClientRect();
  const title = document.getElementById("title");
  return { title: box("title"), line: box("pc-line"), heading: box("heading"), bar: box("bar"),
    cut: title.scrollWidth > title.clientWidth };
}"""


@pytest.mark.parametrize("width", [360, 384])
def test_the_name_and_the_pcs_line_share_one_line(phone, gateway, width) -> None:
    phone.set_viewport_size({"width": width, "height": OWNER[1]})
    pair(phone, gateway)
    expect(hook(phone, "core.pc-line")).to_be_visible()
    found = phone.evaluate(HEADING)
    assert found["line"]["top"] < found["title"]["bottom"], found
    assert found["line"]["left"] >= found["title"]["right"], found
    assert abs(found["line"]["right"] - found["heading"]["right"]) <= 1, found
    assert not found["cut"], found


def test_a_long_name_keeps_its_words_and_the_line_is_drawn_short(phone, gateway) -> None:
    phone.set_viewport_size({"width": 360, "height": OWNER[1]})
    gateway.pc_status("1" * 40, "2" * 40)
    pair(phone, gateway)
    line = hook(phone, "core.pc-line")
    expect(line).to_contain_text("Queue:")
    full = line.text_content()
    phone.evaluate("document.getElementById('title').textContent = 'A rather long screen name'")
    expect(line).to_have_class(re.compile("(^| )short($| )"))
    assert line.text_content() == full, "the whole line stays for a screen reader"
    assert not phone.evaluate(HEADING)["cut"]


@pytest.mark.parametrize("root", ["20px", "24px"])
def test_with_large_text_nothing_in_the_header_is_cut(phone, gateway, root) -> None:
    phone.set_viewport_size({"width": 360, "height": OWNER[1]})
    pair(phone, gateway)
    expect(hook(phone, "core.pc-line")).to_be_visible()
    phone.evaluate(f"document.documentElement.style.fontSize = '{root}'")
    found = phone.evaluate(HEADING)
    assert not found["cut"] and found["line"]["bottom"] <= found["bar"]["bottom"], found


@pytest.mark.parametrize("screen", ["#/more", "#/kit"])
def test_a_screen_starts_close_under_the_header(phone, gateway, screen) -> None:
    pair(phone, gateway)
    phone.evaluate(f"location.hash = '{screen}'")
    expect(phone.locator("#view h2:visible").first).to_be_visible()
    gap = phone.evaluate(
        "[...document.querySelectorAll('#view h2')].find((h) => h.offsetHeight).getBoundingClientRect().top"
        " - document.getElementById('bar').getBoundingClientRect().bottom"
    )
    assert 0 <= gap <= 10, gap


def test_a_long_sheet_has_its_buttons_at_the_top_and_one_tap_sends_once(phone, gateway) -> None:
    phone.set_viewport_size(viewport(OWNER))
    pair(phone, gateway)
    phone.evaluate(SHEET, 60)
    expect(phone.locator(TOP)).to_have_count(2)
    phone.locator("#sheet .sheet-body").evaluate("node => node.scrollTo(0, 400)")
    send = phone.locator(TOP).first
    expect(send).to_be_in_viewport()
    expect(phone.locator(TOP).nth(1)).to_be_disabled()
    send.click()
    assert phone.evaluate("window.presses") == 1

    # It follows the real button, and a test or a screen reader still finds one of each.
    hook(phone, "test.send").evaluate("node => (node.disabled = true)")
    expect(send).to_be_disabled()
    hook(phone, "test.send").evaluate("node => node.remove()")
    expect(phone.locator(TOP)).to_have_count(1)
    expect(hook(phone, "test.off")).to_have_count(1)


def test_a_short_sheet_has_no_top_row_until_its_words_grow(phone, gateway) -> None:
    pair(phone, gateway)
    phone.evaluate(SHEET, 2)
    expect(hook(phone, "test.send")).to_be_visible()
    expect(phone.locator(TOP)).to_have_count(0)
    phone.locator("#sheet .sheet-body").evaluate(
        "node => { for (let at = 0; at < 60; at += 1) node.insertBefore(document.createElement('p'),"
        " node.lastElementChild).textContent = 'late'; }"
    )
    expect(phone.locator(TOP)).to_have_count(2)


def test_a_long_forms_send_button_is_at_the_top_too(phone, gateway) -> None:
    publish_pack(gateway)  # the PC has not been there, so the run waits for it
    open_pack(phone, gateway)
    hook(phone, "create.row_tick").nth(2).check()
    phone.set_viewport_size({"width": OWNER[0], "height": 360})
    top = phone.locator(".top-actions-screen button")
    expect(top).to_have_count(1)
    expect(top).to_be_in_viewport()
    top.click()
    wait_for(lambda: controls(gateway, "queue"), what="the waiting run", page=phone)
    assert len(controls(gateway, "queue")) == 1
