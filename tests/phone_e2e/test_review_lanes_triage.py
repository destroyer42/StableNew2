"""REVIEW-LANES LANES-C in a real browser: the chip row after a decision, rescue, the album picker, Keep reasons and
batch select, against a gateway holding the PC's ``review_lists`` section (and one without it, as an older PC).

Every outcome is asserted on the records the PC would list, not only on the screen.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import (
    LOAD,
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
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_continue_clip import publish_clip

ALBUM_ID = "0123456789abcdef"


def reason(entry: str, label: str, order: int, **extra: Any) -> dict[str, Any]:
    return {
        "id": entry,
        "label": label,
        "verdict": "delete",
        "media": ["image"],
        "order": order,
        **extra,
    }


def rework(action: str) -> dict[str, str]:
    return {"lane": "rework", "action": action}


#: A small copy of the PC's default lists (src/review/review_lists.py), in the section's own shape.
LISTS: dict[str, Any] = {
    "version": 1,
    "reasons": [
        reason("face", "Face", 10, rescue=rework("fix_face")),
        reason("hands", "Hands", 20, rescue=rework("fix_hands")),
        reason("anatomy", "Anatomy", 40, rescue=rework("desk"), media=["image", "clip"]),
        reason("artifacts", "Artifacts", 70, media=["image", "clip"]),
        reason("retired_one", "Retired", 80, retired=True),
        reason("wrong_length", "Wrong length", 102, rescue={"lane": "continue"}, media=["clip"]),
        reason("other", "Other…", 900, media=["image", "clip"]),
        {
            "id": "great_face",
            "label": "Great face",
            "verdict": "keep",
            "media": ["image"],
            "order": 10,
        },
    ],
    "lanes": [
        {
            "id": "rework",
            "label": "Rework",
            "media": ["image"],
            "order": 10,
            "upload": "on_leave",
            "actions": [
                "fix_face",
                "fix_hands",
                "fix_both",
                "another_model",
                "aspect_ratio",
                "desk",
            ],
        },
        {
            "id": "continue",
            "label": "Continue",
            "media": ["clip"],
            "actions": ["continue_clip"],
            "upload": "now",
            "order": 12,
        },
        {
            "id": "clip",
            "label": "Make clip",
            "media": ["image"],
            "actions": ["make_video"],
            "upload": "now",
            "order": 20,
        },
        {
            "id": "rate",
            "label": "Rate",
            "media": ["image", "clip"],
            "actions": ["rate_sitting"],
            "upload": "now",
            "order": 30,
        },
        {
            "id": "gallery",
            "label": "Gallery",
            "media": ["image", "clip"],
            "actions": ["album"],
            "upload": "now",
            "order": 40,
        },
        {
            "id": "inbox",
            "label": "Later",
            "media": ["image", "clip"],
            "actions": [],
            "upload": "now",
            "order": 50,
        },
        {
            "id": "done",
            "label": "Finished",
            "media": ["image", "clip"],
            "actions": [],
            "upload": "now",
            "order": 999,
            "system": True,
        },
    ],
    "default_lane": {"image": "gallery", "clip": "gallery"},
    "albums": [{"id": ALBUM_ID, "label": "Portraits"}],
    "rate_criteria": [{"id": "overall", "label": "Overall"}],
}


def publish_lists(gateway, body: dict[str, Any] = LISTS) -> str:
    """The PC's ``review_lists`` section, through the real sync API; returns its revision."""

    canonical = json.dumps(body, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    revision = hashlib.sha256(canonical.encode()).hexdigest()
    payload = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": "review_lists",
        "revision": revision,
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put("/sync/v1/catalog-sections/review_lists", json=payload)
    assert response.status_code == 200, response.text
    return revision


def start(phone, gateway, count: int = 2) -> str:
    """Items, the lists and a phone that has read them (sections need the queue grant)."""

    for index in range(count):
        gateway.publish(f"n{index}", colour=index)
    revision = publish_lists(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.review_lists'))"),
        what="the lists on the phone",
        page=phone,
    )
    return revision


def review_all(phone, count: int) -> None:
    phone.get_by_role("button", name=f"Review all ({count})").click()
    ready(phone)


def chip(phone, name: str):
    return phone.locator(".chiprow").get_by_role("button", name=name, exact=True)


def gallery_chip(phone):
    return hook(phone, "chips.choice").and_(phone.locator(".chiprow [data-chip='gallery']"))


def sent(gateway, count: int = 1) -> dict[str, dict[str, Any]]:
    try:
        found = wait_for(
            lambda: len(decisions(gateway.outbox())) == count and decisions(gateway.outbox()),
            what=f"{count} decisions",
        )
    except AssertionError:
        raise AssertionError(f"wanted {count}: {decisions(gateway.outbox())}") from None
    return {record["target"]["library_id"]: record for record in found}


def test_a_chip_edits_the_held_decision_so_only_one_record_is_sent(phone, gateway) -> None:
    revision = start(phone, gateway)
    review_all(phone, 2)
    swipe(phone, -220, 0)  # left: delete
    row = phone.locator(".chiprow")
    expect(row).to_be_visible()
    expect(row.locator(".chiprow-title")).to_have_text("Deleted · why?")
    expect(row.get_by_role("button", name="Retired")).to_have_count(0)
    expect(phone.locator(".tags")).to_have_count(0)  # the six tags give way to the chips
    above = phone.locator(".actions").bounding_box()
    box = row.bounding_box()
    assert box["y"] >= above["y"] + above["height"] - 1, (
        "the row is under the choices, over neither them nor the next picture"
    )
    chip(phone, "Hands").click()
    phone.get_by_label("Why it was deleted, in your words").fill("extra finger")
    expect(chip(phone, "Hands")).to_have_attribute("aria-pressed", "true")
    phone.wait_for_timeout(300)
    assert decisions(gateway.outbox()) == [], "still held: a chip sends nothing of its own"

    release_held(phone)
    records = sent(gateway)
    assert records["lib-n0______"]["decision"] == {
        "verdict": "delete",
        "favorite": False,
        "tags": [],
        "reasons": ["hands", "other"],
        "note": "extra finger",
        "lists_revision": revision,
    }


def picture_box(phone) -> dict[str, float]:
    """The room the picture has (the stage), and the picture itself, in CSS pixels."""

    stage = phone.locator(".stage").first.bounding_box()
    image = phone.locator(".stage img").first.bounding_box()
    return {"stage": stage["height"], "image": image["height"], "width": stage["width"]}


def test_the_chips_keep_the_picture_as_large_as_before_on_a_small_phone(phone, gateway) -> None:
    """Owner, 2026-11-28: the picture must not get smaller or crowded; 2026-11-29: "Two thin rows can be devoted to the
    new chips". At 375 x 812 the picture has at least the room it has without the lists (the six tags and the
    workflows); the chips are one line in the zone under the choices, clear of them and of Undo (PHONE-UX-07)
    (``test_triage_space.py`` holds the three-quarters rule)."""

    for index in range(3):
        gateway.publish(f"n{index}", colour=index)
    pair(phone, gateway, scopes=("review", "queue"))  # with the action row, as on the owner's phone
    phone.set_viewport_size(viewport(PHONE))
    phone.get_by_role("button", name="Review all (3)").click()
    ready(phone)
    expect(phone.locator(".tags button")).to_have_count(6)
    before = picture_box(phone)  # today's screen: the page without the PC's lists is unchanged

    publish_lists(gateway)
    phone.evaluate(
        f"""async () => {{ {LOAD} await (await load("catalog.js")).refreshSection("review_lists", 0); }}"""
    )
    phone.goto(f"/#/triage/{RUN}/lib-n0______")  # a new address, so the screen is drawn again
    ready(phone)
    expect(phone.locator(".tags")).to_have_count(0)
    empty = picture_box(phone)
    swipe(phone, -220, 0)
    ready(phone)
    chip(phone, "Hands").click()
    expect(phone.locator(".rescue")).to_be_visible()
    shown = picture_box(phone)
    assert shown["stage"] >= before["stage"] - 2 and shown["image"] >= before["image"] - 2, (
        before,
        shown,
    )
    assert shown == empty, "the picture does not move when the chips appear"

    row = phone.locator(".chiprow").bounding_box()
    zone = hook(phone, "triage.last").bounding_box()
    assert zone["width"] >= PHONE[0] - 1, "the full width"
    assert row["height"] <= 3 * 16 + 1, "one line"
    boxes = [b.bounding_box() for b in phone.locator(".chipline button").all()]
    middles = [box["y"] + box["height"] / 2 for box in boxes if box]
    assert len(middles) > 4 and max(middles) - min(middles) <= 2, f"one line of chips: {middles}"
    choices = phone.locator(".actions").bounding_box()
    assert row["y"] >= choices["y"] + choices["height"] - 1, "clear of Delete, Favorite and Keep"
    undo = phone.locator("#undo").bounding_box()
    keep = phone.get_by_role("button", name="Keep", exact=True).bounding_box()
    assert undo["y"] >= keep["y"] + keep["height"], "Undo stays below the choices"
    assert undo["x"] >= row["x"] + row["width"] - 1, "the row ends where Undo begins"
    note = phone.get_by_label("Why it was deleted, in your words")
    note.click()
    line, text = phone.locator(".chipline").bounding_box(), note.bounding_box()
    assert line["y"] <= text["y"] and text["y"] + text["height"] <= line["y"] + line["height"], (
        "the typed reason takes the same line"
    )
    assert phone.locator(".chiprow").bounding_box()["height"] == row["height"]
    assert picture_box(phone) == shown


def test_a_chip_restarts_the_hold_up_to_thirty_seconds(phone, gateway) -> None:
    item = gateway.publish("one")
    pair(phone, gateway)
    result = phone.evaluate(
        f"""async (item) => {{ {LOAD}
        const outbox = await load("outbox.js");
        const held = () => JSON.parse(localStorage.getItem("rg.unsent"))[0];
        const [key] = outbox.decideUndoably([[{{ ...item }}, "keep", false, []]]);
        const first = held().held_until;
        await new Promise((resolve) => setTimeout(resolve, 400));
        const amended = outbox.amendHeld(key, {{ reasons: ["x_y"], lists_revision: "{"a" * 64}" }});
        const second = held();
        const cleared = outbox.amendHeld(key, {{ reasons: undefined, lists_revision: undefined }});
        const third = held();
        const unknown = outbox.amendHeld("nope", {{ reasons: ["x_y"] }});
        outbox.releaseHeld();
        const after = outbox.amendHeld(key, {{ reasons: ["x_y"] }});
        return {{ first, amended, second, cleared, third, unknown, after, now: Date.now() }};
    }}""",
        item,
    )
    assert result["amended"] and result["cleared"]
    assert result["second"]["held_until"] > result["first"] + 300, "the hold started again"
    assert result["second"]["held_until"] <= result["first"] - 8000 + 30000, "never past 30 s"
    assert result["second"]["reasons"] == ["x_y"]
    assert "reasons" not in result["third"] and "lists_revision" not in result["third"]
    assert not result["unknown"] and not result["after"], "only a record still held can be edited"
    records = sent(gateway)
    assert records["lib-one_____"]["decision"] == {"verdict": "keep", "favorite": False, "tags": []}


def unsent(phone) -> list[dict[str, Any]]:
    return phone.evaluate("JSON.parse(localStorage.getItem('rg.unsent') || '[]')")


LANE_REWORK = {"verdict": "keep", "favorite": False, "tags": [], "lane": {"id": "rework"}}


def test_a_chip_after_the_hold_replaces_a_record_the_pc_has_not_fetched(phone, gateway) -> None:
    revision = start(phone, gateway)
    review_all(phone, 2)
    swipe(phone, 220, 0)  # right: keep
    expect(phone.locator(".chiprow-title")).to_have_text("Kept → Gallery (default)")
    release_held(phone)
    wait_for(lambda: not unsent(phone), what="the keep sent", page=phone)

    chip(phone, "Rework").click()  # sent already: a new decision, held for Undo again
    expect(phone.locator(".chiprow-title")).to_have_text("Kept → Rework")
    expect(phone.locator("#undo")).to_be_visible()
    release_held(phone)
    wait_for(lambda: not unsent(phone), what="the second decision sent", page=phone)
    records = decisions(gateway.outbox())
    assert [record["decision"] for record in records] == [
        {**LANE_REWORK, "lists_revision": revision}
    ], "the gateway lists only the newer choice (E3)"


def test_a_chip_after_the_pc_fetched_the_first_sends_a_re_decision(phone, gateway) -> None:
    revision = start(phone, gateway)
    review_all(phone, 2)
    swipe(phone, 220, 0)
    release_held(phone)
    first = sent(gateway)["lib-n0______"]  # the PC has now fetched it
    assert first["decision"] == {"verdict": "keep", "favorite": False, "tags": []}, (
        "no chip: as before"
    )

    chip(phone, "Rework").click()
    release_held(phone)
    sent(gateway, 2)  # the PC applies the second as a re-decision (design 4.3)
    latest = [
        r for r in decisions(gateway.outbox()) if r["idempotency_key"] != first["idempotency_key"]
    ]
    assert [r["decision"] for r in latest] == [{**LANE_REWORK, "lists_revision": revision}]


def test_undo_takes_back_the_decision_and_its_chips(phone, gateway) -> None:
    start(phone, gateway)
    review_all(phone, 2)
    swipe(phone, -220, 0)
    chip(phone, "Face").click()
    phone.locator("#undo").click()
    expect(phone.locator("#toast")).to_have_text("Undone")
    expect(phone.locator(".chiprow")).to_be_hidden()
    expect(phone.locator("#state")).to_have_text("Not decided")
    release_held(phone)
    phone.wait_for_timeout(500)
    assert decisions(gateway.outbox()) == []


def test_rescue_keeps_it_in_rework_with_the_fix_and_queues_nothing(phone, gateway) -> None:
    revision = start(phone, gateway)
    review_all(phone, 2)
    swipe(phone, -220, 0)
    expect(phone.locator(".rescue")).to_have_count(0)
    chip(phone, "Hands").click()
    expect(phone.locator(".rescue")).to_have_text("✚ Fix hands instead?")
    chip(phone, "Face").click()
    expect(phone.locator(".rescue")).to_have_text("✚ Fix both instead?")
    chip(phone, "Face").click()
    phone.locator(".rescue").click()
    expect(phone.locator("#toast")).to_have_text("Kept for Fix hands")
    expect(phone.locator(".chiprow-title")).to_have_text("Kept → Rework · Fix hands")
    expect(phone.locator(".sheet")).to_have_count(0)  # parked, not opened (owner decision D3)
    expect(phone.locator(".chiprow").get_by_role("button", name="Fix ▸")).to_be_visible()

    ready(phone)
    swipe(phone, -220, 0)  # the second: Anatomy can only be fixed on the desk
    chip(phone, "Anatomy").click()
    expect(phone.locator(".rescue")).to_have_text("✚ Rework (on the desk) instead?")
    release_held(phone)

    records = sent(gateway, 2)
    assert records["lib-n0______"]["decision"] == {
        "verdict": "keep",
        "favorite": False,
        "tags": [],
        "reasons": ["hands"],
        "lane": {"id": "rework", "action": "fix_hands"},
        "lists_revision": revision,
    }
    assert records["lib-n1______"]["decision"]["verdict"] == "delete"
    assert all(record["kind"] == "decision" for record in gateway.outbox()), "nothing was queued"


def test_the_album_picker_and_keep_reasons(phone, gateway) -> None:
    revision = start(phone, gateway, count=3)
    review_all(phone, 3)
    swipe(phone, 220, 0)
    gallery_chip(phone).click()
    phone.locator(".sheet").get_by_role("button", name="Portraits").click()
    expect(phone.locator(".chiprow-title")).to_have_text("Kept → Gallery · Portraits")

    ready(phone)
    swipe(phone, 220, 0)
    gallery_chip(phone).click()
    expect(phone.locator(".sheet .choices button").nth(1)).to_have_text("Portraits")  # used last
    phone.get_by_label("New album name").fill("bad/name")
    phone.get_by_role("button", name="Add album").click()
    expect(phone.locator(".sheet .error")).to_contain_text("without /")
    phone.get_by_label("New album name").fill("Test")
    phone.get_by_role("button", name="Add album").click()
    expect(phone.locator(".chiprow-title")).to_have_text("Kept → Gallery · Test")

    ready(phone)
    swipe(phone, 220, 0)
    chip(phone, "Why? +").click()
    chip(phone, "Great face").click()
    expect(phone.locator(".chiprow-title")).to_have_text("Kept → Gallery (default)")
    release_held(phone)

    records = sent(gateway, 3)
    lanes = {name: records[name]["decision"].get("lane") for name in records}
    assert lanes == {
        "lib-n0______": {"id": "gallery", "album": {"id": ALBUM_ID}},
        "lib-n1______": {"id": "gallery", "album": {"name": "Test"}},
        "lib-n2______": None,
    }
    assert records["lib-n2______"]["decision"]["reasons"] == ["great_face"]
    assert {records[name]["decision"]["lists_revision"] for name in records} == {revision}


def test_a_clip_offers_its_own_reasons_and_continue_instead(phone, gateway) -> None:
    publish_clip(gateway)
    publish_lists(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.review_lists'))"),
        what="the lists on the phone",
        page=phone,
    )
    phone.get_by_role("button", name="Review all (1)").click()
    phone.get_by_role(
        "button", name="Decide without seeing it"
    ).click()  # the fixture's video does not play
    phone.get_by_role("button", name="Delete", exact=True).click()
    expect(phone.locator(".chiprow-title")).to_have_text("Clip deleted · why?")
    expect(chip(phone, "Hands")).to_have_count(0)
    chip(phone, "Wrong length").click()
    phone.locator(".rescue").click()
    expect(phone.locator("#toast")).to_have_text("Kept for Continue")
    release_held(phone)
    record = sent(gateway)["lib-clip____"]
    assert record["decision"]["lane"] == {"id": "continue"}
    assert record["decision"]["reasons"] == ["wrong_length"]


def long_press(phone, locator) -> None:
    box = locator.bounding_box()
    point = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}
    cdp = phone.context.new_cdp_session(phone)
    try:
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
        phone.wait_for_timeout(700)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    finally:
        cdp.detach()


