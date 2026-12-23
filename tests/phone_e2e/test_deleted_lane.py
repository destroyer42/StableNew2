"""DELETE-OWN-LANE: the "Deleted" lane on the phone, and a reason given with the tap that deletes, in a real browser.

Every outcome is asserted on the records the PC would list, not only on the screen."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import decisions, hook, pair, ready, release_held, wait_for
from tests.phone_e2e.sizes import SIZES, viewport
from tests.phone_e2e.test_review_lanes_triage import LISTS, publish_lists, review_all, sent, unsent
from tests.phone_e2e.test_review_lanes_view import entry, lane, publish_lanes

DELETED = {
    "id": "deleted",
    "label": "Deleted",
    "media": ["image", "clip"],
    "actions": [],
    "upload": "now",
    "order": 998,
    "system": True,
}
WITH_LANE = {**LISTS, "lane_hold": True, "lanes": [*LISTS["lanes"], DELETED]}
LANES = ("rework", "gallery", "inbox", "done")


def publish(gateway, deleted: list, rework: list | None = None) -> None:
    items = {"rework": rework or []}
    lanes = [lane(name, items.get(name, [])) for name in LANES]
    body = {"lanes": [*lanes, lane("deleted", deleted)], "not_on_phone": {}}
    publish_lanes(gateway, body)


def open_lanes(phone) -> None:
    """The Lanes tab opened afresh, which reads the lanes again."""

    phone.goto("/#/")
    hook(phone, "tabs.lanes").click()


def start(phone, gateway) -> tuple[dict[str, dict[str, str]], str]:
    """Three deleted items (newest first; the second has no reason) and one in Rework."""

    refs = {name: gateway.publish(name, colour=at) for at, name in enumerate("abcr")}
    revision = publish_lists(gateway, WITH_LANE)
    publish(
        gateway,
        [
            entry(gateway, refs["a"], reasons=["hands", "other"], note="Six fingers"),
            entry(gateway, refs["b"]),
            entry(gateway, refs["c"]),
        ],
        [entry(gateway, refs["r"], reasons=["face"])],
    )
    pair(phone, gateway, scopes=("review", "queue"))
    open_lanes(phone)
    phone.locator(".lane-row[data-lane=deleted]").click()
    expect(phone.locator(".lane-group")).to_have_count(2)
    return refs, revision


def group(phone, at: int):
    return phone.locator(".lane-group").nth(at).locator(".lane-item")


def reason(phone, name: str):
    return hook(phone, "lanes.reasons").locator(f'[data-chip="{name}"]')


def decided(gateway) -> dict:
    [record] = sent(gateway).values()
    return record["decision"]


def test_the_lane_opens_as_two_groups_without_a_reason_first(phone, gateway) -> None:
    refs, _revision = start(phone, gateway)
    shown = [
        [row.get_attribute("data-anchor") for row in group(phone, at).all()] for at in range(2)
    ]
    assert shown == [[refs["b"]["library_id"], refs["c"]["library_id"]], [refs["a"]["library_id"]]]
    expect(group(phone, 1)).to_contain_text("Six fingers")


def test_reasons_are_one_tap_and_the_item_keeps_its_place(phone, gateway) -> None:
    refs, revision = start(phone, gateway)
    group(phone, 0).first.click()
    reason(phone, "face").click()
    expect(reason(phone, "face")).to_have_attribute("aria-pressed", "true")
    hook(phone, "chips.note").fill("blurred")
    release_held(phone)
    assert decided(gateway) == {
        "verdict": "delete",
        "favorite": False,
        "tags": [],
        "reasons": ["face", "other"],
        "note": "blurred",
        "lists_revision": revision,
    }

    hook(phone, "lanes.next").click()  # the next one without a reason, though this one has one now
    wait_for(
        lambda: phone.url.endswith(refs["c"]["library_id"]), what="the next item", page=phone
    )
    hook(phone, "lanes.close").click()
    expect(group(phone, 0)).to_have_count(1)
    expect(group(phone, 1)).to_have_count(2)


def test_a_note_is_cleared_only_by_clearing_it(phone, gateway) -> None:
    _refs, revision = start(phone, gateway)
    group(phone, 1).first.click()
    expect(hook(phone, "chips.note")).to_have_value("Six fingers")
    hook(phone, "chips.note").fill("")
    release_held(phone)
    assert decided(gateway) == {
        "verdict": "delete",
        "favorite": False,
        "tags": [],
        "reasons": ["hands"],
        "note": "",
        "lists_revision": revision,
    }


def test_a_reason_alone_says_nothing_of_a_note(phone, gateway) -> None:
    start(phone, gateway)
    group(phone, 0).first.click()
    hook(phone, "chips.note").fill("x")
    hook(phone, "chips.note").fill("")  # never sent, so there is nothing to clear
    reason(phone, "face").click()
    release_held(phone)
    assert "note" not in decided(gateway)


def test_undo_brings_back_what_it_said(phone, gateway) -> None:
    start(phone, gateway)
    group(phone, 0).first.click()
    reason(phone, "face").click()
    phone.locator("#undo").click()
    expect(reason(phone, "face")).to_have_attribute("aria-pressed", "false")
    assert unsent(phone) == []


def test_restore_is_an_ordinary_keep(phone, gateway) -> None:
    refs, _revision = start(phone, gateway)
    group(phone, 1).first.click()
    hook(phone, "lanes.restore").click()
    expect(group(phone, 0)).to_have_count(2)
    expect(phone.locator(".lane-item")).to_have_count(2)
    release_held(phone)
    assert decided(gateway) == {"verdict": "keep", "favorite": False, "tags": []}
    assert list(sent(gateway)) == [refs["a"]["library_id"]]


def test_many_get_a_reason_or_are_restored_at_once(phone, gateway) -> None:
    start(phone, gateway)
    phone.get_by_role("button", name="Select", exact=True).click()
    group(phone, 0).nth(0).click()
    group(phone, 0).nth(1).click()
    hook(phone, "lanes.select-reasons").click()
    phone.locator('#sheet [data-chip="artifacts"]').click()
    hook(phone, "decide.apply").click()
    expect(group(phone, 0)).to_have_count(3)  # one group is left: all have a reason
    release_held(phone)
    records = sent(gateway, 2)
    assert [record["decision"]["reasons"] for record in records.values()] == [["artifacts"]] * 2


def test_a_delete_in_another_lane_moves_it_here_and_no_move_leads_here(phone, gateway) -> None:
    refs, _revision = start(phone, gateway)
    open_lanes(phone)
    phone.locator(".lane-row[data-lane=rework]").click()
    phone.locator(".lane-item .lane-item-text").first.click()
    expect(hook(phone, "chips.lanes")).not_to_contain_text("Deleted")
    hook(phone, "lanes.move").click()
    expect(phone.locator("#sheet")).to_contain_text("Gallery")
    expect(phone.locator("#sheet")).not_to_contain_text("Deleted")
    phone.locator("#sheet").get_by_role("button", name="Close").click()
    hook(phone, "lanes.delete").click()
    hook(phone, "decide.apply").click()
    release_held(phone)
    wait_for(lambda: len(decisions(gateway.outbox())) == 1, what="the delete", page=phone)
    open_lanes(phone)
    expect(phone.locator(".lane-row[data-lane=deleted] .chip")).to_have_text("4")
    expect(phone.locator(".lane-unsent")).to_have_count(1)

    publish(gateway, [entry(gateway, refs[name]) for name in "rabc"])
    open_lanes(phone)
    expect(phone.locator(".lane-unsent")).to_have_count(0)  # the PC lists it there: done with


@pytest.mark.parametrize("size", SIZES)
def test_the_deleted_item_keeps_the_picture_large_and_its_targets_big(phone, gateway, size) -> None:
    start(phone, gateway)
    phone.set_viewport_size(viewport(size))
    group(phone, 0).first.click()
    assert hook(phone, "lanes.stage").bounding_box()["height"] >= 0.75 * size[1] - 1
    for button in [reason(phone, "face"), hook(phone, "lanes.restore")]:
        box = button.bounding_box()
        assert min(box["width"], box["height"]) >= 44, box


# --- the decide screen: a reason in the tap that deletes ------------------------------------------------------------


def review(phone, gateway, count: int = 2) -> str:
    for at in range(count):
        gateway.publish(f"n{at}", colour=at)
    revision = publish_lists(gateway, WITH_LANE)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.review_lists'))"),
        what="the lists on the phone",
        page=phone,
    )
    review_all(phone, count)
    return revision


def quick(phone, name: str):
    return phone.locator(f'[data-hook="triage.delete-reason"][data-reason="{name}"]')


def test_one_tap_deletes_the_picture_with_its_reason_and_moves_on(phone, gateway) -> None:
    revision = review(phone, gateway)
    ready(phone)
    quick(phone, "hands").click()
    expect(hook(phone, "triage.position")).to_have_text("2 / 2")
    expect(phone.locator('.chiprow [data-chip="hands"]')).to_have_attribute("aria-pressed", "true")
    release_held(phone)
    assert decided(gateway) == {
        "verdict": "delete",
        "favorite": False,
        "tags": [],
        "reasons": ["hands"],
        "lists_revision": revision,
    }


def test_the_reasons_and_the_lanes_share_the_line_and_the_picture_keeps_its_room(
    phone, gateway
) -> None:
    review(phone, gateway)
    ready(phone)
    for size in SIZES:
        phone.set_viewport_size(viewport(size))
        assert hook(phone, "triage.stage").bounding_box()["height"] >= 0.75 * size[1] - 1
        first = quick(phone, "face").bounding_box()
        assert min(first["width"], first["height"]) >= 44, first
        expect(quick(phone, "face")).to_be_in_viewport(ratio=1)
        expect(hook(phone, "chips.lanes").locator("button").first).to_be_in_viewport(ratio=1)


def test_a_plain_delete_asks_nothing_and_a_decided_picture_has_no_quick_reason(
    phone, gateway
) -> None:
    review(phone, gateway)
    ready(phone)
    hook(phone, "triage.delete").click()
    expect(hook(phone, "triage.position")).to_have_text("2 / 2")
    hook(phone, "triage.previous").click()
    expect(quick(phone, "face")).to_have_count(0)
    release_held(phone)
    assert decided(gateway) == {"verdict": "delete", "favorite": False, "tags": []}


def test_a_note_sent_and_then_cleared_in_the_last_decision_is_cleared_on_the_pc(
    phone, gateway
) -> None:
    review(phone, gateway)
    ready(phone)
    quick(phone, "face").click()
    phone.locator(".chiprow [data-hook='chips.note']").fill("soft")
    release_held(phone)
    wait_for(lambda: not unsent(phone), what="the delete sent", page=phone)
    phone.locator(".chiprow [data-hook='chips.note']").fill("")
    release_held(phone)
    wait_for(lambda: not unsent(phone), what="the change sent", page=phone)
    assert decided(gateway)["note"] == ""
    assert decided(gateway)["reasons"] == ["face"]
