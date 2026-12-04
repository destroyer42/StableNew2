"""PHONE-BATCH PB-3b in a real browser: select pictures, Do ▾ > Tweak prompt, one sheet of word edits, N prepares each
with the edits and the batch reference they share, a summary with one row for each picture (the words it gains and loses,
its full prompt, its notes), unticking a row, Queue sends one confirm for each row left ticked, a picture the edit does
nothing to is named with its reason, the PC away ("Queue when the PC is back"), and a PC that does not offer it (no
entry in Do ▾). The PC is stood in through the real sync API; every wait is on something the page shows, and nothing
relies on a video playing (hosted Chromium cannot decode H.264)."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, SCHEMA_VERSION, pair, wait_for
from tests.phone_e2e.test_batch_clips import select

QUEUE = ("review", "queue")
REVISION = "cd" * 32
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
FIXES = ["fix_both", "fix_face", "fix_hands"]


def publish_settings(gateway, *, tweak: bool = True) -> None:
    """The PC's settings section: the batch member, with Tweak prompt in it for a PC and gateway that take it."""

    body: dict[str, Any] = {
        "sets": [],
        "batch": {"max_items": 50, "actions": [*FIXES, *(["prompt_edit"] if tweak else [])]},
    }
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


def tweaks(gateway, step: str) -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] == "action_request"
        and record["action_request"]["action"] == "prompt_edit"
        and record["action_request"]["params"]["step"] == step
    ]


def start(phone, gateway, count: int = 3, *, tweak: bool = True, present: bool = True):
    for index in range(count):
        gateway.publish(f"n{index}", colour=index)
    publish_settings(gateway, tweak=tweak)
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
    return tiles


def open_sheet(phone, count: int) -> None:
    phone.get_by_role("button", name="Do ▾").click()
    phone.locator(".do-entry", has_text="Tweak prompt").click()
    noun = "picture" if count == 1 else "pictures"
    expect(phone.get_by_role("heading", name=f"Tweak prompt: {count} {noun}")).to_be_visible()


def type_edits(phone) -> None:
    phone.locator("[data-edit=replace_from]").fill("blurry")
    phone.locator("[data-edit=replace_to]").fill("sharp")
    phone.locator("[data-edit=add]").fill("sharp eyes")


def summary(
    gateway, changes: list[dict[str, str]], title: str = "Regenerate with your prompt"
) -> dict[str, Any]:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "prompt_edit",
        "revision": REVISION,
        "title": title,
        "lines": ["A new picture from this picture's recipe: same checkpoint and settings."],
        "job_count": 1,
        "queue_position": "last",
        "warnings": [],
        "changes": changes,
    }


def editor(mode: str, positive: str, preview: str) -> dict[str, Any]:
    """What the PC sends beside the summary: the descriptors, the prompt as recorded and what the edit makes of it."""

    return {
        "action": "prompt_edit",
        "settings_version": 1,
        "settings": [
            {
                "key": "mode",
                "label": "How",
                "kind": "choice",
                "default": mode,
                "choices": [
                    {"id": "regenerate", "label": "Regenerate"},
                    {"id": "rework", "label": "Rework this picture"},
                ],
            },
            {
                "key": "positive",
                "label": "Prompt",
                "kind": "text",
                "max_length": 4000,
                "value": positive,
                "preview": preview,
            },
            {
                "key": "negative",
                "label": "Negative prompt",
                "kind": "text",
                "max_length": 2000,
                "value": "lowres",
                "preview": "lowres",
            },
        ],
    }


def prepared(
    gateway,
    record,
    *,
    mode: str,
    words: list[dict[str, str]],
    positive: str,
    preview: str,
    notes=(),
) -> None:
    gateway.acknowledge(
        record["record_id"],
        receipt={
            "action_summary": summary(gateway, words),
            "settings": editor(mode, positive, preview),
            "result": {"prompt_edit": {"notes": list(notes)}},
        },
    )


