"""REVIEW-LANES LANES-D in a real browser: a lane's lists, Move to… with Undo, Mark
done, Fix ▸, Fix all N (one combined summary, N confirms) and Rate these N, against a gateway holding the PC's
``review_lists`` and ``lanes`` sections from fixtures.

Every outcome is asserted on the records the PC would list, not only on the screen.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import (
    RUN,
    SCHEMA_VERSION,
    decisions,
    hook,
    pair,
    ready,
    release_held,
    swipe,
    wait_for,
)
from tests.phone_e2e.sizes import PHONE, SIZES, viewport
from tests.phone_e2e.test_review_lanes_triage import LISTS, publish_lists, sent

REVISION = "cd" * 32


def lib(name: str) -> str:
    return f"lib-{name:_<8}"


def entry(gateway, ref: dict[str, str], state: str = "waiting", **extra: Any) -> dict[str, Any]:
    return {**ref, "media": "image", "state": state, "since": gateway.clock.stamp(), **extra}


def publish_lanes(gateway, body: dict[str, Any]) -> None:
    """The PC's ``lanes`` overview, through the real sync API."""

    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    payload = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": "lanes",
        "revision": hashlib.sha256(canonical.encode()).hexdigest(),
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put("/sync/v1/catalog-sections/lanes", json=payload)
    assert response.status_code == 200, response.text


def lane(lane_id: str, items: list[dict[str, Any]], **counts: int) -> dict[str, Any]:
    waiting = sum(1 for item in items if item["state"] == "waiting")
    started = sum(1 for item in items if item["state"] == "started")
    done = sum(1 for item in items if item["state"] == "done")
    found = {"waiting": waiting, "started": started, "done_7d": done, **counts}
    found["count"] = counts.get("count", found["waiting"] + found["started"])
    return {"id": lane_id, "pages": 1, "items": items, **found}


def start(phone, gateway) -> dict[str, dict[str, str]]:
    """Six items, the lists and lanes as a PC would publish them, and a phone that has read both."""

    refs = {
        name: gateway.publish(name, colour=index)
        for index, name in enumerate(["n0", "n1", "n2", "n3", "n4", "n5"])
    }
    rework = [
        entry(gateway, refs["n0"], action="fix_hands", reasons=["hands"]),
        entry(gateway, refs["n1"], action="fix_face", reasons=["face"]),
        entry(gateway, refs["n2"], action="desk", reasons=["anatomy"]),
        entry(gateway, refs["n3"], "started", action="fix_hands", reasons=["hands"]),
        entry(gateway, refs["n4"], "done", action="fix_face"),
    ]
    publish_lanes(
        gateway,
        {
            "lanes": [
                lane("rework", rework, waiting=5, count=6),  # two more are on the desk only
                lane("rate", [entry(gateway, refs["n5"])]),
                lane("gallery", []),
                lane("inbox", []),
                lane("done", []),
            ],
            "not_on_phone": {"rework": 2},
        },
    )
    publish_lists(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.lanes'))"),
        what="the lanes on the phone",
        page=phone,
    )
    phone.goto("/#/")  # drawn again with the sections in hand
    expect(phone.locator("#tabs .tab-count")).to_have_text("7")  # the lanes are in
    return refs


def rows(phone, group: str):
    return phone.locator(".lane-group", has=phone.get_by_text(group, exact=True)).locator(
        ".lane-item"
    )


def open_lane(phone, name: str) -> None:
    hook(phone, "tabs.lanes").click()
    phone.locator(f".lane-row[data-lane={name}]").click()


def open_rework(phone) -> None:
    open_lane(phone, "rework")
    expect(phone.locator("#title")).to_have_text("Rework (6)")


def requests(gateway, step: str) -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] in ("action_request", "control_request")
        and record[record["kind"]]["params"]["step"] == step
    ]


def summary(gateway, action: str, title: str) -> dict[str, Any]:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": action,
        "revision": REVISION,
        "title": title,
        "lines": [f"{title} on this image"],
        "job_count": 1,
        "queue_position": "last",
        "warnings": [],
    }


