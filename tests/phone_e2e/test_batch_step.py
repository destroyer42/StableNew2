"""PHONE-BATCH PB-4 in a real browser: Do ▾ > Step through (or the button on a run with nothing selected), one picture
at a time, a tap marks and moves on, marks can be changed by going back and survive a reload, nothing is sent while
stepping, Done lists the counts and each kind reaches the sheet of its own package with exactly its pictures (the fixes
sharing one batch reference), the screen gives the picture at least 75% of the height, and a PC that offers nothing has no
Step through. The PC is stood in through the real sync API; every wait is on something the page shows, and nothing relies
on a video playing (hosted Chromium cannot decode H.264)."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, hook, wait_for
from tests.phone_e2e.sizes import SIZES
from tests.phone_e2e.test_batch_clips import controls, publish_engines
from tests.phone_e2e.test_batch_clips import select as select_tiles
from tests.phone_e2e.test_batch_fixes import fixes
from tests.phone_e2e.test_batch_tweak import (
    REVISION,
    prepared,
    publish_settings,
    start,
    tweaks,
)
from tests.phone_e2e.test_batch_tweak import (
    summary as tweak_summary,
)

STORE = "rg.step.marks"


def grid_ids(phone) -> list[str]:
    return phone.eval_on_selector_all(
        ".grid .tile", "(nodes) => nodes.map((n) => n.dataset.anchor)"
    )


def open_step(phone, count: int) -> None:
    """Select the first ``count`` tiles, Do ▾ > Step through."""

    select_tiles(phone, phone.locator(".grid .tile"), count)
    hook(phone, "core.do").click()
    phone.locator(".do-entry", has_text="Step through").click()
    expect(phone.locator(".step")).to_be_visible()


def counter(phone) -> Any:
    return phone.locator(".step-head [role=status]")


def mark(phone, kind: str) -> None:
    phone.locator(f".step-marks [data-kind={kind}]").click()


def sent(gateway) -> list[dict[str, Any]]:
    return [r for r in gateway.outbox() if r["kind"] in ("action_request", "control_request")]


def test_a_tap_marks_and_moves_on_nothing_is_sent_and_done_sends_each_kind_to_its_own_sheet(
    phone, gateway
) -> None:
    start(phone, gateway, 5)
    ids = grid_ids(phone)
    open_step(phone, 5)
    expect(counter(phone)).to_have_text("1 / 5 · 0 marked")

    mark(phone, "fix_hands")
    expect(counter(phone)).to_have_text("2 / 5 · 1 marked")
    mark(phone, "fix_hands")
    mark(phone, "fix_face")
    phone.get_by_role("button", name="No action ›").click()
    expect(counter(phone)).to_have_text("5 / 5 · 3 marked")
    mark(phone, "tweak")
    # The last picture: the mark is kept, there is nowhere to go on to.
    expect(counter(phone)).to_have_text("5 / 5 · 4 marked")
    expect(phone.locator("#toast")).to_have_text("That was the last picture. Press Done to go on.")
    assert sent(gateway) == []  # nothing is sent while stepping

    phone.get_by_role("button", name="Done", exact=True).click()
    sheet = phone.locator(".sheet")
    expect(sheet.get_by_role("heading", name="4 marked")).to_be_visible()
    expect(sheet.locator(".step-counts")).to_have_text("Fix hands 2 · Fix face 1 · Edit prompt 1")
    expect(sheet.get_by_text("1 picture not marked.")).to_be_visible()
    assert sent(gateway) == []  # Done only lists

    # Fix hands: its sheet has exactly the two pictures marked for it.
    sheet.locator(".do-entry[data-kind=fix_hands]").click()
    expect(phone.get_by_role("heading", name="Fix hands: 2 pictures")).to_be_visible()
    hook(phone, "flow.check").click()
    hands = wait_for(
        lambda: len(fixes(gateway, "prepare", "fix_hands")) == 2
        and fixes(gateway, "prepare", "fix_hands"),
        what="2 hands prepares",
        page=phone,
    )
    assert {r["target"]["library_id"] for r in hands} == {ids[0], ids[1]}
    # Cancel leaves the marks: the step screen is where it was, and Fix face goes on from Done.
    phone.get_by_role("button", name="Close").click()
    expect(counter(phone)).to_have_text("5 / 5 · 4 marked")
    phone.get_by_role("button", name="Done", exact=True).click()
    phone.locator(".sheet .do-entry[data-kind=fix_face]").click()
    expect(phone.get_by_role("heading", name="Fix face: 1 picture")).to_be_visible()
    hook(phone, "flow.check").click()
    face = wait_for(
        lambda: len(fixes(gateway, "prepare", "fix_face")) == 1
        and fixes(gateway, "prepare", "fix_face"),
        what="1 face prepare",
        page=phone,
    )
    assert face[0]["target"]["library_id"] == ids[2]
    # The fixes of one stepping are one batch: one id, each kind at its own place inside the count of 3.
    batches = [r["action_request"]["params"]["batch"] for r in [*hands, *face]]
    assert len({b["id"] for b in batches}) == 1
    assert {b["count"] for b in batches} == {3}
    assert sorted(b["index"] for b in batches) == [0, 1, 2]
    phone.get_by_role("button", name="Close").click()

    # Edit prompt: its sheet has the one picture marked for it, with its own batch (it names its inbox group).
    phone.get_by_role("button", name="Done", exact=True).click()
    phone.locator(".sheet .do-entry[data-kind=tweak]").click()
    expect(phone.get_by_role("heading", name="Add words: 1 picture")).to_be_visible()
    phone.locator("[data-edit=add]").fill("sharp eyes")
    hook(phone, "flow.check").click()
    tweaked = wait_for(
        lambda: len(tweaks(gateway, "prepare")) == 1 and tweaks(gateway, "prepare"),
        what="1 tweak prepare",
        page=phone,
    )
    assert tweaked[0]["target"]["library_id"] == ids[4]
    own = tweaked[0]["action_request"]["params"]["batch"]
    assert own["id"] != batches[0]["id"] and (own["index"], own["count"]) == (0, 1)


def test_marks_can_be_changed_by_going_back_and_survive_a_reload(phone, gateway) -> None:
    start(phone, gateway, 4)
    open_step(phone, 4)
    mark(phone, "fix_hands")
    mark(phone, "tweak")
    phone.get_by_role("button", name="‹ Back").click()
    expect(counter(phone)).to_have_text("2 / 4 · 2 marked")
    expect(phone.locator(".step-marks [data-kind=tweak]")).to_have_attribute("aria-pressed", "true")
    mark(phone, "fix_both")  # changed from Tweak to Both
    expect(counter(phone)).to_have_text("3 / 4 · 2 marked")
    phone.get_by_role("button", name="‹ Back").click()
    expect(phone.locator(".step-marks [data-kind=fix_both]")).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(phone.locator(".step-marks [data-kind=tweak]")).to_have_attribute(
        "aria-pressed", "false"
    )
    phone.get_by_role("button", name="Done", exact=True).click()
    expect(phone.locator(".sheet .step-counts")).to_have_text("Fix hands 1 · Fix both 1")

    phone.reload()
    expect(phone.locator(".grid .tile")).to_have_count(4)
    assert phone.evaluate(f"Object.keys(JSON.parse(localStorage.getItem('{STORE}'))).length") == 2
    open_step(phone, 4)
    # It starts on the first picture not marked yet, with the earlier marks in place.
    expect(counter(phone)).to_have_text("3 / 4 · 2 marked")
    phone.get_by_role("button", name="‹ Back").click()
    expect(phone.locator(".step-marks [data-kind=fix_both]")).to_have_attribute(
        "aria-pressed", "true"
    )
    assert sent(gateway) == []


def test_the_picture_has_at_least_three_quarters_of_the_screen_at_both_phone_sizes(
    phone, gateway
) -> None:
    start(phone, gateway, 3)
    open_step(phone, 3)
    for width, height in SIZES:
        phone.set_viewport_size({"width": width, "height": height})
        picture = phone.locator(".step-picture")
        expect(picture).to_be_visible()
        box = picture.bounding_box()
        assert box is not None and box["height"] >= 0.75 * height, (width, height, box)
        # Every control is on the screen, none wider than it: no sideways scroll.
        assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        for selector in (".step-head", ".step-marks", ".step-nav"):
            bar = phone.locator(selector).bounding_box()
            assert bar is not None and bar["x"] >= 0 and bar["x"] + bar["width"] <= width + 1
            assert bar["y"] + bar["height"] <= height + 1
        # At most two thin rows under the picture.
        rows = (
            phone.locator(".step-marks").bounding_box()["height"]
            + phone.locator(".step-nav").bounding_box()["height"]
        )
        assert rows <= 0.16 * height


def test_a_tap_on_the_picture_zooms_and_the_arrow_leaves_with_the_selection_kept(
    phone, gateway
) -> None:
    start(phone, gateway, 3)
    open_step(phone, 3)
    picture = phone.locator(".step-picture")
    expect(picture).not_to_have_class("step-picture zoomed")
    picture.click()
    expect(picture).to_have_class("step-picture zoomed")
    picture.click()
    expect(picture).to_have_class("step-picture")

    phone.get_by_role("button", name="Leave step through").click()
    expect(phone.locator(".step")).to_have_count(0)
    expect(phone.locator(".select-tools [role=status]")).to_have_text(
        "3 selected"
    )  # Cancel keeps it, as a sheet's
    assert sent(gateway) == []


def test_a_run_with_nothing_selected_has_its_own_button_and_steps_through_every_picture(
    phone, gateway
) -> None:
    start(phone, gateway, 3)
    phone.get_by_role("button", name="Step through ›").click()
    expect(phone.locator(".step")).to_be_visible()
    expect(counter(phone)).to_have_text("1 / 3 · 0 marked")
    mark(phone, "fix_face")
    phone.get_by_role("button", name="Done", exact=True).click()
    expect(phone.locator(".sheet .step-counts")).to_have_text("Fix face 1")


def test_a_pc_that_offers_nothing_has_no_step_through(phone, gateway) -> None:
    for index in range(3):
        gateway.publish(f"n{index}", colour=index)
    gateway.outbox_page()
    from tests.phone_e2e.harness import pair

    pair(phone, gateway, scopes=("review", "queue"))
    phone.goto(f"/#/run/{RUN}")
    expect(phone.locator(".grid .tile")).to_have_count(3)
    expect(phone.get_by_role("button", name="Step through ›")).to_have_count(0)
    select_tiles(phone, phone.locator(".grid .tile"), 2)
    expect(hook(phone, "core.do")).to_have_count(0)  # nothing contributes: no button


def test_clip_marks_reach_make_clips_with_exactly_their_pictures_and_clips_are_left_out(
    phone, gateway
) -> None:
    for index in range(3):
        gateway.publish(f"n{index}", colour=index)
    publish_settings(gateway)
    publish_engines(gateway)
    gateway.outbox_page()
    from tests.phone_e2e.harness import pair

    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate(
            "localStorage.getItem('rg.section.engines') !== null && localStorage.getItem('rg.section.settings') !== null"
        ),
        what="the PC's sections on the phone",
        page=phone,
    )
    phone.goto(f"/#/run/{RUN}")
    expect(phone.locator(".grid .tile")).to_have_count(3)
    ids = grid_ids(phone)
    open_step(phone, 3)
    expect(phone.locator(".step-marks button")).to_have_count(5)  # Face, Hands, Both, Tweak, Clip
    phone.get_by_role("button", name="No action ›").click()
    mark(phone, "clip")
    mark(phone, "clip")
    phone.get_by_role("button", name="Done", exact=True).click()
    expect(phone.locator(".sheet .step-counts")).to_have_text("Clip 2")
    phone.locator(".sheet .do-entry[data-kind=clip]").click()
    expect(phone.get_by_role("heading", name="Make 2 clips")).to_be_visible()
    hook(phone, "flow.check").click()
    asked = wait_for(
        lambda: len(controls(gateway, "prepare")) == 1 and controls(gateway, "prepare"),
        what="the clip batch prepare",
        page=phone,
    )
    targets = [item["library_id"] for item in asked[0]["control_request"]["target"]["items"]]
    assert targets == [ids[1], ids[2]]


def test_queued_kinds_leave_the_screen_when_nothing_is_marked_any_more(phone, gateway) -> None:
    start(phone, gateway, 3)
    ids = grid_ids(phone)
    open_step(phone, 3)
    mark(phone, "fix_hands")
    mark(phone, "fix_hands")
    phone.get_by_role("button", name="No action ›").click()
    phone.get_by_role("button", name="Done", exact=True).click()
    phone.locator(".sheet .do-entry[data-kind=fix_hands]").click()
    hook(phone, "flow.check").click()
    asked = wait_for(
        lambda: len(fixes(gateway, "prepare")) == 2 and fixes(gateway, "prepare"),
        what="2 prepares",
        page=phone,
    )
    summary = {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "fix_hands",
        "revision": REVISION,
        "title": "Fix hands",
        "lines": ["ADetailer hand pass on this exact image."],
        "job_count": 1,
        "queue_position": "next",
        "warnings": [],
    }
    for record in asked:
        gateway.acknowledge(record["record_id"], receipt={"action_summary": summary})
    hook(phone, "flow.go").click()
    confirms = wait_for(
        lambda: len(fixes(gateway, "confirm")) == 2 and fixes(gateway, "confirm"),
        what="2 confirms",
        page=phone,
    )
    assert {r["target"]["library_id"] for r in confirms} == set(ids[:2])
    for record in confirms:
        gateway.acknowledge(
            record["record_id"], receipt={"job_ids": ["a" * 32], "action_summary": summary}
        )
    expect(phone.get_by_role("heading", name="Fix hands: 2 queued")).to_be_visible()
    # Nothing is marked any more: the step screen has gone with its marks, the selection with the queue.
    expect(phone.locator(".step")).to_have_count(0)
    assert (
        phone.evaluate(f"Object.keys(JSON.parse(localStorage.getItem('{STORE}') || '{{}}')).length")
        == 0
    )


def test_marks_of_pictures_the_pc_did_not_queue_are_kept(phone, gateway) -> None:
    start(phone, gateway, 2)
    ids = grid_ids(phone)
    open_step(phone, 2)
    mark(phone, "fix_hands")
    mark(phone, "fix_hands")
    phone.locator("[data-step=done]").click()
    phone.locator(".sheet .do-entry[data-kind=fix_hands]").click()
    hook(phone, "flow.check").click()
    asked = wait_for(
        lambda: len(fixes(gateway, "prepare")) == 2 and fixes(gateway, "prepare"),
        what="2 prepares",
        page=phone,
    )
    summary = {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "fix_hands",
        "revision": REVISION,
        "title": "Fix hands",
        "lines": ["ADetailer hand pass on this exact image."],
        "job_count": 1,
        "queue_position": "next",
        "warnings": [],
    }
    for record in asked:
        gateway.acknowledge(record["record_id"], receipt={"action_summary": summary})
    hook(phone, "flow.go").click()
    confirms = wait_for(
        lambda: len(fixes(gateway, "confirm")) == 2 and fixes(gateway, "confirm"),
        what="2 confirms",
        page=phone,
    )
    queued = next(r for r in confirms if r["target"]["library_id"] == ids[0])
    refused = next(r for r in confirms if r["target"]["library_id"] == ids[1])
    gateway.acknowledge(
        queued["record_id"], receipt={"job_ids": ["a" * 32], "action_summary": summary}
    )
    gateway.acknowledge(
        refused["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={"detail": "model_family_refused"},
    )

    expect(phone.locator(".sheet h2")).to_have_text("Fix hands: 1 queued")
    expect(phone.locator(".step")).to_have_count(1)  # one picture is still marked
    marks = phone.evaluate(f"Object.keys(JSON.parse(localStorage.getItem('{STORE}') || '{{}}'))")
    assert len(marks) == 1 and ids[1] in marks[0]


def test_a_picture_unticked_in_the_summary_keeps_its_mark(phone, gateway) -> None:
    start(phone, gateway, 2)
    ids = grid_ids(phone)
    open_step(phone, 2)
    mark(phone, "tweak")
    mark(phone, "tweak")
    phone.locator("[data-step=done]").click()
    phone.locator(".sheet .do-entry[data-kind=tweak]").click()
    phone.locator("[data-edit=add]").fill("sharp eyes")
    hook(phone, "flow.check").click()
    asked = wait_for(
        lambda: len(tweaks(gateway, "prepare")) == 2 and tweaks(gateway, "prepare"),
        what="2 prepares",
        page=phone,
    )
    words = [{"key": "positive", "label": "Prompt", "from": "", "to": "sharp eyes"}]
    for record in asked:
        prepared(
            gateway,
            record,
            mode="regenerate",
            words=words,
            positive="a fox",
            preview="a fox, sharp eyes",
        )
    rows = phone.locator(".sheet .tweak-row")
    expect(rows).to_have_count(2)
    rows.nth(1).get_by_role("checkbox").uncheck()
    hook(phone, "flow.go").click()
    (confirm,) = wait_for(lambda: tweaks(gateway, "confirm"), what="1 confirm", page=phone)
    assert confirm["target"]["library_id"] == ids[0]
    gateway.acknowledge(
        confirm["record_id"],
        receipt={"job_ids": ["a" * 32], "action_summary": tweak_summary(gateway, words)},
    )

    expect(phone.locator(".sheet h2")).to_have_text("Add words: 1 queued")
    kept = phone.evaluate(f"Object.keys(JSON.parse(localStorage.getItem('{STORE}') || '{{}}'))")
    assert [name.split("/")[0] for name in kept] == [ids[1]]
