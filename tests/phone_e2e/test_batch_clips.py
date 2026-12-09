"""PHONE-BATCH PB-2 in a real browser: select pictures, Do ▾ > Make clips, the clip sheet for many pictures, the one
summary (the skipped pictures, the time line), Queue, the receipt, a changed summary, a refused request, the PC away
("Queue when the PC is back") and a PC that does not offer it (no entry in Do ▾). The PC is stood in through the real
sync API; every wait is on something the page shows. Never relies on a video playing (hosted Chromium cannot decode
H.264)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, SCHEMA_VERSION, pair, wait_for
from tests.phone_e2e.test_clip_lab import FULL, engine
from tests.phone_e2e.test_recipe_editor import clip, publish_editor
from tests.phone_e2e.test_review_lanes_triage import long_press

QUEUE = ("review", "queue")
REVISION = "cd" * 32
CHANGED = "ef" * 32
SENTENCE_TEXT = "Make clips"


def publish_engines(gateway, *, batch: bool = True) -> None:
    body: dict[str, Any] = {"engines": [engine(FULL, "A14B full picture", recommended=True)]}
    if batch:
        body["batch"] = {"max_items": 50}
    section = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": "engines",
        "revision": hashlib.sha256(json.dumps(body).encode()).hexdigest(),
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put("/sync/v1/catalog-sections/engines", json=section)
    assert response.status_code == 200, response.text


def controls(gateway, step: str) -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record.get("kind") == "control_request"
        and record["control_request"]["control"] == "clip_batch"
        and record["control_request"]["params"]["step"] == step
    ]


def start(phone, gateway, count: int = 4, *, batch: bool = True, present: bool = True):
    """``count`` pictures, the PC's engines, the phone on the run's grid; returns (refs by id, the tiles)."""

    refs = {}
    for index in range(count):
        ref = gateway.publish(f"n{index}", colour=index)
        refs[ref["library_id"]] = ref
    publish_engines(gateway, batch=batch)
    if present:
        gateway.outbox_page()  # the PC has just been there
    pair(phone, gateway, scopes=QUEUE)
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.engines') !== null"),
        what="the engines list on the phone",
        page=phone,
    )
    phone.goto(f"/#/run/{RUN}")
    tiles = phone.locator(".grid .tile")
    expect(tiles).to_have_count(count)
    return refs, tiles


def select(phone, tiles, count: int) -> list[str]:
    """The first ``count`` tiles selected; their library ids in screen order."""

    long_press(phone, tiles.nth(0))
    for index in range(1, count):
        tiles.nth(index).click()
    expect(phone.locator(".select-tools [role=status]")).to_have_text(f"{count} selected")
    return phone.eval_on_selector_all(
        ".grid .tile.selected", "(nodes) => nodes.map((n) => n.dataset.anchor)"
    )


def open_sheet(phone, count: int) -> None:
    phone.get_by_role("button", name="Do ▾").click()
    phone.locator(".do-entry", has_text="Make clips").click()
    expect(phone.get_by_role("heading", name=f"Make {count} clips")).to_be_visible()


def summary(gateway, jobs: int, revision: str = REVISION) -> dict[str, Any]:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "clip_batch",
        "revision": revision,
        "title": f"Make {jobs} clip{'s' if jobs != 1 else ''}",
        "lines": ["A14B full picture · 5.1 s.", "Each picture's own prompt · new seed each."],
        "job_count": jobs,
        "queue_position": "last",
        "warnings": [],
    }


def result(refs: dict[str, Any], ids: list[str], skipped: list[str], **more: Any) -> dict[str, Any]:
    return {
        "clip_batch": {
            "item_count": len(ids),
            "queued_count": len(ids) - len(skipped),
            "skipped": [
                {**refs[library_id], "detail": "prompt_required"} for library_id in skipped
            ],
            **more,
        }
    }


def test_make_clips_for_three_pictures_is_one_summary_one_queue_and_one_receipt(
    phone, gateway
) -> None:
    refs, tiles = start(phone, gateway)
    ids = select(phone, tiles, 3)

    open_sheet(phone, 3)
    expect(phone.get_by_text("Try variants")).to_have_count(0)  # no variants across pictures
    expect(phone.get_by_text("Follow a movement")).to_have_count(0)
    expect(phone.get_by_text("Empty: each picture's own prompt.")).to_be_visible()
    expect(phone.get_by_text("3 clips · one group · runs after queued work")).to_be_visible()
    phone.get_by_role("button", name="2.1 s", exact=True).click()
    phone.get_by_label("Prompt", exact=True).fill("the same words")
    expect(phone.get_by_text("The same prompt for all 3 pictures.")).to_be_visible()
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    [prepared] = wait_for(lambda: controls(gateway, "prepare"), what="the prepare", page=phone)
    assert prepared["control_request"] == {
        "control": "clip_batch",
        "target": {"items": [refs[library_id] for library_id in ids]},
        "params": {
            "step": "prepare",
            "settings": {"duration_seconds": 33 / 16, "prompt": "the same words"},
            "settings_version": 1,
        },
    }
    gateway.acknowledge(
        prepared["record_id"],
        receipt={
            "action_summary": summary(gateway, 2),
            "result": result(refs, ids, ids[:1], estimate_s=4800, queued_ahead=3),
        },
    )
    expect(phone.get_by_role("heading", name="Make 2 clips")).to_be_visible()
    expect(phone.get_by_text("1 picture of 3 skipped.")).to_be_visible()
    expect(
        phone.get_by_text("About 1 h 20 min of GPU time · runs after 3 queued jobs")
    ).to_be_visible()
    expect(phone.get_by_text("This is about 1 h 20 min of GPU time.")).to_be_visible()
    phone.get_by_role("button", name="See which ▸").click()
    expect(phone.get_by_text("This picture has no recorded prompt", exact=False)).to_be_visible()

    phone.get_by_role("button", name="Queue 2", exact=True).click()
    [confirmed] = wait_for(lambda: controls(gateway, "confirm"), what="the confirm", page=phone)
    assert confirmed["control_request"]["target"] == prepared["control_request"]["target"]
    assert confirmed["control_request"]["params"] == {
        "step": "confirm",
        "prepared_record": prepared["record_id"],
        "summary_revision": REVISION,
    }
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={
            "job_ids": ["a" * 32, "b" * 32],
            "action_summary": summary(gateway, 2),
            "result": result(refs, ids, ids[:1]),
        },
    )
    expect(
        phone.get_by_text("2 clips admitted on the PC. They arrive as one group.")
    ).to_be_visible()
    expect(phone.locator(".select-tools")).to_have_count(0)  # queued: the selection ends
    phone.get_by_role("button", name="Open Queue").click()
    expect(phone.locator("#title")).to_have_text("Queue")


def test_a_make_a_clip_recipe_fills_the_batch_sheet_and_is_named_in_the_request(
    phone, gateway
) -> None:
    publish_editor(
        gateway,
        [
            clip(1, "Wave", motion="waves", prompt="a harbour", seed=7),
            clip(2, "Carry on", "continue_clip", prompt="a quay"),
        ],
    )
    refs, tiles = start(phone, gateway)
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.recipes') !== null"),
        what="the recipes on the phone",
        page=phone,
    )
    ids = select(phone, tiles, 3)
    open_sheet(phone, 3)

    phone.get_by_role("button", name="Recipes (2) ▾").click()
    expect(phone.get_by_role("heading", name="Other clip recipes")).to_be_visible()
    expect(phone.get_by_role("button", name="Save as recipe")).to_be_visible()
    phone.locator(".recipe-pick", has_text="Wave").click()
    expect(phone.locator(".recipe-note")).to_contain_text("Filled from “Wave”")
    expect(phone.locator(".recipe-lines li[data-key=seed]")).to_have_text(
        "Seed: 7; the same for all 3 clips"
    )
    expect(phone.get_by_text("The same prompt for all 3 pictures.")).to_be_visible()
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    [prepared] = wait_for(lambda: controls(gateway, "prepare"), what="the prepare", page=phone)
    assert prepared["control_request"] == {
        "control": "clip_batch",
        "target": {"items": [refs[library_id] for library_id in ids]},
        "params": {
            "step": "prepare",
            "settings": {"motion": "waves", "prompt": "a harbour", "seed": 7},
            "settings_version": 1,
            "recipe": {"id": "clip-000000000001", "revision": 3},
        },
    }


def test_with_no_estimate_the_summary_says_so_and_asks_for_no_second_confirmation(
    phone, gateway
) -> None:
    refs, tiles = start(phone, gateway, 2)
    ids = select(phone, tiles, 2)
    open_sheet(phone, 2)
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    [prepared] = wait_for(lambda: controls(gateway, "prepare"), what="the prepare", page=phone)
    assert prepared["control_request"]["params"] == {
        "step": "prepare"
    }  # untouched: nothing but the step
    gateway.acknowledge(
        prepared["record_id"],
        receipt={"action_summary": summary(gateway, 2), "result": result(refs, ids, [])},
    )

    expect(phone.get_by_text("No time estimate yet · runs next in line")).to_be_visible()
    expect(phone.get_by_text("skipped")).to_have_count(0)
    expect(phone.get_by_text("GPU time")).to_have_count(0)


def test_a_summary_that_changed_is_shown_again_and_nothing_is_queued_until_it_is_confirmed(
    phone, gateway
) -> None:
    refs, tiles = start(phone, gateway, 2)
    ids = select(phone, tiles, 2)
    open_sheet(phone, 2)
    phone.get_by_role("button", name="Ask the PC", exact=True).click()
    [prepared] = wait_for(lambda: controls(gateway, "prepare"), what="the prepare", page=phone)
    gateway.acknowledge(
        prepared["record_id"],
        receipt={"action_summary": summary(gateway, 2), "result": result(refs, ids, [])},
    )
    phone.get_by_role("button", name="Queue 2", exact=True).click()
    [confirmed] = wait_for(lambda: controls(gateway, "confirm"), what="the confirm", page=phone)

    gateway.acknowledge(
        confirmed["record_id"],
        outcome="refused",
        reason_code="summary_changed",
        receipt={
            "action_summary": summary(gateway, 1, CHANGED),
            "result": result(refs, ids, ids[1:]),
        },
    )

    expect(phone.get_by_text("The PC's summary changed. Check it again.")).to_be_visible()
    expect(phone.get_by_role("heading", name="Make 1 clip")).to_be_visible()
    expect(phone.get_by_text("1 picture of 2 skipped.")).to_be_visible()
    phone.get_by_role("button", name="Queue 1", exact=True).click()
    [again] = wait_for(
        lambda: [
            c for c in controls(gateway, "confirm") if c["record_id"] != confirmed["record_id"]
        ],
        what="the second confirm",
        page=phone,
    )
    assert again["control_request"]["params"]["summary_revision"] == CHANGED


def test_when_every_picture_is_skipped_nothing_is_queued_and_the_sheet_says_why(
    phone, gateway
) -> None:
    refs, tiles = start(phone, gateway, 2)
    ids = select(phone, tiles, 2)
    open_sheet(phone, 2)
    phone.get_by_role("button", name="Ask the PC", exact=True).click()
    [prepared] = wait_for(lambda: controls(gateway, "prepare"), what="the prepare", page=phone)

    gateway.acknowledge(
        prepared["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={"detail": "prompt_required", "result": result(refs, ids, ids)},
    )

    expect(
        phone.get_by_text("Nothing to make: 2 pictures have no recorded prompt", exact=False)
    ).to_be_visible()
    expect(phone.get_by_role("heading", name="Make 2 clips")).to_be_visible()  # the form, to fix it
    assert controls(gateway, "confirm") == []


def test_with_the_pc_away_the_batch_waits_in_the_outbox_and_the_waiting_list_names_it(
    phone, gateway
) -> None:
    refs, tiles = start(
        phone, gateway, 3, present=False
    )  # the PC never polls: the gateway has not seen it
    ids = select(phone, tiles, 2)
    open_sheet(phone, 2)
    phone.get_by_label("Seed", exact=True).select_option("number")
    phone.get_by_label("Seed number").fill("0")
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    expect(phone.get_by_text("The PC is away.", exact=False)).to_be_visible()
    assert controls(gateway, "prepare") == []
    phone.get_by_role("button", name="Queue when the PC is back").click()
    expect(phone.locator("#toast")).to_have_text("Saved; the PC runs it when it can")
    expect(phone.locator(".select-tools")).to_have_count(0)

    [waiting] = wait_for(lambda: controls(gateway, "queue"), what="the waiting batch", page=phone)
    assert waiting["control_request"] == {
        "control": "clip_batch",
        "target": {"items": [refs[library_id] for library_id in ids]},
        "params": {"step": "queue", "settings": {"seed": 0}, "settings_version": 1},
    }
    gateway.acknowledge(
        waiting["record_id"],
        receipt={
            "job_ids": ["c" * 32],
            "action_summary": summary(gateway, 1),
            "result": result(refs, ids, ids[:1]),
        },
    )
    phone.goto("/#/requests")
    expect(phone.get_by_role("heading", name="Make clips")).to_be_visible()
    expect(phone.get_by_text("The PC queued 1 job, 1 picture skipped")).to_be_visible()


def test_a_pc_that_does_not_offer_batches_has_no_make_clips(phone, gateway) -> None:
    _refs, tiles = start(phone, gateway, 2, batch=False)

    long_press(phone, tiles.nth(0))
    tiles.nth(1).click()

    expect(phone.locator(".selectbar").get_by_role("button")).to_have_text(["Delete ▾", "Keep ▾"])
    expect(phone.get_by_role("button", name="Do ▾")).to_have_count(0)