def test_a_lane_lists_waiting_started_and_finished(phone, gateway) -> None:
    start(phone, gateway)
    open_rework(phone)
    expect(rows(phone, "Waiting")).to_have_count(3)
    expect(rows(phone, "Waiting").first).to_contain_text("Hands · Fix hands")
    expect(rows(phone, "Waiting").nth(2)).to_contain_text("Anatomy · on the desk")
    # Every Rework picture has Fix, one marked "on the desk" too (it opens the whole Rework sheet).
    expect(rows(phone, "Waiting").nth(2).get_by_role("button", name="Fix ▸")).to_be_visible()
    expect(rows(phone, "Started")).to_have_count(1)
    finished = phone.locator("details.lane-group")
    expect(finished.locator("summary")).to_have_text("Finished this week (1)")
    expect(finished.locator(".lane-item")).to_be_hidden()  # folded
    expect(phone.get_by_text("2 more on the desk only.")).to_be_visible()

    phone.locator("#back").click()
    expect(phone.locator("#title")).to_have_text("Lanes")
    expect(phone.locator(".lane-row[data-lane=rework]")).to_contain_text(
        "5 waiting · 1 started · 1 finished this week · 2 on the desk only"
    )


def test_the_finished_list_stays_open_while_items_are_selected_and_the_screen_refreshes(
    phone, gateway
) -> None:
    """Owner, 2026-12-11: it closed after every selection and on every refresh."""

    start(phone, gateway)
    open_rework(phone)
    finished = phone.locator("details.lane-group")
    picture = finished.locator(".lane-item")
    finished.locator("summary").click()
    expect(picture).to_be_visible()

    phone.get_by_role("button", name="Select", exact=True).click()
    picture.click()
    expect(phone.locator(".select-tools")).to_contain_text("1 selected")
    expect(picture).to_be_visible()
    rows(phone, "Waiting").first.click()
    expect(phone.locator(".select-tools")).to_contain_text("2 selected")
    expect(picture).to_be_visible()

    phone.evaluate("document.querySelector('details.lane-group').dataset.old = 'yes'")
    phone.wait_for_timeout(
        22_000
    )  # the timed refresh (20 s) finds nothing new and leaves the screen's nodes alone
    expect(phone.locator("details[data-old]")).to_have_count(
        1
    )  # GALLERY-VIEW; a changed list draws again, see test_gallery_view
    expect(picture).to_be_visible()
    expect(phone.locator(".select-tools")).to_contain_text("2 selected")

    phone.get_by_role("button", name="Stop selecting").click()
    picture.click()
    expect(phone.locator(".lane-view")).to_be_visible()
    hook(phone, "lanes.close").click()
    expect(picture).to_be_visible()  # and after looking at one

    finished.locator("summary").click()
    expect(picture).to_be_hidden()
    phone.get_by_role("button", name="Select", exact=True).click()
    expect(phone.locator(".select-tools")).to_be_visible()
    expect(picture).to_be_hidden()  # closed by hand, it stays closed