def test_tweak_prompt_for_three_pictures_is_one_sheet_n_prepares_a_row_each_and_a_confirm_for_each_ticked_row(
    phone, gateway
) -> None:
    tiles = start(phone, gateway)
    ids = select(phone, tiles, 3)

    phone.get_by_role("button", name="Do ▾").click()
    expect(phone.locator(".do-entry", has_text="Tweak prompt")).to_contain_text("3 of 3")
    phone.locator(".do-entry", has_text="Tweak prompt").click()
    expect(phone.get_by_role("heading", name="Tweak prompt: 3 pictures")).to_be_visible()
    # The sheet says what the PC does with the words, and Ask the PC needs one.
    expect(
        phone.get_by_text("applies these words to each picture's own prompt", exact=False)
    ).to_be_visible()
    phone.get_by_role("button", name="Ask the PC", exact=True).click()
    expect(phone.get_by_text("Type at least one change.")).to_be_visible()
    phone.locator("[data-edit=replace_to]").fill("sharp")
    phone.get_by_role("button", name="Ask the PC", exact=True).click()
    expect(phone.get_by_text("Replace needs the words to find.")).to_be_visible()
    type_edits(phone)
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    asked = wait_for(
        lambda: len(tweaks(gateway, "prepare")) == 3 and tweaks(gateway, "prepare"),
        what="3 prepares",
        page=phone,
    )
    by_item = {record["target"]["library_id"]: record for record in asked}
    assert set(by_item) == set(ids)
    batches = {record["action_request"]["params"]["batch"]["id"] for record in asked}
    assert len(batches) == 1 and UUID.match(batches.pop())
    for position, library_id in enumerate(ids):
        params = by_item[library_id]["action_request"]["params"]
        assert params["settings"] == {
            "replace_from": "blurry",
            "replace_to": "sharp",
            "add": "sharp eyes",
        }
        assert (params["batch"]["index"], params["batch"]["count"]) == (position, 3)
    words = [{"key": "positive", "label": "Prompt", "from": "", "to": "sharp eyes"}]
    removed = {"key": "positive_removed", "label": "Prompt", "from": "blurry", "to": "removed"}
    prepared(
        gateway,
        by_item[ids[0]],
        mode="regenerate",
        words=[*words, removed],
        positive="a fox, blurry",
        preview="a fox, sharp eyes",
    )
    prepared(
        gateway,
        by_item[ids[1]],
        mode="regenerate",
        words=words,
        positive="an owl",
        preview="an owl, sharp eyes",
        notes=['"blurry" not found'],
    )
    prepared(
        gateway,
        by_item[ids[2]],
        mode="rework",
        words=words,
        positive="a deer",
        preview="a deer, sharp eyes",
    )

    sheet = phone.locator(".sheet")
    expect(sheet.get_by_role("heading", name="Tweak 3 prompts")).to_be_visible()
    expect(sheet.locator(".lane-combined")).to_have_text("2 new pictures, same seed · 1 rework")
    rows = sheet.locator(".tweak-row")
    expect(rows).to_have_count(3)
    expect(rows.nth(0).locator(".tweak-words")).to_have_text("+ sharp eyes  − blurry")
    expect(rows.nth(1).locator(".tweak-notes")).to_contain_text('"blurry" not found')
    # The full prompt of a row, as the PC made it from that picture's own.
    expect(rows.nth(1).get_by_text("an owl, sharp eyes")).to_be_hidden()
    rows.nth(1).get_by_role("button", name="▸ full prompt").click()
    expect(rows.nth(1).get_by_text("an owl, sharp eyes")).to_be_visible()
    # Unticking a row leaves it out.
    expect(sheet.get_by_role("button", name="Queue 3", exact=True)).to_be_enabled()
    rows.nth(2).get_by_role("checkbox").uncheck()
    sheet.get_by_role("button", name="Queue 2", exact=True).click()

    confirms = wait_for(
        lambda: len(tweaks(gateway, "confirm")) == 2 and tweaks(gateway, "confirm"),
        what="2 confirms",
        page=phone,
    )
    assert {record["target"]["library_id"] for record in confirms} == {ids[0], ids[1]}
    for record in confirms:
        assert record["action_request"]["params"] == {
            "step": "confirm",
            "prepared_record": by_item[record["target"]["library_id"]]["record_id"],
            "summary_revision": REVISION,
        }
        gateway.acknowledge(
            record["record_id"],
            receipt={"job_ids": ["a" * 32], "action_summary": summary(gateway, words)},
        )

    expect(phone.get_by_role("heading", name="Tweak prompt: 2 queued")).to_be_visible()
    expect(phone.get_by_text("2 jobs admitted on the PC.", exact=False)).to_be_visible()
    expect(phone.get_by_text("Tweaked prompts · 3 pictures", exact=False)).to_be_visible()
    expect(phone.locator(".select-tools")).to_have_count(0)  # queued: the selection ends


