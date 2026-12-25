"""PHONE-BATCH PB-3a in a real browser: select pictures, Do ▾ > Fix hands (or face, or both), one settings sheet, N
prepares each with its own record and the batch reference they share, ONE combined summary, N confirms (one refused item
and one changed summary named), the PC away ("Queue for later"), a PC that does not offer batches (no entry in
Do ▾), the counts in a lane (clips and models that cannot are counted out) and Fix all N in a lane through the same
loop. The PC is stood in through the real sync API; every wait is on something the page shows, and nothing relies on a
video playing (hosted Chromium cannot decode H.264)."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, SCHEMA_VERSION, hook, pair, wait_for
from tests.phone_e2e.test_batch_clips import select
from tests.phone_e2e.test_batch_select import lane_sections
from tests.phone_e2e.test_review_lanes_triage import long_press
from tests.phone_e2e.test_review_lanes_view import (
    entry,
    open_rework,
    requests,
    rows,
)
from tests.phone_e2e.test_review_lanes_view import start as lanes_start

QUEUE = ("review", "queue")
REVISION = "cd" * 32
CHANGED = "ef" * 32
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
HANDS = {
    "target": "fix_hands",
    "settings_version": 1,
    "settings": [
        {
            "key": "ad_hands_denoise",
            "label": "Hand denoise",
            "kind": "number",
            "min": 0.05,
            "max": 1.0,
            "step": 0.05,
            "help": "How much the redrawn hands may change.",
        }
    ],
}
CHANGE = {"key": "ad_hands_denoise", "label": "Hand denoise", "from": "0.25", "to": "0.5"}


def publish_settings(gateway, *, batch: bool = True) -> None:
    """The PC's settings section: the Fix hands descriptors, and (for a PC and gateway that take them) the batch."""

    body: dict[str, Any] = {"sets": [HANDS]}
    if batch:
        body["batch"] = {"max_items": 50, "actions": ["fix_both", "fix_face", "fix_hands"]}
    section = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": "settings",
        "revision": hashlib.sha256(json.dumps(body).encode()).hexdigest(),
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put("/sync/v1/catalog-sections/settings", json=section)
    assert response.status_code == 200, response.text


def fixes(gateway, step: str, action: str = "fix_hands") -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] == "action_request"
        and record["action_request"]["action"] == action
        and record["action_request"]["params"]["step"] == step
    ]


def start(phone, gateway, count: int = 4, *, batch: bool = True, present: bool = True):
    """``count`` pictures, the PC's settings, the phone on the run's grid; returns (refs by id, the tiles)."""

    refs = {}
    for index in range(count):
        ref = gateway.publish(f"n{index}", colour=index)
        refs[ref["library_id"]] = ref
    publish_settings(gateway, batch=batch)
    if present:
        gateway.outbox_page()  # the PC has just been there
    pair(phone, gateway, scopes=QUEUE)
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.settings') !== null"),
        what="the settings section on the phone",
        page=phone,
    )
    phone.goto(f"/#/run/{RUN}")
    tiles = phone.locator(".grid .tile")
    expect(tiles).to_have_count(count)
    return refs, tiles


def open_sheet(phone, action: str, count: int) -> None:
    hook(phone, "core.do").click()
    phone.locator(".do-entry", has_text=action).click()
    noun = "picture" if count == 1 else "pictures"
    expect(phone.get_by_role("heading", name=f"{action}: {count} {noun}")).to_be_visible()


def summary(gateway, action: str, revision: str = REVISION, **more: Any) -> dict[str, Any]:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": action,
        "revision": revision,
        "title": "Fix hands",
        "lines": ["ADetailer hand pass on this exact image."],
        "job_count": 1,
        "queue_position": "next",
        "warnings": [],
        **more,
    }