def test_batch_select_seven_then_one_undo_takes_them_all_back(phone, gateway) -> None:
    revision = start(phone, gateway, count=8)
    phone.goto(f"/#/run/{RUN}")
    tiles = phone.locator(".grid .tile")
    expect(tiles).to_have_count(8)
    long_press(phone, tiles.nth(0))
    expect(phone.locator(".select-tools [role=status]")).to_have_text("1 selected")
    for index in range(1, 7):
        tiles.nth(index).click()
    expect(phone.locator(".select-tools [role=status]")).to_have_text("7 selected")
    tiles.nth(6).click()
    tiles.nth(6).click()  # off and on again
    expect(phone.locator(".tile.selected")).to_have_count(7)

    phone.get_by_role("button", name="Keep ▾").click()
    phone.locator(".sheet").get_by_role("button", name="Rate", exact=True).click()
    phone.get_by_role("button", name="Apply to 7").click()
    expect(phone.locator("#toast")).to_have_text("7 kept")
    expect(phone.locator(".selectbar")).to_have_count(0)
    phone.locator("#undo").click()
    expect(phone.locator("#toast")).to_have_text("Undone")
    expect(phone.locator(".tile.keep")).to_have_count(0)
    release_held(phone)
    phone.wait_for_timeout(500)
    assert decisions(gateway.outbox()) == [], "one Undo took back all seven"

    long_press(phone, tiles.nth(0))
    phone.get_by_role("button", name="Select undecided").click()
    expect(phone.locator(".select-tools [role=status]")).to_have_text("8 selected")
    phone.get_by_role("button", name="Delete ▾").click()
    phone.locator(".sheet").get_by_role("button", name="Artifacts").click()
    phone.get_by_role("button", name="Apply to 8").click()
    release_held(phone)
    records = sent(gateway, 8)
    assert {json.dumps(record["decision"], sort_keys=True) for record in records.values()} == {
        json.dumps(
            {
                "verdict": "delete",
                "favorite": False,
                "tags": [],
                "reasons": ["artifacts"],
                "lists_revision": revision,
            },
            sort_keys=True,
        )
    }


