"""PHONE-BATCH-MOTION in a real browser: a motion line for each picture of Make clips, and for each clip of Continue
and Again with changes. "Suggest" asks the PC's AI for
one picture at a time, a picture it cannot do is named while the rest go on, Stop ends the run, what the owner typed is
never overwritten, the lines survive Back and a closed sheet, and nothing is queued by any of it. The PC is stood in
through the real sync API; words are neutral samples."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, SCHEMA_VERSION, pair, wait_for
from tests.phone_e2e.test_assist import answer
from tests.phone_e2e.test_batch_clips import controls, open_sheet, result, select, summary
from tests.phone_e2e.test_batch_continue import do_entry, requests, start
from tests.phone_e2e.test_batch_continue import summary as clip_summary
from tests.phone_e2e.test_clip_lab import FULL, engine
from tests.phone_e2e.test_motion_ideas import publish_motion

SHARED = "slow pan across the room"


def publish_engines(gateway, *, item_motion: bool = True) -> None:
    batch: dict[str, Any] = {"max_items": 50}
    if item_motion:
        batch["item_motion"] = True
    body = {"engines": [engine(FULL, "A14B full picture", recommended=True)], "batch": batch}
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


def sheet(phone, gateway, count: int = 3, *, item_motion: bool = True):
    """The Make clips sheet for ``count`` pictures on a 375 px phone; returns their refs in the selection's order."""

    refs = {}
    for index in range(count):
        ref = gateway.publish(f"n{index}", colour=index)
        refs[ref["library_id"]] = ref
    publish_engines(gateway, item_motion=item_motion)
    publish_motion(gateway)
    gateway.outbox_page()  # the PC has just been there
    pair(phone, gateway, scopes=("review", "queue"))
    phone.set_viewport_size({"width": 375, "height": 812})
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.engines') !== null"),
        what="the engines list on the phone",
        page=phone,
    )
    phone.goto(f"/#/run/{RUN}")
    tiles = phone.locator(".grid .tile")
    expect(tiles).to_have_count(count)
    ids = select(phone, tiles, count)
    open_sheet(phone, count)
    return [refs[library_id] for library_id in ids]


def asks(gateway) -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record["kind"] == "control_request" and record["control_request"]["control"] == "assist"
    ]


def next_ask(phone, gateway, seen: list[str]) -> dict[str, Any]:
    """The one ask that is waiting for an answer, and new: an answered or cancelled one has left the outbox."""

    found = wait_for(
        lambda: [record for record in asks(gateway) if record["record_id"] not in seen],
        what="the next ask",
        page=phone,
    )
    assert len(found) == 1 and len(asks(gateway)) == 1, "one ask at a time"
    seen.append(found[0]["record_id"])
    return found[0]


def ideas(gateway, record, *words: str, form: str = "make_video") -> None:
    found = [
        {"values": {"motion": text}, "label": "x", "why": "For this picture."} for text in words
    ]
    answer(gateway, record, form, *found, ask="motion_ideas")