def test_fix_hands_for_three_pictures_is_one_sheet_n_prepares_one_summary_and_n_confirms(
    phone, gateway
) -> None:
    _refs, tiles = start(phone, gateway)
    ids = select(phone, tiles, 3)

    hook(phone, "core.do").click()
    expect(phone.locator(".do-entry", has_text="Fix hands")).to_contain_text("3 of 3")
    phone.locator(".do-entry", has_text="Fix hands").click()
    expect(phone.get_by_role("heading", name="Fix hands: 3 pictures")).to_be_visible()
    expect(phone.get_by_text("The same options for all 3 pictures.", exact=False)).to_be_visible()
    phone.get_by_text("Adjust options", exact=True).click()
    field = phone.get_by_label("Hand denoise", exact=True)
    expect(field).to_have_attribute("placeholder", "As each picture has it")
    field.fill("0.5")
    hook(phone, "flow.check").click()

    prepares = wait_for(
        lambda: len(fixes(gateway, "prepare")) == 3 and fixes(gateway, "prepare"),
        what="3 prepares",
        page=phone,
    )
    by_item = {record["target"]["library_id"]: record for record in prepares}
    assert set(by_item) == set(ids)
    batch_ids = {record["action_request"]["params"]["batch"]["id"] for record in prepares}
    assert len(batch_ids) == 1 and UUID.match(batch_ids.pop())
    for position, library_id in enumerate(ids):
        params = by_item[library_id]["action_request"]["params"]
        assert params["step"] == "prepare"
        assert params["settings"] == {"ad_hands_denoise": 0.5}
        assert (params["batch"]["index"], params["batch"]["count"]) == (position, 3)
    for record in prepares:
        gateway.acknowledge(
            record["record_id"],
            receipt={
                "action_summary": summary(gateway, "fix_hands", changes=[CHANGE]),
                "result": {"fix_hands": {"runs_before": 3}},
            },
        )

    sheet = phone.locator(".sheet")
    expect(sheet.locator(".lane-combined")).to_have_text(
        "3 jobs · Fix hands · runs before 3 queued jobs"
    )
    expect(sheet.locator("h2")).to_have_text(["Fix hands: 3 pictures"])  # one summary, not three
    expect(sheet.get_by_text("Hand denoise 0.25 → 0.5")).to_be_visible()
    hook(sheet, "flow.go").click()

    confirms = wait_for(
        lambda: len(fixes(gateway, "confirm")) == 3 and fixes(gateway, "confirm"),
        what="3 confirms",
        page=phone,
    )
    for record in confirms:
        params = record["action_request"]["params"]
        assert params == {
            "step": "confirm",
            "prepared_record": by_item[record["target"]["library_id"]]["record_id"],
            "summary_revision": REVISION,
        }
    changed = next(r for r in confirms if r["target"]["library_id"] == ids[2])
    for record in confirms:
        if record is changed:
            continue
        gateway.acknowledge(
            record["record_id"],
            receipt={
                "job_ids": ["a" * 32],
                "action_summary": summary(gateway, "fix_hands"),
            },
        )
    gateway.acknowledge(
        changed["record_id"],
        outcome="refused",
        reason_code="summary_changed",
        receipt={"action_summary": summary(gateway, "fix_hands", CHANGED)},
    )

    expect(phone.get_by_role("heading", name="Fix hands: 2 queued")).to_be_visible()
    expect(phone.get_by_text("2 jobs admitted on the PC.", exact=False)).to_be_visible()
    expect(
        phone.get_by_text("The PC's summary changed for 1 item, so it was not queued:")
    ).to_be_visible()
    expect(phone.locator(".select-tools")).to_have_count(0)  # queued: the selection ends
    named = phone.locator(".sheet .lane-item", has=phone.get_by_role("button", name="Check ▸"))
    expect(named).to_contain_text("Fix hands")