def test_a_move_is_a_keep_into_the_new_lane_and_undo_takes_it_back(phone, gateway) -> None:
    refs = start(phone, gateway)
    open_rework(phone)
    rows(phone, "Waiting").first.click()
    expect(phone.locator(".lane-view [role=status]")).to_have_text("Rework · Fix hands · waiting")
    phone.get_by_role("button", name="Move to…").click()
    phone.locator(".sheet").get_by_role("button", name="Later", exact=True).click()
    expect(phone.locator(".sheet")).to_contain_text("→ Later")
    phone.locator(".sheet").get_by_role("button", name="Move", exact=True).click()

    expect(phone.locator("#title")).to_have_text("Rework (5)")
    expect(rows(phone, "Waiting")).to_have_count(2)
    expect(phone.locator(".lane-unsent")).to_have_text("1 move not yet sent")
    phone.get_by_role("button", name="Undo").click()
    expect(phone.locator("#title")).to_have_text("Rework (6)")
    expect(rows(phone, "Waiting")).to_have_count(3)
    phone.wait_for_timeout(300)
    assert decisions(gateway.outbox()) == [], "Undo took it back before anything was sent"

    rows(phone, "Waiting").first.click()
    phone.get_by_role("button", name="Move to…").click()
    phone.locator(".sheet").get_by_role("button", name="Later", exact=True).click()
    phone.locator(".sheet").get_by_role("button", name="Move", exact=True).click()
    release_held(phone)
    decision = sent(gateway)[refs["n0"]["library_id"]]["decision"]
    assert decision["verdict"] == "keep" and decision["lane"] == {"id": "inbox"}
    assert decision["reasons"] == ["hands"], "the move keeps why it was rescued"
    # Sent, but the PC has not published its new lanes: the phone still shows where it went.
    phone.goto("/#/lanes/inbox")
    expect(phone.locator("#title")).to_have_text("Later (1)")
    expect(phone.locator(".lane-unsent")).to_have_text("1 move sent")


def test_mark_done_sends_a_keep_into_the_done_lane(phone, gateway) -> None:
    refs = start(phone, gateway)
    open_rework(phone)
    rows(phone, "Waiting").nth(1).click()
    phone.get_by_role("button", name="Mark done").click()
    expect(phone.locator("#title")).to_have_text("Rework (5)")
    release_held(phone)
    decision = sent(gateway)[refs["n1"]["library_id"]]["decision"]
    assert decision["lane"] == {"id": "done"} and decision["verdict"] == "keep"


def test_fix_opens_the_action_sheet_from_the_row_and_from_the_item_screen(phone, gateway) -> None:
    refs = start(phone, gateway)
    open_rework(phone)
    sheet = phone.locator("#sheet")
    rows(phone, "Waiting").first.get_by_role("button", name="Fix ▸").click()
    # The row opens the whole Rework sheet, the lane's suggestion marked; nothing is asked yet.
    expect(sheet.get_by_role("button", name="Fix hands")).to_have_class("primary")
    expect(sheet.get_by_role("button", name="Edit prompt")).to_be_visible()
    assert requests(gateway, "prepare") == []
    sheet.get_by_role("button", name="Fix hands").click()
    (prepared,) = wait_for(lambda: requests(gateway, "prepare"), what="the prepare request")
    assert prepared["action_request"]["action"] == "fix_hands"
    assert prepared["target"] == refs["n0"]
    phone.locator("#sheet").click(position={"x": 5, "y": 5})  # a tap outside the sheet closes it

    rows(phone, "Waiting").nth(1).click()
    # Owner, 2026-11-29: per-item actions live in their sheets, so the item screen has no row of them, only
    # Rework ▸ among its choices.
    expect(phone.locator(".fixes")).to_have_count(0)
    phone.locator(".lane-view .tray").get_by_role("button", name="Rework ▸").click()
    sheet.get_by_role("button", name="Fix face").click()
    wait_for(
        lambda: [
            r for r in requests(gateway, "prepare") if r["action_request"]["action"] == "fix_face"
        ],
        what="the Fix face prepare",
    )