def test_an_older_pc_without_lists_keeps_the_six_tags(phone, gateway) -> None:
    gateway.publish("one")
    gateway.publish("two", colour=1)
    pair(phone, gateway, scopes=("review", "queue"))
    phone.get_by_role("button", name="Review all (2)").click()
    ready(phone)
    expect(phone.locator(".tags button")).to_have_count(6)
    phone.get_by_role("button", name="Hands", exact=True).click()
    swipe(phone, -220, 0)
    expect(phone.locator(".chiprow [data-chip]")).to_have_count(
        0
    )  # no reasons asked, the decision only
    release_held(phone)
    record = sent(gateway)["lib-one_____"]
    assert record["decision"] == {"verdict": "delete", "favorite": False, "tags": ["hands"]}

    phone.goto(f"/#/run/{RUN}")
    expect(phone.locator(".grid .tile")).to_have_count(1)  # to review: the one left
    long_press(phone, phone.locator(".grid .tile").first)
    phone.get_by_role("button", name="Keep ▾").click()
    phone.locator(".sheet").get_by_role("button", name="Needs fix").click()
    phone.get_by_role("button", name="Apply to 1").click()
    release_held(phone)
    assert sent(gateway, 2)["lib-two_____"]["decision"] == {
        "verdict": "keep",
        "favorite": False,
        "tags": ["needs_fix"],
    }
