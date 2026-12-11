"""BATCH-CONTINUE in a real browser: select clips, Do ▾ > Continue or Again with changes, one sheet with the single
clip's fields, N prepares each with the sheet's words and the batch reference they share, one summary, N confirms and a
receipt with Open Queue. A mixed selection counts each kind, a selection of clips hides the picture-only actions, a
clip the PC refuses is named with its reason, and a PC that does not offer it (no entry in settings.batch.actions)
shows no clip actions. The PC is stood in through the real sync API; nothing relies on a video playing."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, SCHEMA_VERSION, pair, png, sha, wait_for
from tests.phone_e2e.test_batch_clips import select
from tests.phone_e2e.test_clip_helpers import publish_engines as publish_engines_with_helpers
from tests.phone_e2e.test_clip_lab import FULL, publish_engines
from tests.phone_e2e.test_recipe_editor import publish_editor

QUEUE = ("review", "queue")
REVISION = "cd" * 32
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
FIXES = ["fix_both", "fix_face", "fix_hands"]
CLIP_ACTIONS = ["continue_clip", "rerun_clip"]


def publish_video(gateway, number: int, info: dict[str, Any] | None = None) -> None:
    """One clip. Its bytes are not a playable video: the journeys are about the actions."""

    blobs = {
        "thumb_320": png(32, 48, (60 + number * 30, 90, 200)),
        "mobile_video": f"mobile-{number}".encode() * 16,
        "original": f"original-{number}".encode() * 16,
    }
    types = {"thumb_320": "image/png", "mobile_video": "video/mp4", "original": "video/mp4"}
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "type": "item_manifest",
        "item": {"library_id": f"lib-clip{number}___", "sha256": sha(blobs["original"])},
        "kind": "video",
        "duration_s": 5.0,
        "run_id": RUN,
        "created_at": gateway.clock.stamp(),
        "media": {
            variant: {"sha256": sha(data), "bytes": len(data), "content_type": types[variant]}
            for variant, data in blobs.items()
        },
        "display": {"model": "wan", "prompt_excerpt": "a lighthouse", "seed": 7},
        "source": "pipeline",
    }
    if info is not None:
        manifest["info"] = info
    response = gateway.sync.post("/sync/v1/items", json=manifest)
    assert response.status_code == 200, response.text
    by_digest = {sha(data): data for data in blobs.values()}
    for digest in response.json()["missing"]:
        uploaded = gateway.sync.put(f"/sync/v1/media/{digest}", content=by_digest[digest])
        assert uploaded.status_code in (200, 201), uploaded.text


def publish_settings(gateway, actions: list[str]) -> None:
    body: dict[str, Any] = {"sets": [], "batch": {"max_items": 50, "actions": actions}}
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


def start(
    phone, gateway, *, clips: int = 2, pictures: int = 0, actions=None, infos=None, helpers=False
):
    for index in range(pictures):
        gateway.publish(f"n{index}", colour=index)
    for number in range(clips):
        publish_video(gateway, number, infos[number] if infos else None)
    publish_settings(gateway, actions if actions is not None else [*FIXES, *CLIP_ACTIONS])
    (publish_engines_with_helpers if helpers else publish_engines)(gateway)
    if helpers:
        publish_editor(gateway, [])  # Continue offers helpers only where recipes are editable
    gateway.outbox_page()  # the PC has just been there
    pair(phone, gateway, scopes=QUEUE)
    for name in ("settings", "engines", *(("recipes",) if helpers else ())):
        wait_for(
            lambda name=name: phone.evaluate(f"localStorage.getItem('rg.section.{name}') !== null"),
            what=f"the {name} section on the phone",
            page=phone,
        )
    phone.goto(f"/#/run/{RUN}")
    tiles = phone.locator(".grid .tile")
    expect(tiles).to_have_count(clips + pictures)
    return tiles


def requests(gateway, action: str, step: str) -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] == "action_request"
        and record["action_request"]["action"] == action
        and record["action_request"]["params"]["step"] == step
    ]


def summary(gateway, action: str, title: str) -> dict[str, Any]:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": action,
        "revision": REVISION,
        "title": title,
        "lines": ["One take"],
        "job_count": 1,
        "queue_position": "last",
        "warnings": [],
    }


def do_entry(phone, label: str):
    return phone.locator(".do-entry", has_text=label)


def test_do_on_two_clips_offers_continue_and_again_and_hides_what_is_for_pictures(
    phone, gateway
) -> None:
    tiles = start(phone, gateway)
    select(phone, tiles, 2)

    phone.get_by_role("button", name="Do ▾").click()
    expect(do_entry(phone, "Continue")).to_contain_text("2 of 2")
    expect(do_entry(phone, "Again with changes")).to_contain_text("2 of 2")
    # Hidden, not greyed: nothing here is for a picture.
    for picture_only in ("Make clips", "Fix face", "Fix hands", "Fix both", "Tweak prompt"):
        expect(do_entry(phone, picture_only)).to_have_count(0)


def test_a_mixed_selection_counts_each_kind_and_a_pc_without_it_shows_no_clip_actions(
    phone, gateway
) -> None:
    tiles = start(phone, gateway, clips=2, pictures=3)
    select(phone, tiles, 5)

    phone.get_by_role("button", name="Do ▾").click()
    expect(do_entry(phone, "Continue")).to_contain_text("2 of 5")
    expect(do_entry(phone, "Continue")).to_contain_text("3 are pictures")
    expect(do_entry(phone, "Fix face")).to_contain_text("3 of 5")
    expect(do_entry(phone, "Fix face")).to_contain_text("2 are clips")


def test_an_older_pc_shows_no_clip_actions(phone, gateway) -> None:
    tiles = start(phone, gateway, clips=2, pictures=1, actions=FIXES)
    select(phone, tiles, 3)

    phone.get_by_role("button", name="Do ▾").click()
    expect(do_entry(phone, "Fix face")).to_contain_text("1 of 3")
    expect(do_entry(phone, "Continue")).to_have_count(0)
    expect(do_entry(phone, "Again with changes")).to_have_count(0)


def test_continue_for_two_clips_is_one_sheet_n_prepares_one_summary_and_a_receipt_with_open_queue(
    phone, gateway
) -> None:
    tiles = start(phone, gateway)
    ids = select(phone, tiles, 2)

    phone.get_by_role("button", name="Do ▾").click()
    do_entry(phone, "Continue").click()
    expect(phone.get_by_role("heading", name="Continue 2 clips")).to_be_visible()
    phone.get_by_label("Motion").fill("slowly raises one hand")
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    asked = wait_for(
        lambda: len(requests(gateway, "continue_clip", "prepare")) == 2
        and requests(gateway, "continue_clip", "prepare"),
        what="2 prepares",
        page=phone,
    )
    assert {record["target"]["library_id"] for record in asked} == set(ids)
    batches = {record["action_request"]["params"]["batch"]["id"] for record in asked}
    assert len(batches) == 1 and UUID.match(batches.pop())
    for record in asked:
        params = record["action_request"]["params"]
        assert params["settings"] == {"motion": "slowly raises one hand"}
        assert params["settings_version"] == 1
        assert params["batch"]["count"] == 2
    assert sorted(r["action_request"]["params"]["batch"]["index"] for r in asked) == [0, 1]
    for record in asked:
        gateway.acknowledge(
            record["record_id"],
            receipt={"action_summary": summary(gateway, "continue_clip", "Continue the clip")},
        )

    sheet = phone.locator(".sheet")
    expect(sheet.get_by_role("heading", name="Continue: 2 clips")).to_be_visible()
    expect(sheet.locator(".lane-combined")).to_contain_text("2 jobs")
    sheet.get_by_role("button", name="Queue 2", exact=True).click()

    confirms = wait_for(
        lambda: len(requests(gateway, "continue_clip", "confirm")) == 2
        and requests(gateway, "continue_clip", "confirm"),
        what="2 confirms",
        page=phone,
    )
    by_item = {record["target"]["library_id"]: record for record in asked}
    for record in confirms:
        assert record["action_request"]["params"] == {
            "step": "confirm",
            "prepared_record": by_item[record["target"]["library_id"]]["record_id"],
            "summary_revision": REVISION,
        }
        gateway.acknowledge(
            record["record_id"],
            receipt={
                "job_ids": ["a" * 32],
                "action_summary": summary(gateway, "continue_clip", "Continue the clip"),
            },
        )

    expect(phone.get_by_role("heading", name="Continue: 2 queued")).to_be_visible()
    expect(phone.get_by_text("2 jobs admitted on the PC.", exact=False)).to_be_visible()
    expect(phone.get_by_role("button", name="Open Queue")).to_be_visible()
    # A continuation joins no batch and is not a fix: neither of these is offered.
    expect(phone.get_by_role("button", name="Cancel waiting jobs")).to_have_count(0)
    expect(phone.get_by_role("button", name="Check ▸")).to_have_count(0)
    phone.get_by_role("button", name="Open Queue").click()
    expect(phone).to_have_url(re.compile(r"#/queue$"))


def test_a_clip_the_pc_cannot_continue_is_named_with_its_reason_and_the_other_goes_on(
    phone, gateway
) -> None:
    tiles = start(phone, gateway)
    ids = select(phone, tiles, 2)

    phone.get_by_role("button", name="Do ▾").click()
    do_entry(phone, "Continue").click()
    phone.get_by_role(
        "button", name="Ask the PC", exact=True
    ).click()  # nothing typed: each clip's own
    asked = wait_for(
        lambda: len(requests(gateway, "continue_clip", "prepare")) == 2
        and requests(gateway, "continue_clip", "prepare"),
        what="2 prepares",
        page=phone,
    )
    for record in asked:
        assert "settings" not in record["action_request"]["params"]
        if record["target"]["library_id"] == ids[0]:
            gateway.acknowledge(
                record["record_id"],
                outcome="refused",
                reason_code="action_unavailable",
                receipt={"detail": "prompt_required"},
            )
        else:
            gateway.acknowledge(
                record["record_id"],
                receipt={"action_summary": summary(gateway, "continue_clip", "Continue the clip")},
            )

    sheet = phone.locator(".sheet")
    expect(sheet.get_by_role("heading", name="Continue: 1 clip")).to_be_visible()
    expect(sheet.get_by_text("1 item cannot be done now:")).to_be_visible()
    expect(sheet.get_by_text("has no prompt of its own", exact=False)).to_be_visible()
    # Back returns to the sheet, as the single clip's does.
    sheet.get_by_role("button", name="Back").click()
    expect(phone.get_by_role("heading", name="Continue 2 clips")).to_be_visible()


def test_again_with_changes_for_two_clips_is_one_sheet_with_the_batch_reference(
    phone, gateway
) -> None:
    tiles = start(phone, gateway)
    ids = select(phone, tiles, 2)

    phone.get_by_role("button", name="Do ▾").click()
    do_entry(phone, "Again with changes").click()
    expect(phone.get_by_role("heading", name="Again with changes: 2 clips")).to_be_visible()
    phone.get_by_role("textbox", name="Motion words").fill("waves harder")
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    asked = wait_for(
        lambda: len(requests(gateway, "rerun_clip", "prepare")) == 2
        and requests(gateway, "rerun_clip", "prepare"),
        what="2 prepares",
        page=phone,
    )
    assert {record["target"]["library_id"] for record in asked} == set(ids)
    for record in asked:
        params = record["action_request"]["params"]
        assert params["settings"]["motion"] == "waves harder"
        assert params["batch"]["count"] == 2
        gateway.acknowledge(
            record["record_id"],
            receipt={"action_summary": summary(gateway, "rerun_clip", "Again with changes")},
        )
    sheet = phone.locator(".sheet")
    expect(sheet.get_by_role("heading", name="Again with changes: 2 clips")).to_be_visible()
    sheet.get_by_role("button", name="Queue 2", exact=True).click()
    wait_for(
        lambda: len(requests(gateway, "rerun_clip", "confirm")) == 2,
        what="2 confirms",
        page=phone,
    )


# -- BATCH-HELPERS: the helper picker on the batch sheets -----------------------------------------------------------------

NON_HELPER = {"model_name": "ltx25_distilled_i2v_v1 1.0.0"}


def open_batch_sheet(phone, gateway, entry: str, *, infos=None) -> None:
    tiles = start(phone, gateway, helpers=True, infos=infos)
    select(phone, tiles, 2)
    phone.get_by_role("button", name="Do ▾").click()
    do_entry(phone, entry).click()


def prepares(phone, gateway, action: str) -> list[dict[str, Any]]:
    phone.get_by_role("button", name="Ask the PC", exact=True).click()
    return wait_for(
        lambda: len(requests(gateway, action, "prepare")) == 2
        and requests(gateway, action, "prepare"),
        what="2 prepares",
        page=phone,
    )


def test_continue_for_takes_that_name_no_engine_offers_helpers_and_sends_the_choice_for_each_clip(
    phone, gateway
) -> None:
    """A finished Storyboard take from an older PC publishes no engine and no helpers: the picker still shows."""

    open_batch_sheet(phone, gateway, "Continue")
    expect(phone.get_by_role("heading", name="Continue 2 clips")).to_be_visible()
    expect(phone.get_by_label("Helper 1", exact=True)).to_have_value("")
    phone.get_by_label("Helper 1", exact=True).select_option("helper-a")

    for record in prepares(phone, gateway, "continue_clip"):
        assert record["action_request"]["params"]["settings"]["helper_1"] == "helper-a"


def test_continue_helpers_are_offered_for_takes_that_carry_their_own_helpers(
    phone, gateway
) -> None:
    carried = {
        "model_name": f"{FULL} 1.1.0",
        "helpers": [{"id": "helper-a", "high": 0.9, "low": 0.9}],
    }
    open_batch_sheet(phone, gateway, "Continue", infos=[carried, None])

    expect(phone.get_by_label("Helper 1", exact=True)).to_have_value("")


def test_continue_hides_helpers_when_a_clip_runs_an_engine_without_them(phone, gateway) -> None:
    open_batch_sheet(phone, gateway, "Continue", infos=[None, NON_HELPER])
    expect(phone.get_by_role("heading", name="Continue 2 clips")).to_be_visible()

    expect(phone.get_by_label("Helper 1", exact=True)).to_have_count(0)


def test_again_for_clips_that_name_no_engine_offers_helpers_and_sends_the_choice_for_each_clip(
    phone, gateway
) -> None:
    open_batch_sheet(phone, gateway, "Again with changes")
    expect(phone.get_by_role("heading", name="Again with changes: 2 clips")).to_be_visible()
    phone.get_by_label("Helper 1", exact=True).select_option("helper-b")
    for record in prepares(phone, gateway, "rerun_clip"):
        assert record["action_request"]["params"]["settings"]["helper_1"] == "helper-b"


def test_again_hides_helpers_when_a_clip_runs_an_engine_without_them(phone, gateway) -> None:
    open_batch_sheet(phone, gateway, "Again with changes", infos=[NON_HELPER, None])
    expect(phone.get_by_role("heading", name="Again with changes: 2 clips")).to_be_visible()

    expect(phone.get_by_label("Helper 1", exact=True)).to_have_count(0)