def test_fix_all_shows_one_summary_sends_every_confirm_and_names_a_changed_summary(
    phone, gateway
) -> None:
    refs = start(phone, gateway)
    open_rework(phone)
    phone.get_by_role("button", name="Fix all 2 ▸").click()
    prepares = wait_for(
        lambda: len(requests(gateway, "prepare")) == 2 and requests(gateway, "prepare"),
        what="2 prepares",
    )
    by_item = {record["target"]["library_id"]: record for record in prepares}
    assert {record["action_request"]["action"] for record in prepares} == {"fix_hands", "fix_face"}
    for record in prepares:
        action = record["action_request"]["action"]
        gateway.acknowledge(
            record["record_id"], receipt={"action_summary": summary(gateway, action, action)}
        )

    sheet = phone.locator(".sheet")
    expect(sheet.locator(".lane-combined")).to_have_text(
        "2 jobs · Fix hands 1, Fix face 1 · runs after queued work"
    )
    expect(sheet.locator("h2")).to_have_count(1)  # one summary, not two
    hook(sheet, "flow.go").click()

    confirms = wait_for(
        lambda: len(requests(gateway, "confirm")) == 2 and requests(gateway, "confirm"),
        what="2 confirms",
    )
    for record in confirms:
        params = record["action_request"]["params"]
        assert params["prepared_record"] == by_item[record["target"]["library_id"]]["record_id"]
        assert params["summary_revision"] == REVISION
    changed = next(r for r in confirms if r["target"]["library_id"] == refs["n1"]["library_id"])
    queued = next(r for r in confirms if r is not changed)
    gateway.acknowledge(
        queued["record_id"],
        receipt={
            "job_ids": ["a" * 32],
            "action_summary": summary(gateway, "fix_hands", "Fix hands"),
        },
    )
    gateway.acknowledge(
        changed["record_id"],
        outcome="refused",
        reason_code="summary_changed",
        receipt={
            "action_summary": {**summary(gateway, "fix_face", "Fix face"), "revision": "ef" * 32}
        },
    )
    expect(sheet.get_by_role("heading", name="Fix all: 1 queued")).to_be_visible()
    expect(
        sheet.get_by_text("The PC's summary changed for 1 item, so it was not queued:")
    ).to_be_visible()
    named = sheet.locator(".lane-item", has=phone.get_by_role("button", name="Check ▸"))
    expect(named).to_contain_text("Fix face")
    named.get_by_role("button", name="Check ▸").click()
    wait_for(lambda: len(requests(gateway, "prepare")) == 1, what="the item asked again on its own")


def test_rate_these_registers_one_sitting_through_lane_op(phone, gateway) -> None:
    refs = start(phone, gateway)
    open_lane(phone, "rate")
    phone.get_by_role("button", name="Rate these 1").click()
    (prepared,) = wait_for(lambda: requests(gateway, "prepare"), what="the lane_op prepare")
    assert prepared["control_request"]["control"] == "lane_op"
    assert prepared["control_request"]["target"] == {"lane": "rate", "items": [refs["n5"]]}
    assert prepared["control_request"]["params"] == {"step": "prepare", "op": "rate_sitting"}
    gateway.acknowledge(
        prepared["record_id"],
        receipt={
            "action_summary": {
                **summary(gateway, "lane_op", "Rate 1 picture"),
                "queue_position": "none",
            }
        },
    )
    hook(phone, "flow.go").click()
    (confirmed,) = wait_for(lambda: requests(gateway, "confirm"), what="the lane_op confirm")
    assert confirmed["control_request"]["params"]["prepared_record"] == prepared["record_id"]


def test_moves_made_offline_are_shown_as_not_yet_sent_and_sent_once_back(phone, gateway) -> None:
    refs = start(phone, gateway)
    open_rework(phone)
    gateway.stop()
    rows(phone, "Waiting").nth(1).click()
    phone.get_by_role("button", name="Move to…").click()
    phone.locator(".sheet").get_by_role("button", name="Later", exact=True).click()
    phone.locator(".sheet").get_by_role("button", name="Move", exact=True).click()
    release_held(phone)
    expect(phone.locator(".lane-view")).to_have_count(
        0
    )  # the move leaves the item screen for the lane's list
    phone.locator("#back").click()
    expect(phone.locator(".lane-unsent")).to_have_text("1 move not yet sent")
    expect(phone.locator(".lane-row[data-lane=inbox] .chip")).to_have_text("1")
    gateway.start()
    phone.evaluate("window.dispatchEvent(new Event('online'))")
    assert sent(gateway)[refs["n1"]["library_id"]]["decision"]["lane"] == {"id": "inbox"}


