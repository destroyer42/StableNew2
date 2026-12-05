"""CLIP-REVIEW CR-4 in a real browser: what a clip can be kept for, from the clip screen (375 x 812 and 412 x 915).

- row 2 is Continue, Again, Frame, Harvest, Later; the clip keeps three quarters of the screen with it;
- **Again** is a Keep into the Again lane that opens the Again-with-changes sheet; nothing is sent to be queued until the
  owner asks the PC, and **Continue** keeps its own sheet (a PC without the Again lane has both on it, as before);
- after a **Delete** the chip row offers "✚ Make again instead?", with the reasons or (a bad rating having said why)
  without them, and the rescue keeps the same record in the Again lane;
- **Frame** is a plain Keep that opens the Frame sheet: Last frame sends no time, This frame sends the time the clip was
  paused at, the PC's summary is shown before Save, Save confirms that summary, and a PC that is away gets a waiting
  request;
- a disposition that cannot run says why, and the clip is kept all the same;
- a PC that does not claim Frame, or has no Again lane, is shown neither.

Hosted Chromium cannot decode the clips' bytes, so the player's position is stood in by the test and nothing relies on
playback.
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import ready, release_held, wait_for
from tests.phone_e2e.test_clip_lab import publish_engines
from tests.phone_e2e.test_clip_review import (
    RATING_LISTS,
    SIZES,
    chip,
    on_screen,
    open_clips,
    room,
    sent,
    start,
)
from tests.phone_e2e.test_review_lanes_triage import LISTS

REVISION = "ab" * 32
AGAIN = {
    "id": "again",
    "label": "Again",
    "media": ["clip"],
    "actions": ["rerun_clip"],
    "upload": "on_leave",
    "order": 13,
}
HARVEST = {
    "id": "harvest",
    "label": "Harvest",
    "media": ["clip"],
    "actions": ["desk"],
    "upload": "now",
    "order": 16,
}
#: What a PC at this package publishes: the Again lane, Harvest, and the flag that says it keeps frames.
DISPOSITION_LISTS: dict[str, Any] = {
    **RATING_LISTS,
    "lanes": [*LISTS["lanes"], AGAIN, HARVEST],
    "use_frame": True,
}
#: The position of a clip that cannot play, which the test reads and sets.
PAUSED = """(at) => Object.defineProperty(document.querySelector('.triage .stage > video'), 'currentTime',
  { configurable: true, get: () => at })"""


def begin(phone, gateway, size=SIZES[0], *, lists=DISPOSITION_LISTS, engines=True) -> None:
    """Three clips on the clip screen; with ``engines`` the PC has published its video engines (the sheets' lists)."""

    if engines:
        publish_engines(gateway)
    start(phone, gateway, size, lists=lists)
    if engines:
        wait_for(
            lambda: phone.evaluate("localStorage.getItem('rg.section.engines') !== null"),
            what="the engines list on the phone",
            page=phone,
        )
    open_clips(phone, 3)


def requests(gateway, kind: str, step: str, *, name: str = "") -> list[dict[str, Any]]:
    """The requests of this kind the PC has not answered (the outbox lists no others)."""

    found = []
    for record in gateway.outbox():
        if record["kind"] != kind:
            continue
        request = record[kind]
        who = request.get("control") or request.get("action")
        if request["params"]["step"] == step and (not name or who == name):
            found.append(record)
    return found


def asked(gateway, step: str) -> dict[str, Any]:
    (found,) = wait_for(
        lambda: requests(gateway, "control_request", step, name="use_frame"),
        what=f"the {step} request",
    )
    return found


def summary(gateway, *lines: str) -> dict[str, Any]:
    return {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "use_frame",
        "revision": REVISION,
        "title": "Use a frame",
        "lines": list(lines),
        "job_count": 0,
        "queue_position": "none",
        "warnings": [],
    }


LINES = (
    "The frame at 1.23 s: frame 30, at 1.25 s (the first frame is 0).",
    "Decoded from the video.",
    "Saved as a new picture on the PC and offered in Review. The clip is not changed.",
    "Nothing is queued.",
)
SAVED = {
    "status": "saved",
    "frame": 30,
    "frames": 120,
    "seconds": 1.25,
    "source": "decoded",
    "name": "0123456789abcdef_frame000030.png",
    "width": 64,
    "height": 48,
}


def answer(gateway, record: dict[str, Any], result: dict[str, Any], *, said: bool = True) -> None:
    receipt: dict[str, Any] = {"result": {"use_frame": result}}
    if said:
        receipt["action_summary"] = summary(gateway, *LINES)
    gateway.acknowledge(record["record_id"], receipt=receipt)


# --- the row -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size[0]}x{size[1]}")
def test_row_two_has_the_five_dispositions_and_the_clip_keeps_its_room(
    phone, gateway, size
) -> None:
    begin(phone, gateway, size)

    expect(phone.locator(".cr-then").get_by_role("button")).to_have_text(
        ["Continue", "Again", "Frame", "Harvest", "Later"]
    )
    room(phone, size[1], "with five chips in row 2")


def test_a_pc_that_claims_no_frame_and_has_no_again_lane_is_shown_neither(phone, gateway) -> None:
    begin(phone, gateway, lists=RATING_LISTS)

    expect(phone.locator(".cr-then").get_by_role("button")).to_have_text(["Continue", "Later"])


def test_a_pc_that_does_not_claim_frame_is_not_offered_it(phone, gateway) -> None:
    lists = {key: value for key, value in DISPOSITION_LISTS.items() if key != "use_frame"}
    begin(phone, gateway, lists=lists)

    expect(phone.locator(".cr-then").get_by_role("button")).to_have_text(
        ["Continue", "Again", "Harvest", "Later"]
    )


# --- Again and Continue --------------------------------------------------------------------------------------------


def test_again_is_a_keep_into_the_again_lane_and_opens_its_sheet_and_queues_nothing(
    phone, gateway
) -> None:
    begin(phone, gateway)
    first = on_screen(phone)

    phone.locator(".cr-then").get_by_role("button", name="Again", exact=True).click()
    ready(phone)

    assert on_screen(phone) != first  # it moved on
    expect(phone.locator("#sheet h2")).to_have_text("Again")
    sheet = phone.locator("#sheet")
    expect(sheet.get_by_role("button", name="Again with changes", exact=True)).to_be_visible()
    expect(sheet.get_by_role("button", name="Continue clip", exact=True)).to_have_count(0)
    release_held(phone)
    [record] = sent(gateway)
    assert record["target"]["library_id"] == first
    assert (record["decision"]["verdict"], record["decision"]["lane"]["id"]) == ("keep", "again")
    assert not requests(
        gateway, "action_request", "prepare"
    )  # nothing is asked, so nothing can queue
    assert not [r for r in gateway.outbox() if r["kind"] == "control_request"]

    sheet.get_by_role("button", name="Again with changes", exact=True).click()
    phone.get_by_label("Seed", exact=True).select_option("same")
    phone.get_by_role("button", name="Ask the PC", exact=True).click()

    prepared = wait_for(
        lambda: requests(gateway, "action_request", "prepare"), what="the Again prepare"
    )
    assert [r["action_request"]["action"] for r in prepared] == ["rerun_clip"]
    assert not requests(gateway, "action_request", "confirm")
    assert not requests(gateway, "action_request", "queue")


def test_continue_keeps_its_own_sheet_when_the_pc_has_an_again_lane(phone, gateway) -> None:
    begin(phone, gateway)

    phone.locator(".cr-then").get_by_role("button", name="Continue", exact=True).click()
    ready(phone)

    expect(phone.locator("#sheet h2")).to_have_text("Continue")
    expect(
        phone.locator("#sheet").get_by_role("button", name="Continue clip", exact=True)
    ).to_be_visible()
    expect(
        phone.locator("#sheet").get_by_role("button", name="Again with changes", exact=True)
    ).to_have_count(0)


def test_without_an_again_lane_again_with_changes_is_on_the_continue_sheet_as_before(
    phone, gateway
) -> None:
    begin(phone, gateway, lists=RATING_LISTS)

    phone.locator(".cr-then").get_by_role("button", name="Continue", exact=True).click()
    ready(phone)

    sheet = phone.locator("#sheet")
    expect(sheet.get_by_role("button", name="Continue clip", exact=True)).to_be_visible()
    expect(sheet.get_by_role("button", name="Again with changes", exact=True)).to_be_visible()


def test_a_disposition_that_cannot_open_says_why_and_the_lane_is_still_recorded(
    phone, gateway
) -> None:
    begin(phone, gateway, engines=False)  # the PC has published no video engines

    phone.locator(".cr-then").get_by_role("button", name="Again", exact=True).click()

    expect(phone.locator("#toast")).to_contain_text("the PC has not published its video engines")
    ready(phone)
    expect(phone.locator("#sheet")).to_have_count(0)
    release_held(phone)
    [record] = sent(gateway)
    assert record["decision"]["lane"]["id"] == "again"


# --- Make again instead --------------------------------------------------------------------------------------------


def test_a_delete_offers_make_again_and_the_rescue_keeps_the_clip_in_the_again_lane(
    phone, gateway
) -> None:
    begin(phone, gateway)
    first = on_screen(phone)

    phone.get_by_role("button", name="Delete", exact=True).click()
    ready(phone)
    expect(phone.locator(".chiprow-title")).to_have_text("Clip deleted · why?")
    rescue = phone.locator(".chiprow .rescue")
    expect(rescue).to_have_text("✚ Make again instead?")
    rescue.click()

    expect(phone.locator("#toast")).to_have_text("Kept for Make again")
    expect(phone.locator("#sheet")).to_have_count(0)  # the rescue only parks it there
    expect(phone.locator(".chiprow-open")).to_have_text("Again ▸")
    release_held(phone)
    [record] = sent(gateway)  # the held Delete became this Keep: one record
    assert record["target"]["library_id"] == first
    assert (record["decision"]["verdict"], record["decision"]["lane"]["id"]) == ("keep", "again")
    assert "reasons" not in record["decision"]

    phone.locator(".chiprow-open").click()
    expect(phone.locator("#sheet h2")).to_have_text("Again")


def test_a_bad_rating_explains_the_delete_but_the_rescue_is_still_offered(phone, gateway) -> None:
    begin(phone, gateway)

    chip(phone, "Motion").click()
    chip(phone, "Motion").click()  # bad
    phone.get_by_role("button", name="Delete", exact=True).click()
    ready(phone)

    expect(phone.locator(".chiprow-title")).to_have_text("Deleted")
    expect(phone.locator(".chiprow [data-chip]")).to_have_count(
        0
    )  # the reasons are not asked again
    phone.locator(".chiprow .rescue").click()
    release_held(phone)
    [record] = sent(gateway)
    decision = record["decision"]
    assert (decision["verdict"], decision["lane"]["id"]) == ("keep", "again")
    assert decision["clip_review"] == {"v": 1, "motion": "bad"}


def test_a_delete_without_an_again_lane_offers_no_rescue(phone, gateway) -> None:
    begin(phone, gateway, lists=RATING_LISTS)

    phone.get_by_role("button", name="Delete", exact=True).click()
    ready(phone)

    expect(phone.locator(".chiprow-title")).to_have_text("Clip deleted · why?")
    expect(phone.locator(".chiprow .rescue")).to_have_count(0)


def test_a_reasons_own_rescue_still_comes_first(phone, gateway) -> None:
    begin(phone, gateway)

    phone.get_by_role("button", name="Delete", exact=True).click()
    ready(phone)
    phone.locator(".chiprow").get_by_role("button", name="Wrong length", exact=True).click()

    expect(phone.locator(".chiprow .rescue")).to_have_text("✚ Continue instead?")


# --- Frame ---------------------------------------------------------------------------------------------------------


def test_frame_keeps_the_clip_and_the_sheet_sends_the_paused_time_and_confirms_the_summary(
    phone, gateway
) -> None:
    begin(phone, gateway)
    first = on_screen(phone)
    phone.evaluate(PAUSED, 1.234)

    phone.locator(".cr-then").get_by_role("button", name="Frame", exact=True).click()
    ready(phone)

    assert on_screen(phone) != first
    expect(phone.locator("#sheet h2")).to_have_text("Use a frame")
    sheet = phone.locator("#sheet")
    expect(sheet.get_by_role("button", name="Last frame", exact=True)).to_be_enabled()
    expect(sheet.get_by_role("button", name="Save picture", exact=True)).to_be_disabled()
    release_held(phone)
    [record] = sent(gateway)  # a plain Keep: no lane of its own
    assert record["target"]["library_id"] == first
    assert record["decision"]["verdict"] == "keep" and "lane" not in record["decision"]
    assert not [r for r in gateway.outbox() if r["kind"] == "control_request"]  # nothing asked yet

    sheet.get_by_role("button", name="This frame · 1.23 s", exact=True).click()
    prepared = asked(gateway, "prepare")
    assert prepared["control_request"]["params"] == {
        "step": "prepare",
        "frame": "at",
        "time_s": 1.234,
    }
    assert prepared["control_request"]["target"]["item"]["library_id"] == first
    answer(gateway, prepared, {"frame": 30, "frames": 120, "seconds": 1.25, "fps": 24.0})
    for line in LINES:
        expect(sheet).to_contain_text(line)
    expect(sheet).to_contain_text("Decoded from the video.")
    save = sheet.get_by_role("button", name="Save picture", exact=True)
    expect(save).to_be_enabled()
    assert not requests(gateway, "control_request", "confirm", name="use_frame")  # not before Save

    save.click()
    confirm = asked(gateway, "confirm")
    assert confirm["control_request"]["params"] == {
        "step": "confirm",
        "prepared_record": prepared["record_id"],
        "summary_revision": REVISION,
    }
    answer(gateway, confirm, SAVED, said=False)
    expect(phone.locator("#sheet h2")).to_have_text("Frame kept")
    expect(phone.locator("#sheet")).to_contain_text(
        "Frame 30 of 120, at 1.25 s, decoded from the video. 64 × 48."
    )
    phone.get_by_role("button", name="Done", exact=True).click()
    expect(phone.locator("#sheet")).to_have_count(0)


def test_the_last_frame_sends_no_time(phone, gateway) -> None:
    begin(phone, gateway)
    phone.evaluate(PAUSED, 2.5)

    phone.locator(".cr-then").get_by_role("button", name="Frame", exact=True).click()
    ready(phone)
    phone.locator("#sheet").get_by_role("button", name="Last frame", exact=True).click()

    prepared = asked(gateway, "prepare")
    assert prepared["control_request"]["params"] == {"step": "prepare", "frame": "last"}


def test_a_frame_the_pc_refuses_is_said_in_the_phones_words_and_nothing_can_be_saved(
    phone, gateway
) -> None:
    begin(phone, gateway)
    phone.locator(".cr-then").get_by_role("button", name="Frame", exact=True).click()
    ready(phone)
    phone.locator("#sheet").get_by_role("button", name="Last frame", exact=True).click()
    prepared = asked(gateway, "prepare")

    gateway.acknowledge(
        prepared["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={
            "detail": "choice_unavailable",
            "result": {"use_frame": {"code": "variable_frame_rate"}},
        },
    )

    expect(phone.locator("#sheet")).to_contain_text("frame rate varies")
    expect(phone.locator("#sheet").get_by_role("button", name="Save picture")).to_be_disabled()


def test_with_the_pc_away_the_frame_waits_on_the_phone(phone, gateway) -> None:
    begin(phone, gateway)
    first = on_screen(phone)
    phone.evaluate(PAUSED, 3)  # a whole number: the phone sends it as one

    phone.locator(".cr-then").get_by_role("button", name="Frame", exact=True).click()
    ready(phone)
    phone.locator("#sheet").get_by_role("button", name="This frame · 3.00 s", exact=True).click()
    asked(gateway, "prepare")  # the PC does not answer
    phone.get_by_role("button", name="Save when the PC is back", exact=True).click()

    queued = asked(gateway, "queue")
    assert queued["control_request"]["params"] == {"step": "queue", "frame": "at", "time_s": 3}
    assert queued["control_request"]["target"]["item"]["library_id"] == first
    expect(phone.locator("#sheet")).to_have_count(0)
