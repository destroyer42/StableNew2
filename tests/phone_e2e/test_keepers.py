"""PHONE-UX-31 in a real browser: pick the keepers, behind a Settings switch that is off by default.

- off by default, and with it off the variations of a prompt open on the usual decide screen;
- on, they open four to a screen with marks, counts and three buttons, and no swipe decides;
- "Delete all" and "Keep N, delete the rest" are one decision under one Undo;
- "One by one" opens the usual screen; more than four page sideways and the count stays in the strip.
"""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, decisions, hook, pair, release_held, swipe, wait_for
from tests.phone_e2e.sizes import SIZES
from tests.review_gateway_service.labels_file import label


def start(
    phone: Any, gateway: Any, *, variations: int = 3, on: bool = True
) -> list[dict[str, str]]:
    """``variations`` pictures of one prompt and one of another, oldest first; returns their item refs."""

    refs = [
        gateway.publish(
            f"var{n}",
            colour=n,
            info={"pack": "000-Style", "prompt_number": 1, "variant": n + 1, "seed": str(40 + n)},
        )
        for n in range(variations)
    ]
    refs.append(gateway.publish("other", info={"pack": "000-Style", "prompt_number": 2}))
    pair(phone, gateway)
    if on:
        phone.evaluate("location.hash = '#/settings'")
        hook(phone, "settings.keepers").locator("[data-segment='on']").click()
    phone.goto(f"/#/triage/{RUN}/{refs[0]['library_id']}")
    return refs


def cells(phone: Any) -> Any:
    return hook(phone, "keepers.cell")


def waiting(phone: Any) -> None:
    expect(hook(phone, "keepers.delete-all")).to_be_enabled()
    phone.wait_for_timeout(300)


def sent(gateway: Any, count: int) -> dict[str, str]:
    found = wait_for(
        lambda: len(decisions(gateway.outbox())) >= count and decisions(gateway.outbox())
    )
    return {record["target"]["library_id"]: record["decision"]["verdict"] for record in found}


def test_the_switch_is_off_by_default_and_the_decide_screen_is_unchanged(phone, gateway) -> None:
    start(phone, gateway, on=False)

    expect(hook(phone, "triage.keep")).to_be_enabled()
    expect(hook(phone, "triage.decisions").locator("button")).to_have_count(3)
    expect(cells(phone)).to_have_count(0)

    phone.evaluate("location.hash = '#/settings'")
    chosen = hook(phone, "settings.keepers").locator("[aria-pressed='true']")
    expect(chosen).to_have_attribute("data-segment", "off")


def test_marks_counts_and_the_three_buttons(phone, gateway) -> None:
    start(phone, gateway)
    waiting(phone)

    expect(cells(phone)).to_have_count(3)
    expect(hook(phone, "triage.position")).to_have_text(
        label("keepers.place", first=1, last=3, total=4)
    )
    expect(hook(phone, "keepers.keep-rest")).to_be_disabled()
    expect(hook(phone, "keepers.delete-all")).to_have_text(label("keepers.delete_all"))
    expect(hook(phone, "keepers.one-by-one")).to_have_text(label("keepers.one_by_one"))

    cells(phone).nth(0).click()
    cells(phone).nth(2).click()
    expect(cells(phone).nth(0)).to_have_attribute("aria-pressed", "true")
    tick = cells(phone).nth(0).locator("[data-hook='keepers.tick']")
    expect(tick).to_be_visible()
    expect(tick).to_contain_text(label("keepers.word"))
    expect(cells(phone).nth(1)).to_have_attribute("aria-pressed", "false")
    expect(hook(phone, "keepers.count")).to_have_text(label("keepers.marked", kept=2, total=3))
    expect(hook(phone, "keepers.keep-rest")).to_have_text(label("keepers.keep_rest", kept=2))

    cells(phone).nth(2).click()
    expect(hook(phone, "keepers.keep-rest")).to_have_text(label("keepers.keep_rest", kept=1))

    swipe(phone, 150, 0, selector="[data-hook='keepers.pages']")
    expect(cells(phone)).to_have_count(3)
    release_held(phone)
    assert decisions(gateway.outbox()) == []


def test_keep_the_marked_delete_the_rest_and_one_undo_restores_every_item(phone, gateway) -> None:
    refs = start(phone, gateway)
    waiting(phone)
    cells(phone).nth(1).click()

    hook(phone, "keepers.keep-rest").click()
    expect(cells(phone)).to_have_count(0)  # on to the other prompt's picture
    expect(hook(phone, "triage.position")).to_have_text(label("triage.position", n=4, total=4))
    hook(phone, "core.undo").click()

    expect(cells(phone)).to_have_count(3)
    expect(cells(phone).nth(1)).to_have_attribute("aria-pressed", "true")
    waiting(phone)
    release_held(phone)
    assert decisions(gateway.outbox()) == []

    hook(phone, "keepers.keep-rest").click()
    release_held(phone)
    ids = [ref["library_id"] for ref in refs[:3]]
    assert sent(gateway, 3) == {ids[0]: "delete", ids[1]: "keep", ids[2]: "delete"}


def test_delete_all_deletes_the_set_only(phone, gateway) -> None:
    refs = start(phone, gateway)
    waiting(phone)

    hook(phone, "keepers.delete-all").click()
    release_held(phone)

    assert sent(gateway, 3) == {ref["library_id"]: "delete" for ref in refs[:3]}


def test_one_by_one_opens_the_usual_screen(phone, gateway) -> None:
    start(phone, gateway)
    waiting(phone)

    hook(phone, "keepers.one-by-one").click()

    expect(hook(phone, "triage.keep")).to_be_enabled()
    expect(cells(phone)).to_have_count(0)


def test_more_than_four_page_sideways_and_the_arrows_pass_the_set(phone, gateway) -> None:
    start(phone, gateway, variations=6)
    for size in SIZES:
        phone.set_viewport_size({"width": size[0], "height": size[1]})
        waiting(phone)
        expect(hook(phone, "keepers.page")).to_have_count(2)
        expect(cells(phone).nth(0)).to_be_in_viewport()
        expect(cells(phone).nth(3)).to_be_in_viewport()
        expect(cells(phone).nth(4)).not_to_be_in_viewport()
        boxes = [cells(phone).nth(at).bounding_box() for at in range(4)]
        assert boxes[0]["y"] == boxes[1]["y"] < boxes[2]["y"] == boxes[3]["y"]
        assert phone.locator(".keepers-stage").bounding_box()["height"] >= 0.74 * size[1]

    hook(phone, "keepers.pages").evaluate("node => node.scrollTo(node.clientWidth, 0)")
    expect(cells(phone).nth(4)).to_be_in_viewport()
    expect(hook(phone, "triage.position")).to_have_text(
        label("keepers.place", first=1, last=6, total=7)
    )

    expect(hook(phone, "triage.previous")).to_be_disabled()
    hook(phone, "triage.next").click()
    expect(cells(phone)).to_have_count(0)
    expect(hook(phone, "triage.position")).to_have_text(label("triage.position", n=7, total=7))