def lane_item_boxes(phone, width: int, height: int) -> dict[str, Any]:
    phone.set_viewport_size({"width": width, "height": height})
    phone.goto(f"/#/lanes/rework/{lib('n1')}")
    expect(phone.locator(".lane-view")).to_be_visible()
    picture = wait_for(
        lambda: (box := phone.locator(".lane-view .stage img").bounding_box())
        and box["height"] > 0
        and box,
        what="the picture",
        page=phone,
    )
    # The item screen hides the app header (PHONE-UX-09A-2): the picture's 75% is of the whole viewport.
    choices = [b.bounding_box() for b in hook(phone, "lanes.choices").locator("button").all()]
    return {"below": height, "picture": picture, "choices": choices}


def test_the_lane_item_gives_the_picture_three_quarters_of_the_screen(phone, gateway) -> None:
    """Owner, 2026-11-29: a picture gets at least 75% of the viewport height below the header, and its choices sit in
    one row at the bottom, clear of Undo. At 375 x 812 and 412 x 915."""

    start(phone, gateway)
    for width, height in SIZES:
        found = lane_item_boxes(phone, width, height)
        picture, choices = found["picture"], found["choices"]
        assert picture["height"] >= 0.75 * found["below"], (width, height, found)
        assert len({round(box["y"]) for box in choices}) == 1, "one row of choices"
        assert all(box["y"] >= picture["y"] + picture["height"] - 1 for box in choices), (
            "under the picture, never over it"
        )
        assert all(box["y"] + box["height"] <= height for box in choices), "on screen"

    phone.set_viewport_size(viewport(PHONE))
    phone.goto(f"/#/triage/{RUN}/{lib('n0')}")
    ready(phone)
    swipe(phone, -220, 0)  # a decision held for Undo while the lane item is open
    found = lane_item_boxes(phone, *PHONE)
    undo = phone.locator("#undo")
    expect(undo).to_be_visible()
    box = undo.bounding_box()
    assert all(box["y"] >= choice["y"] + choice["height"] for choice in found["choices"]), (
        "Undo stays in its strip below the choices"
    )
    assert box["y"] + box["height"] <= PHONE[1], "on screen"


REWORK_ACTIONS = (
    "Fix face",
    "Fix hands",
    "Fix both",
    "More like this",
    "Another model",
    "Aspect ratio",
    "Add words",
    "Edit prompt",
)
Z_IMAGE_REFUSED = ("Fix face", "Fix hands", "Fix both", "Aspect ratio", "Add words")


def test_every_rework_picture_opens_the_rework_sheet_and_greys_what_its_model_cannot_do(
    phone, gateway
) -> None:
    """Bug REWORK-ACTIONS (owner, 2026-11-29): a kept picture sent to Rework with no action, or "on the desk",
    offered only Move to…, Mark done and Delete. An SDXL picture has every action; a Z-Image one shows what it cannot
    do disabled, with one line saying why. The picture keeps three quarters of the screen."""

    sdxl, desk, zimage = (
        gateway.publish(name, colour=index) for index, name in enumerate(["s0", "d0", "z0"])
    )
    refused = ["fix_face", "fix_hands", "fix_both", "aspect_ratio", "prompt_tweak"]
    listed = [
        entry(gateway, sdxl),
        entry(gateway, desk, action="desk", reasons=["anatomy"]),
        entry(gateway, zimage, unavailable={"family": "z_image", "actions": refused}),
    ]
    publish_lanes(gateway, {"lanes": [lane("rework", listed)], "not_on_phone": {}})
    publish_lists(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.lanes'))"),
        what="the lanes on the phone",
        page=phone,
    )
    phone.set_viewport_size(viewport(PHONE))
    sheet = phone.locator("#sheet")
    for ref, blocked in ((sdxl, ()), (desk, ()), (zimage, Z_IMAGE_REFUSED)):
        phone.goto("/#/lanes/rework")
        expect(rows(phone, "Waiting")).to_have_count(3)
        expect(phone.locator(".lane-fix")).to_have_count(3)
        phone.goto(f"/#/lanes/rework/{ref['library_id']}")
        choices = hook(phone, "lanes.choices").locator("button")
        expect(choices).to_have_count(3)  # Delete | Move to… | Mark done; Rework ▸ is in the tray
        expect(phone.locator(".lane-view .stage img")).to_be_visible()
        picture = phone.locator(".lane-view .stage img").bounding_box()
        assert picture
        assert picture["height"] >= 0.75 * PHONE[1], picture  # the item screen has no app header
        assert len({round(b.bounding_box()["y"]) for b in choices.all()}) == 1, "one row"
        phone.locator(".lane-view .tray").get_by_role("button", name="Rework ▸").click()
        for name in REWORK_ACTIONS:
            button = sheet.get_by_role("button", name=name, exact=True)
            expect(button).to_be_disabled() if name in blocked else expect(button).to_be_enabled()
        why = sheet.locator(".unavailable-why")
        if blocked:
            expect(why).to_have_text("Greyed: Z-Image can't rework an existing picture yet.")
        else:
            expect(why).to_have_count(0)
        sheet.get_by_role("button", name="Close").click()
    assert requests(gateway, "prepare") == []