def test_one_picture_the_pc_cannot_fix_is_named_with_its_reason_and_the_others_go_on(
    phone, gateway
) -> None:
    _refs, tiles = start(phone, gateway, 3)
    ids = select(phone, tiles, 3)
    open_sheet(phone, "Fix hands", 3)
    hook(phone, "flow.check").click()

    prepares = wait_for(
        lambda: len(fixes(gateway, "prepare")) == 3 and fixes(gateway, "prepare"),
        what="3 prepares",
        page=phone,
    )
    for record in prepares:
        assert (
            "settings" not in record["action_request"]["params"]
        )  # untouched: nothing but the step
        if record["target"]["library_id"] == ids[1]:
            gateway.acknowledge(
                record["record_id"],
                outcome="refused",
                reason_code="action_unavailable",
                receipt={"detail": "model_family_refused"},
            )
        else:
            gateway.acknowledge(
                record["record_id"], receipt={"action_summary": summary(gateway, "fix_hands")}
            )

    sheet = phone.locator(".sheet")
    expect(sheet.get_by_role("heading", name="Fix hands: 2 pictures")).to_be_visible()
    expect(sheet.locator(".lane-combined")).to_have_text("2 jobs · Fix hands · runs next")
    expect(sheet.get_by_text("1 item cannot be fixed now:")).to_be_visible()
    expect(sheet.get_by_text("the checkpoint cannot run this fix", exact=False)).to_be_visible()
    hook(sheet, "flow.go").click()
    wait_for(lambda: len(fixes(gateway, "confirm")) == 2, what="2 confirms", page=phone)
    assert {r["target"]["library_id"] for r in fixes(gateway, "confirm")} == {ids[0], ids[2]}


def test_with_the_pc_away_the_batch_waits_in_the_outbox_as_one_queue_step_each(
    phone, gateway
) -> None:
    _refs, tiles = start(
        phone, gateway, 3, present=False
    )  # the PC never polls: it has not been seen
    ids = select(phone, tiles, 2)
    open_sheet(phone, "Fix hands", 2)
    hook(phone, "flow.check").click()

    expect(phone.get_by_text("The PC is away.", exact=False)).to_be_visible()
    assert fixes(gateway, "prepare") == []
    hook(phone, "flow.later").click()
    expect(phone.locator("#toast")).to_have_text("Saved 2 fixes; the PC runs them when it can")
    expect(phone.locator(".select-tools")).to_have_count(0)

    waiting = wait_for(
        lambda: len(fixes(gateway, "queue")) == 2 and fixes(gateway, "queue"),
        what="the waiting fixes",
        page=phone,
    )
    batches = {r["target"]["library_id"]: r["action_request"]["params"]["batch"] for r in waiting}
    assert {batch["id"] for batch in batches.values()} == {batches[ids[0]]["id"]}
    assert [(batches[i]["index"], batches[i]["count"]) for i in ids] == [(0, 2), (1, 2)]
    assert all(
        r["action_request"]["params"]
        == {"step": "queue", "batch": batches[r["target"]["library_id"]]}
        for r in waiting
    )


def test_a_pc_that_does_not_offer_batches_has_no_fix_entries(phone, gateway) -> None:
    _refs, tiles = start(phone, gateway, 2, batch=False)

    long_press(phone, tiles.nth(0))
    tiles.nth(1).click()

    expect(phone.locator(".selectbar").get_by_role("button")).to_have_text(["Delete ▾", "Keep ▾"])
    expect(hook(phone, "core.do")).to_have_count(0)


def test_do_in_a_lane_counts_out_clips_and_models_that_cannot(phone, gateway) -> None:
    refs = [gateway.publish(f"n{index}", colour=index) for index in range(3)]
    publish_settings(gateway)
    gateway.outbox_page()
    listed = [
        entry(gateway, refs[0], action="fix_hands", reasons=["hands"]),
        entry(
            gateway,
            refs[1],
            action="fix_hands",
            reasons=["hands"],
            unavailable={"family": "z_image", "actions": ["fix_hands"]},
        ),
        entry(gateway, refs[2], media="clip"),
    ]
    lane_sections(phone, gateway, [listed], waiting=3, count=3)
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.settings') !== null"),
        what="the settings section on the phone",
        page=phone,
    )
    expect(rows(phone, "Waiting")).to_have_count(3)

    long_press(phone, rows(phone, "Waiting").first)
    phone.get_by_role("button", name="Select all", exact=True).click()
    hook(phone, "core.do").click()

    hands = phone.locator(".do-entry", has_text="Fix hands")
    expect(hands).to_contain_text("1 of 3")
    expect(hands).to_contain_text("1 is a clip")
    expect(hands).to_contain_text("1 model can't")
    hands.click()
    expect(phone.get_by_role("heading", name="Fix hands: 1 picture")).to_be_visible()