def refused(gateway, record, reason: str) -> None:
    unavailable = {"ask": "motion_ideas", "for": "make_video", "unavailable": reason}
    gateway.acknowledge(
        record["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "assist_unavailable", "result": {"assist": unavailable}},
    )


def line(phone, number: int):
    return phone.get_by_label(f"Motion line for picture {number}")


def open_lines(phone, count: int = 3) -> None:
    phone.get_by_role("button", name="Motion ideas ▸").click()
    phone.get_by_role("tab", name="Each picture").click()
    expect(phone.locator(".line-row")).to_have_count(count)


def test_one_ask_at_a_time_a_refused_picture_is_named_and_typed_words_stay(phone, gateway) -> None:
    refs = sheet(phone, gateway, 4)
    open_lines(phone, 4)
    seen: list[str] = []
    line(phone, 4).fill("the lamp flickers")
    phone.get_by_role("button", name="Suggest 3 lines ✦").click()

    first = next_ask(phone, gateway, seen)
    assert first["control_request"] == {
        "control": "assist",
        "target": {"item": refs[0]},
        "params": {"step": "prepare", "ask": "motion_ideas", "for": "make_video"},
    }
    expect(phone.get_by_text("Asking the AI… 1 of 3")).to_be_visible()
    ideas(gateway, first, "leaves drift past", "<b>the door</b> opens")
    expect(line(phone, 1)).to_have_value("leaves drift past")

    second = next_ask(phone, gateway, seen)
    assert second["control_request"]["target"] == {"item": refs[1]}
    refused(gateway, second, "nothing_usable")
    third = next_ask(phone, gateway, seen)
    assert third["control_request"]["target"] == {"item": refs[2]}
    line(phone, 3).fill("my own words")  # written while the AI was asked: kept
    ideas(gateway, third, "a curtain stirs")

    expect(
        phone.get_by_text("Done. No line for picture 2: the reason is under each.")
    ).to_be_visible()
    expect(line(phone, 2)).to_have_value("")
    expect(line(phone, 3)).to_have_value("my own words")
    expect(line(phone, 4)).to_have_value("the lamp flickers")
    assert phone.locator(".sheet b").count() == 0  # the AI's words are text
    expect(phone.get_by_text("3 pictures have their own motion line", exact=False)).to_be_visible()
    assert phone.evaluate("document.documentElement.scrollWidth") <= 375
    box = phone.locator(".sheet .motion-lines").bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= 375, box
    assert not controls(gateway, "prepare") and not controls(gateway, "confirm"), "nothing queued"

    phone.get_by_role(
        "button", name="a curtain stirs"
    ).click()  # picking an idea is the owner's act
    expect(line(phone, 3)).to_have_value("a curtain stirs")
    phone.get_by_role("button", name="Ask the AI about picture 2").click()
    again = next_ask(phone, gateway, seen)
    assert again["control_request"]["target"] == {"item": refs[1]}
    ideas(gateway, again, "rain begins")
    expect(line(phone, 2)).to_have_value("rain begins")


def test_stop_ends_the_run_and_a_reason_that_is_not_the_picture_stops_it_too(
    phone, gateway
) -> None:
    sheet(phone, gateway, 3)
    open_lines(phone)
    seen: list[str] = []
    phone.get_by_role("button", name="Suggest 3 lines ✦").click()
    first = next_ask(phone, gateway, seen)
    phone.get_by_role("button", name="Stop", exact=True).click()
    expect(phone.get_by_text("Stopped.", exact=True)).to_be_visible()
    ideas(gateway, first, "too late")
    phone.wait_for_timeout(1500)
    expect(line(phone, 1)).to_have_value("")
    assert not asks(gateway), "the ask was cancelled and no other was sent"

    phone.get_by_role("button", name="Suggest 3 lines ✦").click()
    second = next_ask(phone, gateway, seen)
    refused(gateway, second, "generating")
    expect(phone.get_by_text("Stopped: ", exact=False)).to_be_visible()
    phone.wait_for_timeout(1500)
    assert not asks(gateway), "no ask after the one that stopped the run"


def test_the_lines_survive_the_summary_back_and_a_closed_sheet_and_travel_with_the_request(
    phone, gateway
) -> None:
    refs = sheet(phone, gateway, 3)
    open_lines(phone)
    line(phone, 2).fill("  waves roll  in ")
    phone.get_by_role("tab", name="Saved").click()
    phone.get_by_role("tab", name="Each picture").click()
    expect(line(phone, 2)).to_have_value("  waves roll  in ")
    phone.get_by_label("Motion words").fill(SHARED)
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    [prepared] = wait_for(lambda: controls(gateway, "prepare"), what="the prepare", page=phone)
    params = prepared["control_request"]["params"]
    assert params["settings"]["motion"] == SHARED
    assert params["item_motion"] == [
        {
            "library_id": refs[1]["library_id"],
            "sha256": refs[1]["sha256"],
            "motion": "waves roll in",
        }
    ]

    gateway.acknowledge(
        prepared["record_id"],
        receipt={
            "action_summary": summary(gateway, 3),
            "result": result({}, [ref["library_id"] for ref in refs], []),
        },
    )
    phone.locator(".sheet").get_by_role("button", name="Back", exact=True).click()
    expect(phone.get_by_text("1 picture has its own motion line", exact=False)).to_be_visible()
    phone.get_by_role("button", name="Motion ideas ▸").click()
    expect(line(phone, 2)).to_have_value("  waves roll  in ")

    phone.reload()
    tiles = phone.locator(".grid .tile")
    expect(tiles).to_have_count(3)
    select(phone, tiles, 3)
    open_sheet(phone, 3)
    phone.get_by_role("button", name="Motion ideas ▸").click()
    expect(line(phone, 2)).to_have_value("  waves roll  in ")  # opens on the lines: one is written


def test_a_pc_or_gateway_that_does_not_take_lines_offers_none(phone, gateway) -> None:
    sheet(phone, gateway, 2, item_motion=False)
    phone.get_by_role("button", name="Motion ideas ▸").click()
    expect(phone.get_by_role("tab", name="Saved")).to_be_visible()
    expect(phone.get_by_role("tab", name="Each picture")).to_have_count(0)


def clip_sheet(phone, gateway, entry: str) -> list[str]:
    """The Continue or Again sheet for two clips; returns their ids in the selection's order."""

    tiles = start(phone, gateway)
    phone.set_viewport_size({"width": 375, "height": 812})
    ids = select(phone, tiles, 2)
    phone.get_by_role("button", name="Do ▾").click()
    do_entry(phone, entry).click()
    phone.get_by_role("button", name="Motion ideas ▸").click()
    phone.get_by_role("tab", name="Each clip").click()
    expect(phone.locator(".line-row")).to_have_count(2)
    return ids


def prepared(phone, gateway, action: str) -> dict[str, dict[str, Any]]:
    """The two prepares, by clip."""

    phone.get_by_role("button", name="Ask the PC", exact=True).click()
    found = wait_for(
        lambda: len(requests(gateway, action, "prepare")) == 2
        and requests(gateway, action, "prepare"),
        what="2 prepares",
        page=phone,
    )
    return {record["target"]["library_id"]: record for record in found}


def with_motion(gateway, action: str, words: str) -> dict[str, Any]:
    change = {"key": "motion", "label": "Motion words", "from": "", "to": words}
    return {**clip_summary(gateway, action, "A clip"), "changes": [change]}


def stored(phone) -> str:
    return phone.evaluate("localStorage.getItem('rg.section.motion-lines') || '[]'")


def test_continue_a_clips_own_line_is_its_motion_words_and_the_summary_lists_it(
    phone, gateway
) -> None:
    ids = clip_sheet(phone, gateway, "Continue")
    phone.get_by_label("Motion", exact=True).fill(SHARED)
    phone.get_by_label("Motion line for clip 2").fill("the tide comes in")
    expect(phone.get_by_text("1 clip has its own motion line", exact=False)).to_be_visible()
    assert phone.evaluate("document.documentElement.scrollWidth") <= 375

    asked = prepared(phone, gateway, "continue_clip")
    params = {key: record["action_request"]["params"] for key, record in asked.items()}
    assert params[ids[0]]["settings"] == {"motion": SHARED}
    assert params[ids[1]]["settings"] == {"motion": "the tide comes in"}
    for key, words in ((ids[0], SHARED), (ids[1], "the tide comes in")):
        gateway.acknowledge(
            asked[key]["record_id"],
            receipt={"action_summary": with_motion(gateway, "continue_clip", words)},
        )

    sheet = phone.locator(".sheet")
    expect(sheet.get_by_text("Own motion words:")).to_be_visible()
    expect(sheet.locator(".lane-item-text", has_text="the tide comes in")).to_be_visible()
    # One clip's own words are not shown as a change that holds for both.
    expect(sheet.locator(".change")).to_have_count(1)
    expect(sheet.locator(".change")).to_contain_text(SHARED)
    sheet.get_by_role("button", name="Back").click()
    phone.get_by_role("button", name="Motion ideas ▸").click()
    expect(phone.get_by_label("Motion line for clip 2")).to_have_value("the tide comes in")


def test_again_lines_from_the_ai_are_sent_alone_and_forgotten_once_every_clip_is_queued(
    phone, gateway
) -> None:
    ids = clip_sheet(phone, gateway, "Again with changes")
    seen: list[str] = []
    phone.get_by_role("button", name="Suggest 2 lines ✦").click()
    first = next_ask(phone, gateway, seen)
    assert first["control_request"]["params"] == {
        "step": "prepare",
        "ask": "motion_ideas",
        "for": "rerun_clip",
    }
    assert first["control_request"]["target"]["item"]["library_id"] == ids[0]
    ideas(gateway, first, "snow starts to fall", form="rerun_clip")
    second = next_ask(phone, gateway, seen)
    refused(gateway, second, "nothing_usable")
    expect(phone.get_by_label("Motion line for clip 1")).to_have_value("snow starts to fall")

    asked = prepared(phone, gateway, "rerun_clip")
    own = asked[ids[0]]["action_request"]["params"]
    assert own["settings"] == {"motion": "snow starts to fall"}
    assert own["settings_version"] == 1
    assert "settings" not in asked[ids[1]]["action_request"]["params"]
    for record in asked.values():
        gateway.acknowledge(
            record["record_id"],
            receipt={"action_summary": clip_summary(gateway, "rerun_clip", "A clip")},
        )
    assert "snow starts to fall" in stored(phone)
    phone.locator(".sheet").get_by_role("button", name="Queue 2", exact=True).click()
    confirms = wait_for(
        lambda: len(requests(gateway, "rerun_clip", "confirm")) == 2
        and requests(gateway, "rerun_clip", "confirm"),
        what="2 confirms",
        page=phone,
    )
    for record in confirms:
        gateway.acknowledge(
            record["record_id"],
            receipt={
                "job_ids": ["a" * 32],
                "action_summary": clip_summary(gateway, "rerun_clip", "A clip"),
            },
        )
    expect(phone.get_by_role("heading", name="Again with changes: 2 queued")).to_be_visible()
    assert "snow starts to fall" not in stored(phone)