def test_a_picture_the_edit_does_nothing_to_is_named_with_its_reason_and_the_others_go_on(
    phone, gateway
) -> None:
    tiles = start(phone, gateway)
    ids = select(phone, tiles, 3)
    open_sheet(phone, 3)
    type_edits(phone)
    phone.locator("select[data-edit=mode]").select_option("rework")
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    asked = wait_for(
        lambda: len(tweaks(gateway, "prepare")) == 3 and tweaks(gateway, "prepare"),
        what="3 prepares",
        page=phone,
    )
    for record in asked:
        assert (
            record["action_request"]["params"]["settings"]["mode"] == "rework"
        )  # a chosen mode applies to all
        if record["target"]["library_id"] == ids[0]:
            gateway.acknowledge(
                record["record_id"],
                outcome="refused",
                reason_code="action_unavailable",
                receipt={"detail": "no_change"},
            )
        elif record["target"]["library_id"] == ids[1]:
            gateway.acknowledge(
                record["record_id"],
                outcome="refused",
                reason_code="action_unavailable",
                receipt={"detail": "recipe_not_variable"},
            )
        else:
            prepared(
                gateway,
                record,
                mode="rework",
                words=[{"key": "positive", "label": "Prompt", "from": "", "to": "sharp eyes"}],
                positive="a deer",
                preview="a deer, sharp eyes",
            )

    sheet = phone.locator(".sheet")
    expect(sheet.get_by_role("heading", name="Tweak 1 prompt")).to_be_visible()
    expect(sheet.locator(".lane-combined")).to_have_text("1 rework")
    expect(sheet.get_by_text("2 pictures cannot be tweaked:")).to_be_visible()
    expect(
        sheet.get_by_text("No change: the words are already there, or were not found.")
    ).to_be_visible()
    expect(sheet.get_by_text("Not possible: it cannot be regenerated", exact=False)).to_be_visible()
    # Edit words returns to the sheet with what was typed.
    sheet.get_by_role("button", name="Edit words").click()
    expect(phone.locator("[data-edit=replace_from]")).to_have_value("blurry")
    expect(phone.locator("[data-edit=add]")).to_have_value("sharp eyes")


def test_with_the_pc_away_the_batch_waits_in_the_outbox_as_one_queue_step_each(
    phone, gateway
) -> None:
    tiles = start(phone, gateway, 3, present=False)  # the PC never polls: it has not been seen
    ids = select(phone, tiles, 2)
    open_sheet(phone, 2)
    type_edits(phone)
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    expect(phone.get_by_text("The PC is away.", exact=False)).to_be_visible()
    assert tweaks(gateway, "prepare") == []
    phone.get_by_role("button", name="Queue when the PC is back").click()
    expect(phone.locator("#toast")).to_have_text("Saved 2 tweaks; the PC runs them when it can")
    expect(phone.locator(".select-tools")).to_have_count(0)

    waiting = wait_for(
        lambda: len(tweaks(gateway, "queue")) == 2 and tweaks(gateway, "queue"),
        what="the waiting tweaks",
        page=phone,
    )
    batches = {r["target"]["library_id"]: r["action_request"]["params"]["batch"] for r in waiting}
    assert {batch["id"] for batch in batches.values()} == {batches[ids[0]]["id"]}
    assert [(batches[i]["index"], batches[i]["count"]) for i in ids] == [(0, 2), (1, 2)]
    assert all(
        r["action_request"]["params"]["settings"]
        == {"replace_from": "blurry", "replace_to": "sharp", "add": "sharp eyes"}
        for r in waiting
    )


def test_a_pc_that_does_not_offer_tweak_prompt_has_no_entry_for_it(phone, gateway) -> None:
    tiles = start(phone, gateway, 2, tweak=False)
    select(phone, tiles, 2)

    phone.get_by_role("button", name="Do ▾").click()

    expect(
        phone.locator(".do-entry", has_text="Fix hands")
    ).to_be_visible()  # the fixes of PB-3a stay
    expect(phone.locator(".do-entry", has_text="Tweak prompt")).to_have_count(0)