def test_fix_all_sends_its_pictures_to_the_same_loop_as_one_batch(phone, gateway) -> None:
    publish_settings(gateway)
    gateway.outbox_page()
    refs = lanes_start(phone, gateway)
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.settings') !== null"),
        what="the settings section on the phone",
        page=phone,
    )
    open_rework(phone)
    phone.get_by_role("button", name="Fix all 2 ▸").click()

    prepares = wait_for(
        lambda: len(requests(gateway, "prepare")) == 2 and requests(gateway, "prepare"),
        what="2 prepares",
    )
    batches = [r["action_request"]["params"]["batch"] for r in prepares]
    assert len({batch["id"] for batch in batches}) == 1
    assert sorted(batch["index"] for batch in batches) == [0, 1]
    assert {batch["count"] for batch in batches} == {2}
    assert {r["target"]["library_id"] for r in prepares} == {
        refs["n0"]["library_id"],
        refs["n1"]["library_id"],
    }
    # Each is still its own decided fix.
    assert {r["action_request"]["action"] for r in prepares} == {"fix_hands", "fix_face"}


def to_summary(phone, gateway, count: int) -> None:
    """``count`` pictures selected and checked: the combined summary is on screen."""

    _refs, tiles = start(phone, gateway, count)
    select(phone, tiles, count)
    open_sheet(phone, "Fix hands", count)
    hook(phone, "flow.check").click()
    prepares = wait_for(
        lambda: len(fixes(gateway, "prepare")) == count and fixes(gateway, "prepare"),
        what="the prepares",
        page=phone,
    )
    for record in prepares:
        gateway.acknowledge(
            record["record_id"], receipt={"action_summary": summary(gateway, "fix_hands")}
        )
    expect(hook(phone, "flow.go")).to_be_enabled()


def to_confirms(phone, gateway, count: int) -> list[dict[str, Any]]:
    """As ``to_summary``, then sent with Queue; returns the confirms, not yet answered."""

    to_summary(phone, gateway, count)
    hook(phone, "flow.go").click()
    return wait_for(
        lambda: len(fixes(gateway, "confirm")) == count and fixes(gateway, "confirm"),
        what="the confirms",
        page=phone,
    )


def refuse(gateway, record: dict[str, Any]) -> None:
    gateway.acknowledge(
        record["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={"detail": "model_family_refused"},
    )


def test_a_batch_of_which_nothing_was_queued_keeps_its_selection(phone, gateway) -> None:
    for record in to_confirms(phone, gateway, 2):
        refuse(gateway, record)

    expect(phone.locator(".sheet h2")).to_have_text("Fix hands: 0 queued")
    expect(phone.locator(".sheet .lane-item")).to_have_count(2)
    expect(phone.locator(".select-tools")).to_have_count(1)  # nothing was queued: still selected
    expect(hook(phone, "core.selected-count")).to_contain_text("2")


def test_a_queuing_sheet_that_is_closed_still_says_what_was_not_queued(phone, gateway) -> None:
    first, second = to_confirms(phone, gateway, 2)
    phone.keyboard.press("Escape")
    expect(phone.locator("#sheet")).to_have_count(0)

    gateway.acknowledge(
        first["record_id"],
        receipt={"job_ids": ["a" * 32], "action_summary": summary(gateway, "fix_hands")},
    )
    refuse(gateway, second)

    expect(phone.locator("#toast")).to_have_text("Fix hands: 1 queued, 1 not")
    # The sheet was closed before the answers came: what is on screen by then is left as it is.
    expect(phone.locator(".select-tools")).to_have_count(1)


def test_a_confirm_whose_answer_is_lost_is_saved_and_sent_again(phone, gateway) -> None:
    to_summary(phone, gateway, 1)
    phone.route(
        "**/api/actions",
        lambda route: route.abort() if route.request.method == "POST" else route.continue_(),
    )
    hook(phone, "flow.go").click()

    expect(hook(phone, "flow.saved-again")).to_be_visible(timeout=15000)
    expect(phone.locator(".sheet .lane-item")).to_have_count(1)
    expect(phone.locator(".select-tools")).to_have_count(0)  # saved: not to be asked twice
    phone.unroute("**/api/actions")
    wait_for(
        lambda: len(fixes(gateway, "confirm")) == 1, what="the confirm, sent again", page=phone
    )