def test_the_lane_item_is_the_shared_item_screen(phone, gateway) -> None:
    """PHONE-UX-09A-2: Delete is left of the row; previous, next and Info are on the strip; the stage keeps its 75%."""

    start(phone, gateway)
    phone.goto(f"/#/lanes/rework/{lib('n1')}")
    expect(hook(phone, "lanes.stage")).to_be_visible()
    choices = hook(phone, "lanes.choices").locator("button")
    first, last = choices.first.bounding_box(), choices.last.bounding_box()
    assert first and last and first["x"] < last["x"]
    expect(hook(phone, "lanes.delete")).to_have_count(1)
    for name in ("lanes.previous", "lanes.next", "lanes.close"):
        expect(hook(phone, name)).to_be_visible()
    expect(hook(phone, "lanes.position")).to_contain_text("/")


def test_the_deleted_lane_is_passed_over_until_the_page_has_a_screen_for_it(phone, gateway) -> None:
    """DELETE-OWN-LANE: a PC may send the lane before the page can show it: no row, no move target, no stuck move."""

    refs = start(phone, gateway)
    system = {"label": "Deleted", "media": ["image", "clip"], "actions": [], "upload": "now"}
    lists = {
        **LISTS,
        "lanes": [*LISTS["lanes"], {"id": "deleted", "order": 998, "system": True, **system}],
    }
    publish_lists(gateway, lists)
    lanes = {
        "lanes": [
            lane("rework", [entry(gateway, refs["n1"], action="fix_face", reasons=["face"])]),
            lane("gallery", []),
            lane("inbox", []),
            lane("done", []),
            lane("deleted", [entry(gateway, refs["n0"], reasons=["hands"], note="Six fingers")]),
        ],
        "not_on_phone": {},
    }
    open_rework(phone)
    rows(phone, "Waiting").first.locator(".lane-item-text").click()
    hook(phone, "lanes.delete").click()
    hook(phone, "decide.apply").click()
    release_held(phone)
    wait_for(lambda: len(decisions(gateway.outbox())) == 1, what="the delete", page=phone)
    publish_lanes(gateway, lanes)
    phone.goto("/#/")
    hook(phone, "tabs.lanes").click()  # opening the tab reads the lanes again
    wait_for(
        lambda: "Six fingers" in (phone.evaluate("localStorage.getItem('rg.section.lanes')") or ""),
        what="the lane on the phone",
        page=phone,
    )

    expect(phone.locator(".lane-row[data-lane=rework]")).to_be_visible()
    expect(phone.locator(".lane-row[data-lane=deleted]")).to_have_count(0)
    expect(phone.locator(".lane-unsent")).to_have_count(0)  # the delete is done with
    phone.locator(".lane-row[data-lane=rework]").click()
    rows(phone, "Waiting").first.locator(".lane-item-text").click()
    hook(phone, "lanes.move").click()
    expect(phone.locator("#sheet")).to_contain_text("Gallery")
    expect(phone.locator("#sheet")).not_to_contain_text("Deleted")
